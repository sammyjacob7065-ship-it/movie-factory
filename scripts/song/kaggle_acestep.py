"""Runs on a Kaggle GPU. Makes the whole song in ONE go with ACE-Step 1.5 (no 60 second limit, no stitched joins),
uploads the finished mp3 file(s) to Supabase and writes a small status file the GitHub job is watching.
The GitHub job fills in __JOBB64__ / __SBURL__ / __SBKEY__ / __BUCKET__ before it pushes this file to Kaggle."""
import base64, json, os, re, shutil, signal, subprocess, sys, threading, time, traceback, urllib.error, urllib.parse, urllib.request

JOB = json.loads(base64.b64decode("__JOBB64__").decode("utf-8"))
SB_URL = "__SBURL__"; SB_KEY = "__SBKEY__"; BUCKET = "__BUCKET__"
W = "/kaggle/working"
REPO = W + "/ACE-Step-1.5"
API = "http://127.0.0.1:8001"
SLOG = W + "/api.log"
log_tail = []
srv = None


def stop_server():
    """kill the music server and everything it started, so this Kaggle run really ends and gives the GPU back"""
    try:
        if srv is not None:
            os.killpg(os.getpgid(srv.pid), signal.SIGKILL)
    except Exception:
        pass


def _watchdog():
    time.sleep(75 * 60)                      # a song never needs more than this; never hold the GPU for hours
    try:
        status("failed", error="the song job took longer than 75 minutes and was stopped by its own timer")
    finally:
        stop_server()
        os._exit(2)


threading.Thread(target=_watchdog, daemon=True).start()


def put(path, data, ctype):
    req = urllib.request.Request(f"{SB_URL}/storage/v1/object/{BUCKET}/{path}", data=data, method="POST",
                                 headers={"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY, "Content-Type": ctype, "x-upsert": "true"})
    urllib.request.urlopen(req, timeout=600).read()


def status(state, **kw):
    body = {"job": JOB["id"], "state": state, "time": time.time(), **kw}
    try:
        put(f"songs/{JOB['id']}.status.json", json.dumps(body).encode(), "application/json")
    except Exception as e:
        print("status not saved:", e)


def sh(cmd, env=None, cwd=None, check=True, tail=2500):
    e = dict(os.environ)
    if env:
        e.update(env)
    print("$", cmd, flush=True)
    p = subprocess.run(cmd, shell=True, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = p.stdout or ""
    print(out[-tail:], flush=True)
    log_tail.append(out[-1500:])
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {cmd[:120]}\n" + out[-1500:])
    return out


def http(method, url, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def server_log_tail(n=1800):
    try:
        return open(SLOG, errors="ignore").read()[-n:]
    except Exception:
        return ""


def say_it(line, rmap):
    """what the singer is given to sing: Pidgin words are swapped for sound-alike English words (the words on the screen stay as written)"""
    if not rmap:
        return line
    for w in sorted(rmap, key=len, reverse=True):
        v = str(rmap[w] or "").strip()
        if not w or not v:
            continue
        def sub(m, v=v):
            return v[:1].upper() + v[1:] if m.group(0)[:1].isupper() else v
        line = re.sub(r"(?<![A-Za-z'])" + re.escape(w) + r"(?![A-Za-z'])", sub, line, flags=re.I)
    return line


def lyrics_for_model(job):
    tag = {"verse": "verse", "chorus": "chorus", "hook": "chorus", "bridge": "bridge", "outro": "outro", "intro": "intro",
           "pre-chorus": "pre-chorus", "prechorus": "pre-chorus"}
    counts = {}
    parts = []
    line_total = 0
    first_section = True
    for sec in job.get("sections") or []:
        nm = str(sec.get("name") or "verse").lower().strip()
        base = tag.get(nm, "verse")
        counts[base] = counts.get(base, 0) + 1
        if first_section:
            header = f"[{base} - immediate vocal entry, no intro]"
            first_section = False
        else:
            header = f"[{base} {counts[base]}]" if counts[base] > 1 else f"[{base}]"
        lines = [say_it(str(x).strip(), JOB.get("respell_map") or {}) for x in sec.get("lines") or [] if str(x).strip()]
        if not lines:
            continue
        parts.append(header)
        parts += lines
        parts.append("")
        line_total += len(lines)
    return "\n".join(parts).strip(), line_total


def target_seconds(job, line_total):
    """Tightly fit duration to line count (~3.6s per line + 2s) so ACE-Step has no room for a long intro or middle beat break."""
    requested = int(max(45, min(200, float(job.get("minutes") or 1.5) * 60)))
    if line_total <= 0:
        return requested
    ideal = int(round(line_total * 3.6 + 2))
    return int(max(42, min(200, ideal)))


def api_paths():
    try:
        return ", ".join(sorted(json.loads(http("GET", API + "/openapi.json", timeout=15)).get("paths", {}).keys()))[:700]
    except Exception:
        return "(could not read /openapi.json)"


def generate_audio():
    """ACE-Step 1.5 REST api: POST /release_task -> POST /query_result (0 running, 1 done, 2 failed) -> GET /v1/audio?path=..."""
    formatted_lyrics, line_total = lyrics_for_model(JOB)
    secs = target_seconds(JOB, line_total)
    raw_style = str(JOB.get("style_tags") or "uplifting pop, clear vocals").strip()
    vocal_lock = "acapella start, immediate vocal entry at 0:00, zero intro, continuous singing, vocal-driven, no instrumental solo"
    full_prompt = f"{vocal_lock}, {raw_style}" if "zero intro" not in raw_style.lower() else raw_style
    # v202: the voice must sit on top of the beat so every word is heard
    full_prompt = (full_prompt + ", clear prominent lead vocal, vocals upfront and louder than the drums and bass, every word clearly pronounced")[:500]

    body = {"prompt": full_prompt, "lyrics": formatted_lyrics, "audio_duration": secs,
            "vocal_language": "en", "thinking": False, "use_cot_caption": False, "use_cot_language": False,
            "inference_steps": 12, "batch_size": 2, "use_random_seed": True, "audio_format": "mp3"}
    if JOB.get("bpm"):
        body["bpm"] = int(JOB["bpm"])
    status("running", note=f"model server ready, singing {secs} seconds for {line_total} lines (no long intro)")
    items = None
    for attempt in range(3):
        try:
            try:
                sub = json.loads(http("POST", API + "/release_task", body, timeout=180))
            except urllib.error.HTTPError as he:
                if he.code == 404:
                    raise RuntimeError("the server has no /release_task. Its paths are: " + api_paths())
                raise
            d = sub.get("data") if isinstance(sub.get("data"), dict) else sub
            tid = d.get("task_id") or sub.get("task_id")
            if not tid:
                raise RuntimeError("no task id in the answer: " + json.dumps(sub)[:300])
            t1 = time.time()
            while time.time() - t1 < 40 * 60:
                time.sleep(8)
                js = json.loads(http("POST", API + "/query_result", {"task_id_list": [tid]}, timeout=90))
                arr = js.get("data") or []
                it = arr[0] if arr else {}
                st = it.get("status")
                if st == 1:
                    res = it.get("result")
                    res = json.loads(res) if isinstance(res, str) else res
                    items = res if isinstance(res, list) else [res]
                    break
                if st == 2:
                    raise RuntimeError("generation failed: " + json.dumps(it)[:600])
            if items:
                break
            raise RuntimeError("generation took longer than 40 minutes")
        except Exception as ex:
            print("attempt", attempt + 1, "failed:", ex, flush=True)
            if attempt == 0:
                body["batch_size"] = 1          # less memory on the second try
            if attempt == 2 or "has no /release_task" in str(ex):
                raise
            if "generation failed" in str(ex) and "memory" not in str(ex).lower():
                raise                            # a bad-number (NaN) failure repeats the same way: let the caller switch number format
            time.sleep(10)
    urls = [x.get("file") for x in items if isinstance(x, dict) and x.get("file")]
    if not urls:
        raise RuntimeError("the model answered but gave no audio file: " + json.dumps(items)[:400])
    files = []
    for n, p in enumerate(urls[:2], 1):
        url = p if p.startswith("http") else API + (p if p.startswith("/") else "/" + p)
        data = urllib.request.urlopen(urllib.request.Request(url), timeout=300).read()
        if len(data) < 20000:
            continue
        name = f"songs/{JOB['id']}_{n}.mp3"
        put(name, data, "audio/mpeg")
        files.append(name)
    if not files:
        raise RuntimeError("audio files were empty")
    return files, secs


try:
    status("running", note="started")
    out = sh("nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader", check=False)
    if not out.strip() or "failed" in out.lower() or "no devices" in out.lower():
        raise RuntimeError("No GPU attached to this Kaggle run. nvidia-smi said: " + out[:200])
    status("running", note="gpu ok: " + out.strip()[:80])

    os.chdir(W)
    sh("pip install -q uv")
    if not os.path.isdir(REPO):
        sh("git clone --depth 1 https://github.com/ACE-Step/ACE-Step-1.5.git", cwd=W)
    status("running", note="installing ACE-Step (about 5 minutes)")
    sh("uv sync", cwd=REPO, tail=3500)

    # The Kaggle T4 is an older GPU. ACE-Step makes it use float16, and float16 overflows in this model (NaN latents).
    # So we let the code read the number format from SONG_DTYPE and try bfloat16 first, then float32.
    patched = False
    try:
        p = REPO + "/acestep/core/generation/handler/init_service_orchestrator.py"
        src = open(p).read()
        old = '                    self.dtype = torch.float16\n                    logger.info(\n                        "[initialize_service] Pre-Ampere CUDA detected: "'
        if old in src and "import os" in src:
            open(p, "w").write(src.replace(old, old.replace("torch.float16", 'getattr(torch, os.environ.get("SONG_DTYPE", "float16"))'), 1))
            patched = True
    except Exception as ex:
        log_tail.append("dtype patch error: " + str(ex)[:120])
    status("running", note="number format patch " + ("applied" if patched else "NOT applied (source changed)"))

    def start_server(dtype):
        global srv
        stop_server()
        time.sleep(3)
        env = {"ACESTEP_API_HOST": "127.0.0.1", "ACESTEP_API_PORT": "8001", "ACESTEP_CONFIG_PATH": "acestep-v15-turbo",
               "ACESTEP_INIT_LLM": "false", "ACESTEP_USE_FLASH_ATTENTION": "false", "ACESTEP_QUEUE_WORKERS": "1",
               "HF_HUB_ENABLE_HF_TRANSFER": "0", "SONG_DTYPE": dtype}
        e = dict(os.environ); e.update(env)
        srv = subprocess.Popen("uv run acestep-api", shell=True, cwd=REPO, env=e, stdout=open(SLOG, "w"), stderr=subprocess.STDOUT, start_new_session=True)
        status("running", note=f"starting the music model, number format {dtype} (first start downloads it, about 10 minutes)")
        t0 = time.time()
        while time.time() - t0 < 40 * 60:
            if srv.poll() is not None:
                raise RuntimeError("the ACE-Step server stopped while starting. Log end:\n" + server_log_tail())
            try:
                http("GET", API + "/health", timeout=5)
                return
            except Exception:
                time.sleep(10)
        raise RuntimeError("the ACE-Step server did not start in 40 minutes. Log end:\n" + server_log_tail())

    files = None
    final_secs = 90
    last_err = None
    for dtype in (["bfloat16", "float32"] if patched else ["float16"]):
        try:
            start_server(dtype)
            files, final_secs = generate_audio()
            break
        except Exception as ex:
            last_err = ex
            log_tail.append(f"{dtype} failed: {str(ex)[:160]}")
            status("running", note=f"{dtype} failed, trying the next number format")
    if files is None:
        raise last_err or RuntimeError("no song was made")
    status("done", files=files, seconds=final_secs)
    stop_server()
    sys.stdout.flush()
    os._exit(0)
except Exception as e:
    err = (str(e) + "\n--- server log ---\n" + server_log_tail(900) + "\n--- steps ---\n" + "\n".join(log_tail)[-700:])[-2400:]
    status("failed", error=err)
    traceback.print_exc()
    stop_server()
    sys.stdout.flush()
    os._exit(1)
