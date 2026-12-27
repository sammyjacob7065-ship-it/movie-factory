#!/usr/bin/env python3
"""Story song, start to finish (runs on GitHub Actions):
   job json (Supabase) -> Kaggle GPU makes the whole song with ACE-Step -> Whisper times the words against the KNOWN lyrics
   -> lyric video (full-screen lyrics + yellow highlight, or pictures + captions) -> Supabase -> YouTube channel A -> Telegram.
usage: python scripts/song/run_song_job.py <job id>
env:   SUPABASE_URL SUPABASE_SERVICE_KEY SUPABASE_BUCKET  KAGGLE_USERNAME + (KAGGLE_KEY or KAGGLE_API_TOKEN)
       TG_TOKEN TG_CHAT  YT_URL YT_TOKEN  [YT_PRIVACY=public]"""
import base64, json, os, pathlib, re, subprocess, sys, time, traceback, urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import lyricvideo as lv

clean = lambda s: re.sub(r'\s+', '', s or '')
SB_URL = clean(os.environ.get('SUPABASE_URL')); SB_KEY = clean(os.environ.get('SUPABASE_SERVICE_KEY'))
BUCKET = clean(os.environ.get('SUPABASE_BUCKET')) or 'betrayer-assets'
TG_TOKEN = clean(os.environ.get('TG_TOKEN')); TG_CHAT = clean(os.environ.get('TG_CHAT'))
TG_API = (os.environ.get('TG_API') or 'https://api.telegram.org').rstrip('/')
YT_URL = clean(os.environ.get('YT_URL')) or 'https://footymedianews.vercel.app/api/youtube/post-video'   # channel A
YT_TOKEN = os.environ.get('YT_TOKEN', '').strip()
YT_PRIVACY = (os.environ.get('YT_PRIVACY') or 'public').strip()
HDR = {'Authorization': 'Bearer ' + SB_KEY, 'apikey': SB_KEY}
W = os.path.join(HERE, 'work'); os.makedirs(W, exist_ok=True)
RUN_LINK = ''
if os.environ.get('GITHUB_RUN_ID'):
    RUN_LINK = f"https://github.com/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}"


def tell(msg):
    print('TG:', msg)
    if not (TG_TOKEN and TG_CHAT):
        return
    try:
        requests.post(f'{TG_API}/bot{TG_TOKEN}/sendMessage', json={'chat_id': TG_CHAT, 'text': msg[:3800]}, timeout=20)
    except Exception as e:
        print('telegram failed', e)


def sb_get(path):
    r = requests.get(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers=HDR, timeout=60)
    return r


def sb_json(path):
    try:
        r = sb_get(path)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def sb_put(path, data, ctype):
    r = requests.post(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers={**HDR, 'Content-Type': ctype, 'x-upsert': 'true'}, data=data, timeout=900)
    if r.status_code >= 300:
        raise RuntimeError(f'Supabase upload failed {r.status_code}: {r.text[:200]}')


def sb_delete(paths):
    try:
        requests.delete(f'{SB_URL}/storage/v1/object/{BUCKET}', headers={**HDR, 'Content-Type': 'application/json'}, json={'prefixes': paths}, timeout=60)
    except Exception as e:
        print('cleanup failed', e)


def public_url(path):
    pu = f'{SB_URL}/storage/v1/object/public/{BUCKET}/{path}'
    try:
        if requests.head(pu, timeout=30).status_code == 200:
            return pu
    except Exception:
        pass
    r = requests.post(f'{SB_URL}/storage/v1/object/sign/{BUCKET}/{path}', headers={**HDR, 'Content-Type': 'application/json'}, json={'expiresIn': 7200}, timeout=30)
    r.raise_for_status()
    s = r.json().get('signedURL') or r.json().get('signedUrl')
    return SB_URL + '/storage/v1' + s if s.startswith('/object') else SB_URL + s


# ------------------------------------------------------------------ Kaggle
_ACCT = {'v': 0}   # 0 = main Kaggle account, 1 = backup account (KAGGLE2_* secrets)


def has_backup():
    return bool((os.environ.get('KAGGLE2_USERNAME') or '').strip() and ((os.environ.get('KAGGLE2_API_TOKEN') or '').strip() or (os.environ.get('KAGGLE2_KEY') or '').strip()))


def kaggle_user(acct=None):
    acct = _ACCT['v'] if acct is None else acct
    return ((os.environ.get('KAGGLE2_USERNAME') if acct == 1 else os.environ.get('KAGGLE_USERNAME')) or '').strip()


def kaggle_env(acct=None):
    acct = _ACCT['v'] if acct is None else acct
    e = dict(os.environ)
    if acct == 1:
        e['KAGGLE_USERNAME'] = e.get('KAGGLE2_USERNAME', '')
        e['KAGGLE_KEY'] = e.get('KAGGLE2_KEY', '')
        e['KAGGLE_API_TOKEN'] = e.get('KAGGLE2_API_TOKEN', '')
    for k in ('KAGGLE_USERNAME', 'KAGGLE_KEY', 'KAGGLE_API_TOKEN'):
        if not (e.get(k) or '').strip():
            e.pop(k, None)
    return e


def kaggle_state(ref, acct=None):
    try:
        r = subprocess.run(['kaggle', 'kernels', 'status', ref], capture_output=True, text=True, env=kaggle_env(acct), timeout=90)
        out = (r.stdout + r.stderr).strip()
        m = re.search(r'KernelWorkerStatus\.(\w+)', out)
        if m:
            return m.group(1).upper()
        return 'UNKNOWN' if r.returncode == 0 else 'NONE'
    except Exception as e:
        return 'UNKNOWN'


def kaggle_cancel(ref, acct=None):
    """Best-effort cancel if a previous or queued Kaggle run is stuck."""
    try:
        subprocess.run(['kaggle', 'kernels', 'cancel', ref], capture_output=True, text=True, env=kaggle_env(acct), timeout=45)
    except Exception:
        pass


def kaggle_delete_old_song_notebooks(user):
    """Deletes ONLY this account's own song-engine-a / -b / -c notebooks (the ones this pipeline creates).
    Asked for by the owner, to clear stuck/ghost sessions that count against Kaggle's 2-session limit.
    The push right after re-creates song-engine-b fresh. Nothing else is touched."""
    gone, failed = [], []
    for slug in ('song-engine-a', 'song-engine-b', 'song-engine-c'):
        ref = f'{user}/{slug}'
        if kaggle_state(ref) == 'NONE':
            continue  # does not exist
        kaggle_cancel(ref)
        try:
            r = subprocess.run(['kaggle', 'kernels', 'delete', ref, '-y'], capture_output=True, text=True, env=kaggle_env(), timeout=90)
            out = (r.stdout + r.stderr).strip()
            print(f'delete {ref}: rc={r.returncode} {out[-200:]}')
            (gone if r.returncode == 0 else failed).append(slug)
        except Exception as e:
            print(f'delete {ref} failed: {e}'); failed.append(slug)
    return gone, failed

def push_with_accelerator(d, accel=None, acct=None):
    cmd = ['kaggle', 'kernels', 'push', '-p', str(d)]
    if accel:
        cmd += ['--accelerator', accel]
    r = subprocess.run(cmd, capture_output=True, text=True, env=kaggle_env(acct))
    print(r.stdout, r.stderr)
    if r.returncode != 0 and accel and 'accelerator' in (r.stderr + r.stdout).lower():
        r = subprocess.run(['kaggle', 'kernels', 'push', '-p', str(d)], capture_output=True, text=True, env=kaggle_env(acct))
        print(r.stdout, r.stderr)
    if r.returncode != 0:
        raise RuntimeError('Kaggle push failed: ' + (r.stderr or r.stdout)[-500:])

def push_and_boot_kaggle(job, queue_wait_min=45):
    """Pushes the notebook ONCE and waits patiently in Kaggle's queue.
    It never pushes again while an earlier session of this notebook is still queued or running:
    every extra push is another GPU session, and Kaggle allows only 2 at a time."""
    user = os.environ['KAGGLE_USERNAME'].strip()
    slug = 'song-engine-b'
    ref = f'{user}/{slug}'

    # 1. Kaggle may list an old run as QUEUED even when nothing is visible on the website (a stuck "ghost").
    #    Waiting for a ghost never ends, so: tell the user once, then try to start the song anyway.
    st = kaggle_state(ref)
    if st in ('RUNNING', 'QUEUED'):
        tell(f'ℹ️ Kaggle still lists an old run of {slug} as {st}. Cleaning up my old song-engine notebooks on your Kaggle first, then starting the song.')
        gone, failed = kaggle_delete_old_song_notebooks(user)
        if gone: tell('🧹 Deleted old Kaggle notebooks: ' + ', '.join(gone))
        if failed: tell('⚠️ Could not delete: ' + ', '.join(failed) + '. Delete them by hand on kaggle.com (profile > Your Work > Notebooks).')

    tpl = pathlib.Path(HERE, 'kaggle_acestep.py').read_text()
    jb = base64.b64encode(json.dumps(job).encode()).decode()
    code = tpl.replace('__JOBB64__', jb).replace('__SBURL__', SB_URL).replace('__SBKEY__', SB_KEY).replace('__BUCKET__', BUCKET)
    d = pathlib.Path(W, 'kaggle_out'); d.mkdir(exist_ok=True)
    (d / 'script.py').write_text(code)
    (d / 'kernel-metadata.json').write_text(json.dumps({
        'id': ref, 'title': slug, 'code_file': 'script.py', 'language': 'python', 'kernel_type': 'script',
        'is_private': 'true', 'enable_gpu': 'true', 'enable_internet': 'true',
        'dataset_sources': [], 'competition_sources': [], 'kernel_sources': []}, indent=1))

    # 2. ONE push on the default GPU (the P100 is retired; Kaggle gives a T4 anyway). Old song-engine notebooks are deleted only if Kaggle refuses or shows a stuck run.
    print(f'Pushing {ref} once (default GPU)...')
    t_push = time.time()
    try:
        push_with_accelerator(d, None)
    except RuntimeError as e:
        if 'Maximum batch GPU session' not in str(e):
            raise
        tell('ℹ️ Kaggle says 2 GPU sessions are already counted. Deleting my old song-engine notebooks on your Kaggle and trying once more.')
        gone, failed = kaggle_delete_old_song_notebooks(user)
        if gone: tell('🧹 Deleted old Kaggle notebooks: ' + ', '.join(gone))
        time.sleep(20)
        try:
            push_with_accelerator(d, None)
        except RuntimeError as e2:
            raise RuntimeError('Kaggle still refuses after I deleted the song-engine notebooks (' + (', '.join(gone) or 'none could be deleted') +
                               '). Ghost sessions may belong to other notebooks: on kaggle.com open profile > Your Work > Notebooks and delete/stop the running ones, '
                               'or ask Kaggle support to clear the stuck queue. (' + str(e2)[-120:] + ')')

    # 3. TWO tickets per account. In your last good run two queued sessions were alive at once and one of them got the GPU (after about 9 minutes).
    #    So we queue the same song twice (notebooks song-engine-b and song-engine-a). If the main account has no GPU after 8 minutes, the backup account queues two as well.
    #    The first one that really starts wins; every other ticket is cancelled at once, so only one song is made.
    def write_meta(user_, slug_):
        (d / 'kernel-metadata.json').write_text(json.dumps({
            'id': f'{user_}/{slug_}', 'title': slug_, 'code_file': 'script.py', 'language': 'python', 'kernel_type': 'script',
            'is_private': 'true', 'enable_gpu': 'true', 'enable_internet': 'true',
            'dataset_sources': [], 'competition_sources': [], 'kernel_sources': []}, indent=1))

    live = {(0, slug): ref}
    try:
        write_meta(user, 'song-engine-a')
        push_with_accelerator(d, None, 0)
        live[(0, 'song-engine-a')] = f'{user}/song-engine-a'
        print('second ticket queued on the main account')
    except Exception as e:
        print('second ticket not started:', str(e)[-200:])
    started_backup = False
    told5 = told15 = False
    while time.time() - t_push < queue_wait_min * 60:
        time.sleep(20)
        waited = int(time.time() - t_push)
        states = {}
        for key, r_ in list(live.items()):
            states[key] = kaggle_state(r_, key[0])
        print('kaggle says:', {f'{k[0]}:{k[1][-1]}': v for k, v in states.items()}, f'({waited}s)')
        st_file = sb_json(f'songs/{job["id"]}.status.json')
        file_started = bool(st_file and st_file.get('time', 0) > t_push - 30 and st_file.get('state') != 'queued')
        winner = None
        for key, ks in states.items():
            if ks == 'RUNNING':
                winner = key; break
        if winner is None and file_started:
            winner = next((k for k in live if k[0] == 0), None) or next(iter(live))
        if winner is not None:
            for key, r_ in live.items():
                if key != winner:
                    kaggle_cancel(r_, key[0])
            _ACCT['v'] = winner[0]
            if winner[0] == 1:
                tell('✅ The backup Kaggle account got a GPU first, so the song is being made there.')
            print('Kaggle booted on', winner)
            return live[winner]
        for key, ks in list(states.items()):
            if ks in ('ERROR', 'CANCEL_ACKNOWLEDGED'):
                print(f'ticket {key} stopped ({ks})'); live.pop(key, None)
        if not live:
            raise RuntimeError(f'Kaggle stopped the session before it started. Check the notebook log on kaggle.com/code/{ref}')
        if waited > 8 * 60 and not started_backup and has_backup():
            started_backup = True
            try:
                buser = kaggle_user(1)
                for sl in ('song-engine-b', 'song-engine-a'):
                    try:
                        write_meta(buser, sl)
                        push_with_accelerator(d, None, 1)
                        live[(1, sl)] = f'{buser}/{sl}'
                    except Exception as e1:
                        print('backup ticket failed:', sl, str(e1)[-200:])
                if any(k[0] == 1 for k in live):
                    tell('🔁 No GPU yet on the main Kaggle account. I also queued the same song on your backup account. Whichever gets a GPU first will make it.')
                else:
                    tell('⚠️ I could not start the backup Kaggle account. Still waiting on the main one.')
            except Exception as e:
                print('backup account push failed:', str(e)[-300:])
        if waited > 5 * 60 and not told5:
            tell('⏳ Kaggle has no free GPU right now, so the song is waiting in its queue. This is normal at busy hours. I will keep waiting (up to 45 minutes).')
            told5 = True
        if waited > 15 * 60 and not told15:
            tell('⏳ Still in the Kaggle queue after 15 minutes. Still waiting.')
            told15 = True
    for key, r_ in live.items():
        kaggle_cancel(r_, key[0])
    raise RuntimeError(f'Kaggle gave no GPU in {queue_wait_min} minutes' + (' on either account' if any(k[0] == 1 for k in live) else '') + '. Try again later. The waiting sessions are cancelled.')


def wait_for_audio(job_id, ref, max_min=75, start_wait_min=35):
    """watch the status file the Kaggle notebook writes; also watch what Kaggle itself says, so a stuck job is explained, not just 'timed out'"""
    t0 = time.time(); last = ''; got_status = False; bad = 0; told_wait = False; hist = []
    while time.time() - t0 < max_min * 60:
        st = sb_json(f'songs/{job_id}.status.json')
        if st and st.get('time', 0) > t0 - 120 and st.get('state') != 'queued':
            got_status = True
            if st.get('state') == 'done':
                return st
            if st.get('state') == 'failed':
                raise RuntimeError('Kaggle could not make the song:\n' + str(st.get('error'))[-1800:])
            note = st.get('note') or ''
            if note != last:
                print('kaggle:', note); last = note
        ks = kaggle_state(ref)
        if not hist or hist[-1] != ks:
            hist.append(ks); print('kaggle says:', ks, f'({int((time.time() - t0) / 60)} min)')
        if ks in ('ERROR', 'CANCEL_ACKNOWLEDGED', 'CANCEL_REQUESTED') and not got_status:
            bad += 1
            if bad >= 3:
                raise RuntimeError(f'Kaggle stopped the song notebook before it started working (state {ks}). Open https://www.kaggle.com/code/{ref} and read the log.')
        else:
            bad = 0
        waited = (time.time() - t0) / 60
        if not got_status and waited > 12 and not told_wait:
            told_wait = True
            tell(f'⏳ Kaggle has not started the song yet (it says {ks}). It may be waiting for a free GPU. I will keep waiting up to {start_wait_min} minutes.')
        if not got_status and waited > start_wait_min:
            raise RuntimeError(f'Kaggle never started the song notebook in {start_wait_min} minutes (Kaggle says {ks}; history: {" > ".join(hist)}). '
                               f'Most likely: no free GPU, the weekly GPU time is used up, or an old notebook session is still running. '
                               f'Open https://www.kaggle.com/code/{ref} to see it.')
        time.sleep(30)
    raise RuntimeError(f'the song was not ready after {max_min} minutes (last step: {last or "none"}; Kaggle says: {hist[-1] if hist else "?"}). Open https://www.kaggle.com/code/{ref}')


# ------------------------------------------------------------------ Whisper
_WM = {}


def hear(path, prompt='', model=None):
    """Whisper listens to the song. It is told the lyrics as a hint (so rare words like Pidgin are heard right) and uses a bigger model than before."""
    from faster_whisper import WhisperModel
    name = model or os.environ.get('SONG_WHISPER') or 'medium'
    if name not in _WM:
        _WM[name] = WhisperModel(name, device='cpu', compute_type='int8', cpu_threads=4)
    segs, _ = _WM[name].transcribe(path, language='en', word_timestamps=True, vad_filter=False, condition_on_previous_text=False, beam_size=5,
                                   initial_prompt=(prompt or None), temperature=[0.0, 0.2, 0.4])
    words = []
    for s in segs:
        for w in (s.words or []):
            words.append((w.word, float(w.start), float(w.end)))
    return words


def lyric_hint(job, lines, rmap=None):
    """a short text for Whisper: Pidgin / unusual words first, then the lyrics (Whisper reads about 200 words of it)"""
    words = []
    for k in (rmap or {}):
        words.append(k)
    txt = ' '.join(words) + '. ' + ' '.join(ln['text'] for ln in lines)
    return txt[:900]


def audio_seconds(p):
    return float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p]).decode().strip())


# ------------------------------------------------------------------ pictures
AGNES_KEYS = [k for k in re.split(r'[,\s]+', os.environ.get('AGNES_KEYS', '')) if k]
AGNES_URL = os.environ.get('AGNES_URL') or 'https://apihub.agnes-ai.com/v1/images/generations'
_AG = {'n': 0}


def agnes_picture(prompt, dest, ref_urls=None):
    """Agnes Image (the same free picture model the film factory uses): 9:16, keys are tried one after the other.
    ref_urls makes the same person look the same in every picture."""
    if not AGNES_KEYS:
        return None
    body = {'model': 'agnes-image-2.1-flash', 'prompt': prompt[:1700], 'size': '1K', 'ratio': '9:16'}
    if ref_urls:
        body['prompt'] = ('Use the reference picture(s) for the exact same character face, skin tone, hair and outfit. Scene: ' + prompt)[:1700]
        body['extra_body'] = {'image': list(ref_urls), 'response_format': 'b64_json'}
    else:
        body['return_base64'] = True
    for rnd in range(2):
        for _ in range(len(AGNES_KEYS)):
            key = AGNES_KEYS[_AG['n'] % len(AGNES_KEYS)]; _AG['n'] += 1
            try:
                r = requests.post(AGNES_URL, headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, json=body, timeout=170)
                if r.status_code != 200:
                    print('agnes', r.status_code, r.text[:120]); continue
                d = (r.json().get('data') or [{}])[0]
                if d.get('b64_json'):
                    raw = base64.b64decode(re.sub(r'^data:[^,]+,', '', d['b64_json']))
                elif d.get('url'):
                    raw = requests.get(d['url'], timeout=90).content
                else:
                    print('agnes gave no picture'); continue
                if len(raw) > 5000:
                    open(dest, 'wb').write(raw)
                    return dest
            except Exception as e:
                print('agnes try failed', str(e)[:120])
        time.sleep(8)
    return None


def get_picture(prompt, seed, dest, ref_urls=None):
    p = agnes_picture(prompt, dest, ref_urls)
    if p:
        return p
    url = 'https://image.pollinations.ai/prompt/' + urllib.parse.quote(prompt[:700]) + f'?width=1080&height=1920&seed={seed}&nologo=true&model=flux'
    for i in range(3):
        try:
            r = requests.get(url, timeout=120)
            if r.status_code == 200 and r.headers.get('content-type', '').startswith('image') and len(r.content) > 20000:
                open(dest, 'wb').write(r.content)
                return dest
            print('picture status', r.status_code)
        except Exception as e:
            print('picture try', i + 1, str(e)[:100])
        time.sleep(6 * (i + 1))
    return None


def respell_map(job):
    """{pidgin word: how an English singer says it}. The AI's list for this song first, then scripts/song/respell.json on top (the owner's list wins)."""
    m = {}
    try:
        for k, v in (job.get('respell') or {}).items():
            if str(k).strip() and str(v).strip():
                m[str(k).strip().lower()] = str(v).strip()
    except Exception:
        pass
    try:
        for k, v in json.load(open(os.path.join(HERE, 'respell.json'), encoding='utf-8')).items():
            if not str(k).startswith('_') and str(v).strip():
                m[str(k).strip().lower()] = str(v).strip()
    except Exception as e:
        print('respell.json not used:', str(e)[:100])
    return m


# ------------------------------------------------------------------ voice: "Listen to this song" / "Rate this song"
TTS_URL = os.environ.get('TTS_URL') or 'https://openai-edge-tts-9mrp.onrender.com/v1/audio/speech'
TTS_VOICE = os.environ.get('TTS_VOICE') or 'en-NG-AbeoNeural'
INTROS = ['Listen to this song.', 'Listen to this song until the end.', 'You have to hear this song.']
OUTROS = ['Rate this song, and subscribe for more.', 'Did you like it? Rate this song, and subscribe.', 'Tell me what you think. Rate this song, and subscribe.']


def tts_line(text, dest):
    for i in range(5):                                   # the voice service sleeps on a free server: waking it takes a minute
        try:
            r = requests.post(TTS_URL, json={'input': text, 'voice': TTS_VOICE, 'response_format': 'mp3', 'speed': 1.0}, timeout=120)
            if r.status_code == 200 and len(r.content) > 2000:
                open(dest, 'wb').write(r.content)
                return dest
            print('tts status', r.status_code)
        except Exception as e:
            print('tts try', i + 1, str(e)[:100])
        time.sleep(20)
    return None


# ------------------------------------------------------------------ vocals forward: split the song, lift the voice, duck the beat
def split_vocals(audio, outdir):
    """Demucs splits the song into the singer and the beat. Returns (vocals.wav, beat.wav) or (None, None) if it cannot."""
    try:
        import demucs  # noqa: F401
    except Exception:
        print('demucs is not installed: vocal split skipped'); return None, None
    try:
        os.makedirs(outdir, exist_ok=True)
        r = subprocess.run([sys.executable, '-m', 'demucs.separate', '-n', 'htdemucs', '--two-stems=vocals', '-o', outdir, audio],
                           capture_output=True, text=True, timeout=1500)
        if r.returncode != 0:
            print('demucs failed:', (r.stderr or r.stdout)[-300:]); return None, None
        base = os.path.splitext(os.path.basename(audio))[0]
        voc = os.path.join(outdir, 'htdemucs', base, 'vocals.wav'); beat = os.path.join(outdir, 'htdemucs', base, 'no_vocals.wav')
        if os.path.exists(voc) and os.path.exists(beat):
            return voc, beat
    except Exception as e:
        print('vocal split error:', str(e)[:200])
    return None, None


def mix_vocals_forward(voc, beat, out):
    """Voice on top, beat ducked under every word (sidechain), same loudness as before."""
    fc = ('[0:a]aformat=sample_rates=44100:channel_layouts=stereo,asplit=2[vk][vm];'
          '[1:a]aformat=sample_rates=44100:channel_layouts=stereo[bt];'
          '[bt][vk]sidechaincompress=threshold=0.02:ratio=10:attack=5:release=300:makeup=1[bd];'
          '[vm]highpass=f=90,acompressor=threshold=0.12:ratio=3:attack=5:release=120,volume=1.35[v];'
          '[bd]volume=0.75[b];'
          '[v][b]amix=inputs=2:normalize=0,alimiter=limit=0.95,loudnorm=I=-14:TP=-1.5:LRA=7[o]')
    r = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', voc, '-i', beat, '-filter_complex', fc, '-map', '[o]', '-b:a', '192k', out], capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 20000


def presence_boost(audio, out):
    """Fallback when the split is not possible: lift the speech range and tame the low beat."""
    af = 'equalizer=f=2500:t=q:w=1.2:g=4,equalizer=f=120:t=q:w=1:g=-3,acompressor=threshold=0.15:ratio=2.5,loudnorm=I=-14:TP=-1.5:LRA=7'
    r = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', audio, '-af', af, '-b:a', '192k', out], capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 20000



def align_with_cov(lines, heard, dur):
    """lv.align_lines plus, per line, how much of it was really sung (None = Whisper heard too little to tell)"""
    times, ratio = lv.align_lines(lines, heard, dur)
    return times, ratio, getattr(lv.align_lines, 'cov', None)


def drop_unsung(lines, times, cov, min_cov=0.5):
    """A caption must be sung. Lines the singer skipped or changed too much are taken off the screen.
    If Whisper could not tell (too few words heard), nothing is removed."""
    if not cov or len(cov) != len(lines):
        return lines, times, []
    keep = [k for k, c in enumerate(cov) if c >= min_cov]
    if len(keep) < max(3, int(len(lines) * 0.4)):        # most lines look unsung: Whisper probably failed, do not guess
        return lines, times, []
    dropped = [lines[k]['text'] for k in range(len(lines)) if k not in keep]
    new_lines = [dict(lines[k], i=j) for j, k in enumerate(keep)]
    return new_lines, [times[k] for k in keep], dropped



def add_voice(song_path, job_id):
    """intro voice + song + outro voice. Returns (audio path, seconds the song is pushed later, note)."""
    if (os.environ.get('SONG_VOICE') or '1') == '0':
        return song_path, 0.0, 'voice switched off'
    h = sum(ord(c) for c in job_id)
    vi = tts_line(INTROS[h % len(INTROS)], os.path.join(W, 'voice_in.mp3'))
    vo = tts_line(OUTROS[(h // 3) % len(OUTROS)], os.path.join(W, 'voice_out.mp3'))
    if not vi and not vo:
        return song_path, 0.0, 'no voice (the voice service did not answer)'
    norm = lambda src, dst: subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', src, '-af', 'loudnorm=I=-14:TP=-1.5:LRA=7,aformat=sample_rates=44100:channel_layouts=stereo', dst], check=True)
    ins, fc, labels, off = [], [], [], 0.0
    if vi:
        norm(vi, os.path.join(W, 'vi.wav')); ins.append(os.path.join(W, 'vi.wav'))
        fc.append(f'[{len(ins) - 1}:a]apad=pad_dur=0.5[a{len(ins) - 1}]'); labels.append(f'[a{len(ins) - 1}]')
        off = audio_seconds(os.path.join(W, 'vi.wav')) + 0.5
    ins.append(song_path)
    fc.append(f'[{len(ins) - 1}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{len(ins) - 1}]'); labels.append(f'[a{len(ins) - 1}]')
    if vo:
        norm(vo, os.path.join(W, 'vo.wav')); ins.append(os.path.join(W, 'vo.wav'))
        fc.append(f'[{len(ins) - 1}:a]adelay=700|700[a{len(ins) - 1}]'); labels.append(f'[a{len(ins) - 1}]')
    out = os.path.join(W, 'song_voiced.mp3')
    cmd = ['ffmpeg', '-y', '-loglevel', 'error']
    for i in ins:
        cmd += ['-i', i]
    cmd += ['-filter_complex', ';'.join(fc) + ';' + ''.join(labels) + f'concat=n={len(labels)}:v=0:a=1[out]', '-map', '[out]', '-b:a', '192k', out]
    subprocess.run(cmd, check=True)
    return out, off, ('with voice' if (vi and vo) else 'only one voice line')


# ------------------------------------------------------------------ pictures: one about every 5 seconds
SHOT_VARIATIONS = ['wide establishing shot', 'medium shot', 'close-up on the face', 'low angle shot', 'over the shoulder shot',
                   'silhouette against the light', 'close-up detail of the hands', 'wide shot from behind']


def slot_prompt(job, slot, title, who, look):
    secs = job.get('sections') or []
    sec = secs[slot['sec']] if slot['sec'] < len(secs) else {}
    sc = [str(x).strip() for x in (sec.get('scenes') or []) if str(x).strip()] or [str(sec.get('scene') or title)]
    base = sc[min(len(sc) - 1, int(slot['pos'] * len(sc)))]
    return f"{base}, {SHOT_VARIATIONS[slot['k'] % len(SHOT_VARIATIONS)]}, {who}, {look}, vertical, no text, no letters, no watermark".replace(', ,', ',')


def respell_hint(job):
    try:
        return respell_map(job)
    except Exception:
        return {}


# ------------------------------------------------------------------ main
REVIEW = (os.environ.get('SONG_REVIEW') or '1') != '0'       # 1 = the finished video waits for your button before it goes to YouTube


def review_buttons(job_id):
    return {'inline_keyboard': [[{'text': '✅ Post to YouTube', 'callback_data': 'song_post:' + job_id}, {'text': '🗑 Skip it', 'callback_data': 'song_skip:' + job_id}]]}


def post_to_youtube(video_url, title, desc):
    r = requests.post(YT_URL, headers={'x-api-token': YT_TOKEN, 'Content-Type': 'application/json'},
                      json={'video_url': video_url, 'title': title, 'description': desc, 'privacy': YT_PRIVACY, 'thumbnail_url': None}, timeout=900)
    return r


def post_job(job_id):
    """you pressed Post: the saved video goes to YouTube channel A"""
    done = sb_json(f'songs/{job_id}.done.json')
    if not done:
        raise RuntimeError('that video is no longer saved (it was already posted or skipped)')
    url = public_url(done['video'])
    r = post_to_youtube(url, done['yt_title'], done['desc'])
    if r.status_code < 300:
        tell(f'✅ Channel A: "{done["title"]}" is on YouTube ({done["seconds"]} s, {done["mode"]}).\n{r.text[:200]}')
        sb_delete([f'songs/{job_id}.json', f'songs/{job_id}.done.json', done['video']])
    else:
        if TG_TOKEN and TG_CHAT:
            requests.post(f'{TG_API}/bot{TG_TOKEN}/sendMessage', json={'chat_id': TG_CHAT, 'text': f'⚠️ The YouTube upload failed ({r.status_code}): {r.text[:300]}\nThe video is still saved. Press Post again to retry.', 'reply_markup': review_buttons(job_id)}, timeout=20)
        sys.exit(1)


def skip_job(job_id):
    done = sb_json(f'songs/{job_id}.done.json') or {}
    sb_delete([f'songs/{job_id}.json', f'songs/{job_id}.done.json', f'songs/{job_id}.status.json'] + ([done['video']] if done.get('video') else []))
    tell('🗑 Skipped. The song video was deleted and nothing was posted.')


def main(job_id):
    job = sb_json(f'songs/{job_id}.json')
    if not job:
        raise RuntimeError(f'song job {job_id} not found in Supabase (songs/{job_id}.json)')
    title = str(job.get('title') or 'Song')
    mode = 'pictures' if str(job.get('mode')) == 'pictures' else 'lyrics'
    lines = lv.flatten_lines(job)
    if len(lines) < 4:
        raise RuntimeError('the song has fewer than 4 lyric lines')
    tell(f'🎵 Making "{title}" now ({job.get("minutes", 3)} min, {"pictures" if mode == "pictures" else "lyrics on screen"}). The singing is made on Kaggle first, this takes about 20 minutes.')
    sb_put(f'songs/{job_id}.status.json', json.dumps({'job': job_id, 'state': 'queued', 'time': time.time()}).encode(), 'application/json')
    jk = dict(job); jk['respell_map'] = respell_map(job)          # the singer gets sound-alike spellings; the screen keeps the real words
    if jk['respell_map']:
        print('respelling for the singer:', len(jk['respell_map']), 'words')
    ref = push_and_boot_kaggle(jk)
    st = wait_for_audio(job_id, ref)
    files = st.get('files') or []
    cands = []
    for k, name in enumerate(files, 1):
        r = sb_get(name)
        if r.status_code != 200 or len(r.content) < 20000:
            continue
        p = os.path.join(W, f'cand{k}.mp3'); open(p, 'wb').write(r.content); cands.append(p)
    if not cands:
        raise RuntimeError('the song files could not be downloaded from storage')
    print('candidates', cands)
    # pick the take where the words are easiest to hear (it matches the lyrics best)
    hint = lyric_hint(job, lines, jk['respell_map'])
    best = None
    for p in cands:
        dur = audio_seconds(p)
        heard = hear(p, hint)
        times, ratio, cov = align_with_cov(lines, heard, dur)
        print(f'{os.path.basename(p)}: {dur:.1f}s, heard {len(heard)} words, lyric match {ratio:.0%}')
        if ratio < 0.5 and (os.environ.get('SONG_WHISPER_BIG') or '1') != '0':      # a second, closer listen with the biggest model
            try:
                heard2 = hear(p, hint, 'large-v3')
                t2, r2, c2 = align_with_cov(lines, heard2, dur)
                print(f'  large model: heard {len(heard2)} words, lyric match {r2:.0%}')
                if r2 > ratio:
                    times, ratio, cov = t2, r2, c2
            except Exception as e:
                print('  large model not used:', str(e)[:120])
        if best is None or ratio > best[0] + 0.03:
            best = (ratio, p, dur, times, cov)
        if ratio >= 0.75:
            break
    ratio, audio, dur, times, cov = best
    # vocals forward: the singer louder than the beat, and the captions timed on the clean voice
    try:
        voc, beat = split_vocals(audio, os.path.join(W, 'stems'))
        boosted = os.path.join(W, 'song_forward.mp3'); how = ''
        if voc and mix_vocals_forward(voc, beat, boosted):
            how = 'voice split and lifted over the beat'
            try:
                heard_v = hear(voc, hint)
                t_v, r_v, c_v = align_with_cov(lines, heard_v, dur)
                print(f'clean voice: heard {len(heard_v)} words, lyric match {r_v:.0%} (mixed track was {ratio:.0%})')
                if r_v >= ratio - 0.02:
                    times, ratio, cov = t_v, max(ratio, r_v), c_v
            except Exception as e:
                print('clean-voice timing skipped:', str(e)[:120])
        elif presence_boost(audio, boosted):
            how = 'voice range lifted (no split)'
        if how:
            audio = boosted; print('audio:', how)
    except Exception as e:
        print('vocal forward skipped:', str(e)[:200]); how = ''
    note = (how + '; ' if how else '') + f'lyric match {ratio:.0%}' + ('' if ratio >= 0.35 else ' (low: the highlight timing is estimated)')
    lines, times, dropped = drop_unsung(lines, times, cov)
    if dropped:
        note += f'; {len(dropped)} line(s) were not sung and are NOT shown'
        tell('⚠️ The singer did not sing these lines, so they are not shown as captions (you only see what you hear):\n' + '\n'.join('• ' + d[:80] for d in dropped[:8]))
    if ratio < 0.6:
        tell(f'⚠️ The singer followed only {ratio:.0%} of your lyrics in this take. If it sounds wrong, send the song again for a new take.')
    # the voice: "Listen to this song" at the start, "Rate this song" at the end
    try:
        audio_v, off, vnote = add_voice(audio, job_id)
    except Exception as e:
        print('voice failed:', str(e)[:200]); audio_v, off, vnote = audio, 0.0, 'no voice (it failed)'
    if off > 0:
        times = [{'start': t['start'] + off, 'end': t['end'] + off} for t in times]
    dur_v = audio_seconds(audio_v)
    note += '; ' + vnote
    pictures = {}
    slots = None
    extra_files = []
    if mode == 'pictures':
        slots = lv.plan_slots(job, lines, times, dur_v)
        look = str(job.get('picture_style') or 'cinematic, warm light, film look')
        who = str(job.get('character_look') or '')
        tell(f'🖼 Making {len(slots)} pictures (a new one about every 5 seconds). This takes a while.')
        refs = None
        for sl in slots:
            pr = slot_prompt(job, sl, title, who, look)
            pictures[sl['k']] = get_picture(pr, 1000 + sl['k'] * 7, os.path.join(W, f'pic{sl["k"]}.jpg'), refs)
            if refs is None and who and pictures[sl['k']] and AGNES_KEYS:     # the first picture becomes the face/outfit reference for the rest
                try:
                    rp = f'songs/{job_id}_ref.jpg'
                    sb_put(rp, open(pictures[sl['k']], 'rb').read(), 'image/jpeg')
                    refs = [public_url(rp)]; extra_files.append(rp)
                except Exception as e:
                    print('reference not saved', e)
        missing = sum(1 for v in pictures.values() if not v)
        if missing:
            note += f'; {missing} picture(s) could not be made, the one before was kept'
    out = os.path.join(W, 'song.mp4')
    info = lv.render_video(job, lines, times, audio_v, out, mode, pictures, slots=slots)
    print(info)
    stamp = int(time.time()); path = f'songs/{job_id}_{stamp}.mp4'
    sb_put(path, open(out, 'rb').read(), 'video/mp4')
    url = public_url(path)
    yt_title = str(job.get('yt_title') or title)[:98]
    desc = str(job.get('yt_description') or title).strip()
    tags = ' '.join(job.get('hashtags') or ['#shorts', '#music'])
    desc = (desc + '\n\n' + tags + '\n\nOriginal song, written and sung with AI.')[:4500]
    if REVIEW:
        # nothing is posted yet: the finished video comes to Telegram with two buttons
        sb_put(f'songs/{job_id}.done.json', json.dumps({'id': job_id, 'video': path, 'yt_title': yt_title, 'desc': desc, 'title': title, 'seconds': info['seconds'], 'mode': mode, 'note': note}).encode(), 'application/json')
        cap = f'🎵 {title} ({info["seconds"]} s, {mode}, {note})\n\nPost it to YouTube channel A?'[:1000]
        sent = False
        try:
            if os.path.getsize(out) < 49 * 1024 * 1024 and TG_TOKEN and TG_CHAT:
                rr = requests.post(f'{TG_API}/bot{TG_TOKEN}/sendVideo', data={'chat_id': TG_CHAT, 'caption': cap, 'supports_streaming': 'true', 'reply_markup': json.dumps(review_buttons(job_id))},
                                   files={'video': open(out, 'rb')}, timeout=300)
                sent = rr.status_code < 300
        except Exception as e:
            print('telegram video failed', e)
        if not sent and TG_TOKEN and TG_CHAT:
            requests.post(f'{TG_API}/bot{TG_TOKEN}/sendMessage', json={'chat_id': TG_CHAT, 'text': cap + '\n\nWatch it here: ' + url, 'reply_markup': review_buttons(job_id)}, timeout=20)
        sb_delete([f'songs/{job_id}.status.json'] + files + extra_files)
        return
    r = post_to_youtube(url, yt_title, desc)
    ok = r.status_code < 300
    try:
        if os.path.getsize(out) < 49 * 1024 * 1024 and TG_TOKEN and TG_CHAT:
            requests.post(f'{TG_API}/bot{TG_TOKEN}/sendVideo', data={'chat_id': TG_CHAT, 'caption': f'🎵 {title} ({info["seconds"]} s)'[:200], 'supports_streaming': 'true'},
                          files={'video': open(out, 'rb')}, timeout=300)
    except Exception as e:
        print('telegram video failed', e)
    if ok:
        tell(f'✅ Channel A: "{title}" is on YouTube ({info["seconds"]} s, {mode}, {note}).\n{r.text[:200]}')
        sb_delete([f'songs/{job_id}.json', f'songs/{job_id}.status.json', path] + files + extra_files)
    else:
        tell(f'⚠️ The song video "{title}" was made but the YouTube upload failed ({r.status_code}): {r.text[:300]}\nVideo: {url}')
        sys.exit(1)


if __name__ == '__main__':
    try:
        act = (sys.argv[2] if len(sys.argv) > 2 else 'make').strip().lower()
        if act == 'post':
            post_job(sys.argv[1])
        elif act == 'skip':
            skip_job(sys.argv[1])
        else:
            main(sys.argv[1])
    except SystemExit:
        raise
    except Exception as e:
        tell('⚠️ Song job FAILED: ' + str(e)[:1500] + ('\n' + RUN_LINK if RUN_LINK else ''))
        traceback.print_exc()
        sys.exit(1)
