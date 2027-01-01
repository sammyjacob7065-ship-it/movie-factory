#!/usr/bin/env python3
"""/newclip lane for channel B (reaction + movie clip Shorts).

ACTION=find  : search a movie (or use a given link), pick the 3 best 2-3 minute moments, send 3 previews to Telegram with buttons 1/2/3
ACTION=make  : the picked moment + reaction faces (made by n8n) -> 9:16 video -> Telegram with Post / Skip buttons
ACTION=post  : the saved video goes to YouTube (channel B)
ACTION=skip  : delete everything of the job
ACTION=faces : (run by hand) make the missing reaction man pictures here on GitHub and report what Agnes answered

env: ACTION JOB QUERY URL PICK  TG_TOKEN TG_CHAT  YT_URL YT_TOKEN
     SUPABASE_URL SUPABASE_SERVICE_KEY SUPABASE_BUCKET  GEMINI_KEYS  [GROQ_KEYS backup AI, AGNES_KEYS faces safety net]  [YT_COOKIES_FILE]
"""
import os, re, sys, json, time, base64, random, subprocess, pathlib, glob, urllib.parse
import requests

HERE = pathlib.Path(__file__).resolve().parent


def clean(v):
    return (v or '').strip().strip('"').strip("'")


ACTION = clean(os.environ.get('ACTION')) or 'find'
_JOB_RAW = clean(os.environ.get('JOB')) or ('c' + str(int(time.time())))
_mch = re.search(r'_ch([ABC])$', _JOB_RAW)
CH = _mch.group(1) if _mch else ''            # channel letter chosen on Telegram (A / B / C), travels inside the job id
JOB = _JOB_RAW[:_mch.start()] if _mch else _JOB_RAW
QUERY = (os.environ.get('QUERY') or '').strip()
SCHED_CH = clean(os.environ.get('SCHED_CH')).upper()
if SCHED_CH not in ('A', 'B', 'C'):
    SCHED_CH = ''
NICHES = {      # what each channel looks for when the timer starts it (one is chosen per day, two are searched together)
    'A': ['yoruba movie latest', 'yoruba drama', 'yoruba love betrayal', 'yoruba family wahala', 'yoruba revenge'],
    'B': ['nollywood drama revenge', 'nollywood betrayal marriage', 'nigerian movie family secrets', 'nollywood rich vs poor', 'nollywood love triangle'],
    'C': ['nollywood comedy english', 'nigerian comedy movie english', 'nollywood funny family english', 'english nollywood comedy full movie', 'nigerian funny movie english'],
}
FLAVOR = {
    'A': 'a strong dramatic Yoruba film scene: a fight, accusation, betrayal, curse, slap or shocking reveal',
    'B': 'a gripping dramatic scene: a betrayal, confrontation, slap, shocking reveal or twist',
    'C': 'a really FUNNY scene in an ENGLISH-language film (not Yoruba, Igbo or Hausa) with a clear punchline or a hilarious reaction that makes people laugh out loud',
}
SCHEDULE_MODE = (clean(os.environ.get('SCHEDULE_MODE')) or 'comedy').lower()   # comedy = English Nollywood comedy films (default); hunt; films; auto = Hunt before 2 pm Lagos, comedy after
# 'auto' (default): timers before 2 pm Lagos time clip The Hunt Game Show, timers after 2 pm clip Nollywood comedy films, on every channel.
# 'hunt' / 'comedy' force one of them all day; 'films' = each channel's own old niche (A Yoruba, B drama, C comedy).
if SCHEDULE_MODE == 'auto':
    _h = int(clean(os.environ.get('LAGOS_HOUR')) or (time.gmtime(time.time() + 3600).tm_hour))
    SCHEDULE_MODE = 'hunt' if _h < 14 else 'comedy'
HUNT_QUERIES = ['the hunt game show nons miraj', 'nons miraj pop the balloon or find love', 'hunt game show ladies edition nons miraj', 'hunt game show men edition nons miraj']
HUNT_FOCUS = ('THIS IS A DATING GAME SHOW (The Hunt: pop the balloon or find love) with a group of people. Pick moments where something controversial or shocking happens that makes viewers argue in the comments: '
              'a rejection, a shameless demand, a balloon being popped, a hot opinion about money, looks or love, a shocking confession, a savage comeback, a heated argument between several people. '
              'It can be one person, two people or the whole group. The first 5 seconds must already hold the conflict, the hot topic or the shock. '
              'End right after the reaction or punchline.')
_HUNT = {'on': False}
MIN_DUR = {'v': 40 * 60}
def sched_flavor():
    """what the timer run wants: comedy for the evening run, otherwise the channel's own flavour"""
    if not SCHED_CH:
        return ''
    return FLAVOR['C'] if SCHEDULE_MODE == 'comedy' else FLAVOR[SCHED_CH]


MIN_VIEWS = 500000          # films below this are skipped (it drops to 200000, then to anything, only if nothing else is found)
MIN_SCORE = 7               # a moment must score at least this (1 to 10) to be shown
URL = clean(os.environ.get('URL'))
PICK = int(clean(os.environ.get('PICK')) or 1)
EXTRA_QUERIES = []
if SCHED_CH and ACTION == 'find' and not URL:
    if not CH:
        CH = SCHED_CH
    _pool = list(HUNT_QUERIES if SCHEDULE_MODE == 'hunt' else (NICHES['C'] if SCHEDULE_MODE == 'comedy' else NICHES[SCHED_CH]))
    random.Random(time.strftime('%Y%m%d%H') + SCHED_CH).shuffle(_pool)
    if SCHEDULE_MODE == 'hunt':
        _HUNT['on'] = True; MIN_DUR['v'] = 12 * 60
    if not QUERY:
        QUERY = _pool[0]
    EXTRA_QUERIES = [q for q in _pool[1:2]]
TG_TOKEN = clean(os.environ.get('TG_TOKEN')); TG_CHAT = clean(os.environ.get('TG_CHAT'))
TG_API = (os.environ.get('TG_API') or 'https://api.telegram.org').rstrip('/')
YT_URL = clean(os.environ.get('YT_URL')); YT_TOKEN = clean(os.environ.get('YT_TOKEN'))
YT_PRIVACY = clean(os.environ.get('YT_PRIVACY')) or 'public'
try:
    CHANNELS = json.loads(os.environ.get('CHANNELS') or '{}')       # {"A": {"url":..., "token":...}, "B": ..., "C": ...}
except Exception:
    CHANNELS = {}
SB_URL = clean(os.environ.get('SUPABASE_URL')).rstrip('/'); SB_KEY = clean(os.environ.get('SUPABASE_SERVICE_KEY'))
BUCKET = clean(os.environ.get('SUPABASE_BUCKET')) or 'betrayer-assets'
HDR = {'Authorization': 'Bearer ' + SB_KEY, 'apikey': SB_KEY}
COOKIES = clean(os.environ.get('YT_COOKIES_FILE'))
GEMINI_KEYS = [k for k in re.split(r'[,\s]+', os.environ.get('GEMINI_KEYS', '')) if k]
GEMINI_MODEL = clean(os.environ.get('GEMINI_MODEL')) or 'gemini-3.8-flash'

W = pathlib.Path(os.environ.get('WORKDIR') or 'clipwork'); W.mkdir(exist_ok=True)
FACES = ['neutral', 'shock', 'laugh', 'angry', 'sad', 'confused', 'smirk']
MOVES = ['none', 'punch', 'shake', 'pulse']
MIN_LEN, MAX_LEN = 90, 175           # seconds per moment: the SCENE decides, it ends right after the payoff (never padded to a fixed length)


# ------------------------------------------------------------------ telegram
def tell(msg, buttons=None):
    print('TG:', msg)
    if not (TG_TOKEN and TG_CHAT):
        return
    body = {'chat_id': TG_CHAT, 'text': msg[:3800]}
    if buttons:
        body['reply_markup'] = {'inline_keyboard': buttons}
    try:
        requests.post(f'{TG_API}/bot{TG_TOKEN}/sendMessage', json=body, timeout=20)
    except Exception as e:
        print('telegram failed', e)


def send_video(path, caption, buttons=None):
    if not (TG_TOKEN and TG_CHAT):
        return False
    data = {'chat_id': TG_CHAT, 'caption': caption[:1000], 'supports_streaming': 'true'}
    if buttons:
        data['reply_markup'] = json.dumps({'inline_keyboard': buttons})
    with open(path, 'rb') as f:
        r = requests.post(f'{TG_API}/bot{TG_TOKEN}/sendVideo', data=data, files={'video': f}, timeout=300)
    print('sendVideo', r.status_code, r.text[:150])
    return r.status_code == 200


# ------------------------------------------------------------------ supabase
def _short_err(r):
    t = (r.text or '').strip()
    if t.startswith('<'):          # an HTML page from the gateway (Cloudflare): say it in plain words
        return 'the storage gateway answered with an error page (it is usually a short hiccup on their side)'
    return t[:200]


def sb_put(path, data, ctype, tries=5):
    """upload with patient retries: gateway errors (520, 502, 503, 504), timeouts and dropped connections usually clear in a minute"""
    waits = [5, 15, 30, 60]
    last = ''
    for k in range(tries):
        try:
            r = requests.post(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers={**HDR, 'Content-Type': ctype, 'x-upsert': 'true'}, data=data, timeout=300)
            if r.status_code < 300:
                return
            last = f'{r.status_code}: {_short_err(r)}'
            if r.status_code < 500 and r.status_code not in (408, 429):
                raise RuntimeError(f'Supabase upload failed ({last})')        # a real refusal (too big, wrong key...): do not retry
        except RuntimeError:
            raise
        except Exception as e:
            last = f'{type(e).__name__}: {str(e)[:150]}'
        print(f'upload try {k + 1}/{tries} failed: {last}')
        if k < tries - 1:
            time.sleep(waits[min(k, len(waits) - 1)])
    raise RuntimeError(f'Supabase upload failed after {tries} tries ({last})')


def sb_put_file(path, local, ctype):
    for attempt in (1, 2):
        try:
            # the file is opened again on every try, because a failed try has already read it
            if ctype.startswith('video/'):
                size = os.path.getsize(local)
                data = None
                with open(local, 'rb') as f:
                    data = f.read()
                sb_put(path, data, ctype, tries=3 if attempt == 1 else 4)
            else:
                with open(local, 'rb') as f:
                    sb_put(path, f.read(), ctype)
            return
        except RuntimeError as e:
            if attempt == 1 and ctype.startswith('video/') and 'after' in str(e) and os.path.getsize(local) > 20 * 1024 * 1024:
                print('still failing, I make the video smaller and try again')
                local = fit_size(local, 22)
                continue
            raise


def sb_json(path):
    try:
        r = requests.get(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers=HDR, timeout=60)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def sb_put_json(path, obj):
    sb_put(path, json.dumps(obj).encode(), 'application/json')


def sb_delete(paths):
    try:
        requests.delete(f'{SB_URL}/storage/v1/object/{BUCKET}', headers={**HDR, 'Content-Type': 'application/json'}, json={'prefixes': paths}, timeout=60)
    except Exception as e:
        print('cleanup failed', e)


def public_url(path):
    return f'{SB_URL}/storage/v1/object/public/{BUCKET}/{path}'


# ------------------------------------------------------------------ yt-dlp
_YT_VARIANT = {'i': 0}
YT_VARIANTS = [        # (extra yt-dlp arguments, use cookies?) - tried in this order when YouTube refuses the normal way
    ([], True),
    (['--extractor-args', 'youtube:player_client=web_embedded,web,tv'], True),
    (['--extractor-args', 'youtube:player_client=mweb,web_safari'], True),
    (['--extractor-args', 'youtube:player_client=web_embedded,web,tv'], False),
    ([], False),
]
YT_RETRY_WORDS = ('player response', 'not a bot', 'sign in', 'unable to extract', 'requested format', 'http error 403', 'http error 429', 'confirm your age', 'nsig', 'challenge')


_JS = {'on': True}
JS_ARGS = ['--js-runtimes', 'deno', '--js-runtimes', 'node', '--remote-components', 'ejs:github']   # lets yt-dlp solve YouTube's speed check (otherwise downloads crawl)


def _ytdlp_once(args, timeout, extra, cookies):
    cmd = ['yt-dlp', '--no-warnings'] + (JS_ARGS if _JS['on'] else []) + (['--cookies', COOKIES] if cookies and COOKIES and os.path.exists(COOKIES) else []) + extra + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 and _JS['on'] and ('no such option' in (r.stderr or '').lower() or 'unrecognized arguments' in (r.stderr or '').lower()):
            print('this yt-dlp does not know the JS options, I go on without them')
            _JS['on'] = False
            cmd = ['yt-dlp', '--no-warnings'] + (['--cookies', COOKIES] if cookies and COOKIES and os.path.exists(COOKIES) else []) + extra + args
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as te:
        tail = ''
        try:
            tail = (te.stderr.decode('utf-8', 'ignore') if isinstance(te.stderr, bytes) else (te.stderr or ''))[-400:]
        except Exception:
            pass
        return 124, '', f'ERROR: TIMEOUT yt-dlp ran more than {timeout} seconds and was stopped. {tail}'
    return r.returncode, (r.stdout or ''), (r.stderr or '')


def ytdlp(args, timeout=900):
    """run yt-dlp. If YouTube refuses (no player response, bot check, 403...), try other ways in turn:
    other player clients, then without cookies. The way that works is remembered for the rest of the run."""
    if any(a.startswith('--extractor-args') for a in args):
        return _ytdlp_once(args, timeout, [], True)
    order = [_YT_VARIANT['i']] + [k for k in range(len(YT_VARIANTS)) if k != _YT_VARIANT['i']]
    rc, out, err = 1, '', ''
    for n, k in enumerate(order):
        extra, ck = YT_VARIANTS[k]
        rc, out, err = _ytdlp_once(args, timeout, extra, ck)
        if rc == 0 or rc == 124:
            if rc == 0 and k != _YT_VARIANT['i']:
                print(f'yt-dlp: way {k} works, I keep it'); _YT_VARIANT['i'] = k
            return rc, out, err
        low = err.lower()
        if not any(w in low for w in YT_RETRY_WORDS):
            return rc, out, err                    # a different problem (private video, deleted...): trying again will not help
        print(f'yt-dlp way {k} failed: {err.strip()[-160:]}')
        time.sleep(4)
    return rc, out, err


def run_cmd(cmd, timeout=1800):
    """run a program; if it fails, raise an error that carries the program's own error text (not just 'exit status 1')"""
    if os.path.basename(cmd[0]) == 'ffmpeg' and '-hide_banner' not in cmd:
        cmd = [cmd[0], '-hide_banner'] + list(cmd[1:])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f'{os.path.basename(cmd[0])} failed (code {r.returncode}): ' + ((r.stderr or r.stdout or '').strip()[-700:] or 'no error text'))
    return r


def why(e):
    """the real reason for any error, with the place in the code where it happened"""
    import traceback
    msg = str(e)
    if isinstance(e, subprocess.CalledProcessError):
        msg = f'{os.path.basename(str(e.cmd[0]))} failed (code {e.returncode}): ' + str(e.stderr or e.output or '')[-500:]
    elif isinstance(e, subprocess.TimeoutExpired):
        msg = f'{os.path.basename(str(e.cmd[0]))} ran more than {e.timeout} seconds and was stopped'
    try:
        tb = traceback.extract_tb(e.__traceback__)
        where = f' [at {tb[-1].name}, line {tb[-1].lineno}]' if tb else ''
    except Exception:
        where = ''
    return f'{type(e).__name__}: {msg.strip()[-800:]}{where}'


def run_link():
    try:
        return f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    except Exception:
        return ''


def explain_ytdlp(err):
    e = err or ''
    if "confirm you" in e and 'bot' in e:
        return ('YouTube says "Sign in to confirm you are not a bot". The cookies have expired. Log in again to the throw-away Google account in a Firefox private window, '
                'export the cookies (cookies.txt add-on, ALL) and replace the GitHub secret YT_COOKIES.')
    lines = [ln.strip() for ln in e.splitlines() if 'ERROR' in ln] or [ln.strip() for ln in e.splitlines() if ln.strip()]
    return (' | '.join(lines[-3:]) or 'no error text')[-450:]


def video_id(url):
    m = re.search(r'(?:v=|youtu\.be/|shorts/|embed/)([\w-]{11})', url)
    return m.group(1) if m else None


def search_movies(query, extra=()):
    items, seen, rc, err = [], set(), 0, ''
    for qq in [query] + list(extra):
        rc1, out1, err1 = ytdlp(['--flat-playlist', '--print', '%(id)s\t%(duration)s\t%(view_count)s\t%(title)s\t%(channel)s',
                                 f'ytsearch25:{qq} full movie'], timeout=120)
        rc, err = (rc1 or rc), (err1 or err)
        for it in _parse_search(out1):
            if it['id'] not in seen:
                seen.add(it['id']); items.append(it)
    if not items and rc != 0:
        raise RuntimeError('YouTube search failed: ' + explain_ytdlp(err))
    return items


def _parse_search(out):
    items = []
    for ln in out.splitlines():
        p = ln.split('\t')
        if len(p) < 5:
            continue
        try:
            dur = float(p[1]) if p[1] not in ('NA', 'None', '') else 0
            views = int(float(p[2])) if p[2] not in ('NA', 'None', '') else 0
        except ValueError:
            continue
        title = p[3]
        if dur < MIN_DUR['v'] or dur > 4 * 3600 or re.search(r'trailer|teaser|review|reaction|scene\b', title, re.I):
            continue
        items.append({'id': p[0], 'duration': dur, 'views': views, 'title': title, 'channel': p[4]})
    return items


def by_views(items):
    """hard rule: only films people really watched. 500k+ views; if fewer than 3 such films, 200k+; if still none, anything."""
    for lim in (MIN_VIEWS, 200000):
        big = [i for i in items if i['views'] >= lim]
        if len(big) >= 3:
            if lim != MIN_VIEWS:
                tell(f'ℹ️ Not enough films with {MIN_VIEWS // 1000}k+ views for this search, so I used films with {lim // 1000}k+ views.')
            return big
    tell('ℹ️ I could not find popular films (200k+ views) for this search, so I used what I found.')
    return items


def pick_movie(items, used):
    fresh = [i for i in items if i['id'] not in used] or items
    fresh = sorted(fresh, key=lambda i: -i['views'])[:5]
    return random.choice(fresh) if fresh else None


def movie_info(url):
    rc, out, err = ytdlp(['--no-playlist', '--skip-download', '--print', '%(id)s\t%(duration)s\t%(title)s\t%(channel)s', url], timeout=120)
    if rc != 0 or '\t' not in out:
        raise RuntimeError('Could not read that link: ' + explain_ytdlp(err))
    p = out.strip().splitlines()[-1].split('\t')
    return {'id': p[0], 'duration': float(p[1]) if p[1] not in ('NA', '') else 0, 'title': p[2], 'channel': p[3]}


# ------------------------------------------------------------------ transcript
def parse_json3(raw, bucket=5):
    """YouTube json3 captions -> list of (seconds, text) grouped every `bucket` seconds"""
    j = json.loads(raw)
    rows = {}
    for ev in j.get('events', []):
        segs = ev.get('segs') or []
        txt = ''.join(s.get('utf8', '') for s in segs).replace('\n', ' ').strip()
        if not txt:
            continue
        t = int(ev.get('tStartMs', 0) / 1000)
        k = t - t % bucket
        rows.setdefault(k, []).append(txt)
    return [(k, ' '.join(v)) for k, v in sorted(rows.items())]


def get_transcript(url, vid):
    d = W / 'sub'; d.mkdir(exist_ok=True)
    ytdlp(['--no-playlist', '--skip-download', '--write-auto-subs', '--write-subs', '--sub-langs', 'en.*,en', '--sub-format', 'json3',
           '-o', str(d / '%(id)s'), url], timeout=300)
    fs = sorted(glob.glob(str(d / f'{vid}*.json3')))
    if not fs:
        return None
    try:
        rows = parse_json3(open(fs[0], encoding='utf-8').read())
    except Exception as e:
        print('subtitle parse failed', e)
        return None
    if len(rows) < 20:
        return None
    return '\n'.join(f'[{t // 60}:{t % 60:02d}] {x}' for t, x in rows)


def whisper_transcript(url, vid, minutes):
    """No subtitles anywhere: listen to the film ourselves (free, on the GitHub machine). Returns the same [m:ss] text as subtitles."""
    try:
        from faster_whisper import WhisperModel
    except Exception as e:
        print('faster-whisper missing', str(e)[:150]); return None
    d = W / 'audio'; d.mkdir(exist_ok=True)
    for f in glob.glob(str(d / '*')):
        os.remove(f)
    rc, out, err = ytdlp(['--no-playlist', '-f', 'worstaudio/bestaudio[abr<=64]/bestaudio', '-o', str(d / 'film.%(ext)s'), url], timeout=1800)
    fs = glob.glob(str(d / 'film.*'))
    if not fs:
        print('audio download failed', explain_ytdlp(err)); return None
    wav = str(d / 'film.wav')
    run_cmd(['ffmpeg', '-y', '-loglevel', 'error', '-i', fs[0], '-ac', '1', '-ar', '16000', wav])
    model = WhisperModel(clean(os.environ.get('WHISPER_MODEL')) or 'base', device='cpu', compute_type='int8')
    rows, t0 = {}, time.time()
    segs, _ = model.transcribe(wav, language='en', vad_filter=True, beam_size=1)
    for sg in segs:
        k = int(sg.start) - int(sg.start) % 10
        rows.setdefault(k, []).append(sg.text.strip())
        if time.time() - t0 > 55 * 60:
            print('whisper time limit reached at', int(sg.start), 's'); break
    if len(rows) < 20:
        return None
    return '\n'.join(f'[{t // 60}:{t % 60:02d}] {" ".join(x)}' for t, x in sorted(rows.items()))


# ------------------------------------------------------------------ gemini
_GN = {'n': 0}


_GM = {'list': None}


def gemini_models():
    """Model names change and old ones get switched off (404). Ask Google which text models exist now; the configured one goes first."""
    if _GM['list'] is not None:
        return _GM['list']
    found, lite, other = [], [], []
    for key in (GEMINI_KEYS or []):
        try:
            r = requests.get('https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=' + key, timeout=30)
            if r.status_code != 200:
                print('model list failed', r.status_code, r.text[:120]); continue
            for m in r.json().get('models', []):
                nm = m.get('name', '').replace('models/', '')
                if 'generateContent' not in (m.get('supportedGenerationMethods') or []):
                    continue
                if any(x in nm for x in ('image', 'tts', 'live', 'audio', 'embed', 'thinking', 'native', 'omni', 'robotics', 'computer', 'veo', 'imagen', 'lyria', 'aqa')):
                    continue
                if 'flash' in nm:
                    (lite if 'lite' in nm else found).append(nm)
                elif nm.startswith('gemini-') and 'pro' not in nm:
                    other.append(nm)        # newer free families that are not called "flash"

            break
        except Exception as e:
            print('model list failed', str(e)[:100])
    found = sorted(set(found), reverse=True)
    lite = sorted(set(lite), reverse=True)
    # newest full flash models first, then flash-lite (a different capacity pool, so it often works when the big one is busy)
    pool = [m for m in found + lite if m != GEMINI_MODEL]
    out = [GEMINI_MODEL] + pool[:3] + [m for m in lite if m != GEMINI_MODEL and m not in pool[:3]][:1]
    out += [m for m in sorted(set(other), reverse=True) if m not in out][:2]
    print('gemini models to try:', out)
    _GM['list'] = out
    return out


_LAST_AI = {'t': 0.0}


def cool(gap):
    """cool-down: keep a pause between two AI calls so Gemini and Groq are never hammered"""
    wait = _LAST_AI['t'] + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    _LAST_AI['t'] = time.time()


def gemini(parts, system, temp=0.7):
    cool(8)
    if not GEMINI_KEYS:
        raise RuntimeError('No GEMINI_KEYS secret in GitHub (add the Gemini keys, separated by commas).')
    body = {'systemInstruction': {'parts': [{'text': system}]}, 'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': {'temperature': temp, 'responseMimeType': 'application/json'}}
    last = ''
    models = gemini_models()
    for model in models:
        busy = 0
        for _ in range(len(GEMINI_KEYS) + 1):
            key = GEMINI_KEYS[_GN['n'] % len(GEMINI_KEYS)]; _GN['n'] += 1
            try:
                r = requests.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}', json=body, timeout=120)
                if r.status_code == 200:
                    txt = ''.join(p.get('text', '') for p in r.json()['candidates'][0]['content']['parts'])
                    return extract_json(txt)
                last = f'{model} {r.status_code} {r.text[:120]}'; print('gemini', last)
                if r.status_code == 404:
                    break  # this model name no longer exists: next model
                if r.status_code in (503, 500):
                    busy += 1
                    if busy >= 2:
                        break  # the model itself is overloaded: other keys will not help, try the next model
            except Exception as e:
                last = str(e)[:150]; print('gemini try failed', last)
            time.sleep(3)
    raise RuntimeError('Gemini did not answer: ' + last)


def extract_json(txt):
    txt = txt.strip()
    txt = re.sub(r'^```(?:json)?|```$', '', txt, flags=re.M).strip()
    try:
        return json.loads(txt)
    except Exception:
        m = re.search(r'(\{.*\}|\[.*\])', txt, re.S)
        return json.loads(m.group(1))


_GQ = {'n': 0}


def shrink_transcript(tr, max_chars=12000):
    """Groq's free plan takes less text per minute, so keep a spread of the whole film: first part of every line, evenly sampled"""
    lines = tr.splitlines()
    if len(tr) <= max_chars:
        return tr
    per = max(40, max_chars // max(1, len(lines)))
    out = [ln[:per] for ln in lines]
    txt = '\n'.join(out)
    while len(txt) > max_chars and len(out) > 50:
        out = out[::2]; txt = '\n'.join(out)
    return txt


_GRM = {'list': None}


def groq_models():
    """Groq switches models off from time to time. Ask Groq which chat models exist today; the configured one goes first if it still exists."""
    if _GRM['list'] is not None:
        return _GRM['list']
    ids = []
    try:
        r = requests.get('https://api.groq.com/openai/v1/models', headers={'Authorization': 'Bearer ' + GROQ_KEYS[0]}, timeout=30)
        if r.status_code == 200:
            ids = [m.get('id', '') for m in r.json().get('data', []) if m.get('active', True)]
        else:
            print('groq model list failed', r.status_code, r.text[:150])
    except Exception as e:
        print('groq model list failed', str(e)[:100])
    bad = ('whisper', 'guard', 'tts', 'playai', 'compound', 'embed', 'distil', 'vision', 'safeguard', 'orpheus')
    ids = [i for i in ids if i and not any(x in i.lower() for x in bad)]
    prefs = ('gpt-oss-120b', 'gpt-oss-20b', 'qwen3.8', 'qwen', 'llama-3.3-70b', 'llama-4', 'kimi', 'llama')
    ranked = []
    for p in prefs:
        for i in sorted(ids):
            if p in i.lower() and i not in ranked:
                ranked.append(i)
    if not ids:
        ids = list(GROQ_FALLBACK); ranked = list(GROQ_FALLBACK)
    out = ([GROQ_MODEL] if GROQ_MODEL in ids else []) + [i for i in ranked if i != GROQ_MODEL][:3]
    print('groq models to try:', out)
    _GRM['list'] = out or [GROQ_MODEL]
    return _GRM['list']


def groq(user_text, system, temp=0.6):
    cool(5)
    if not GROQ_KEYS:
        raise RuntimeError('No GROQ_KEYS secret (fallback AI).')
    last = ''
    for model in groq_models():
        body = {'model': model, 'temperature': temp, 'max_tokens': 6000 if 'gpt-oss' in model else 3000, 'response_format': {'type': 'json_object'},
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user_text}]}
        if 'gpt-oss' in model:
            body['reasoning_effort'] = 'low'        # these models think first; keep it short so the answer is not cut off
        for rnd in range(2):
            gone = False
            for _ in range(len(GROQ_KEYS)):
                key = GROQ_KEYS[_GQ['n'] % len(GROQ_KEYS)]; _GQ['n'] += 1
                try:
                    r = requests.post('https://api.groq.com/openai/v1/chat/completions', headers={'Authorization': 'Bearer ' + key}, json=body, timeout=180)
                    if r.status_code == 200:
                        return extract_json(r.json()['choices'][0]['message']['content'])
                    last = f'{model} {r.status_code} {r.text[:200]}'; print('groq', last)
                    if r.status_code in (404, 400) and 'response_format' in r.text:
                        body.pop('response_format', None); continue
                    if r.status_code == 400 and 'reasoning' in r.text.lower() and 'reasoning_effort' in body:
                        body.pop('reasoning_effort', None); continue
                    if r.status_code in (404, 400):
                        gone = True; break      # this model is not usable: next model
                    if r.status_code in (413, 429):
                        time.sleep(15)
                except Exception as e:
                    last = str(e)[:150]; print('groq try failed', last)
                time.sleep(2)
            if gone:
                break
            time.sleep(8 * (rnd + 1))
    raise RuntimeError('Groq did not answer: ' + last)


MOMENT_SYSTEM = f"""You are the editor of a YouTube Shorts channel that shows a real movie clip (Nollywood, African or Hollywood films) with a silent man in a suit reacting on top.
You are given a movie (transcript with [minutes:seconds] times, or the video itself). Find the 3 BEST moments for the clip.
A moment is ONE continuous scene of {MIN_LEN} to {MAX_LEN} seconds. LET THE SCENE DECIDE THE LENGTH: it starts at the first line of the scene and ends right after the payoff lands (the laugh, the slap, the reveal, the reaction). NEVER stretch a short scene with filler or the next scene just to reach a length, and never cut in the middle of a sentence or a joke. Strong payoff means: a shock, a fight, a betrayal, a reveal, a slap, a confession, a twist.
The 3 moments must not overlap. Never use the first 3 minutes (intro) or the last 3 minutes (end credits).
HARD RULES, HOOK MOMENTS ONLY. A scene is allowed ONLY if ALL of these are true:
1. The first 5 seconds already grab the viewer: a shout, an accusation, a slap, a threat, a shocking line, a loud quarrel, a reveal. No slow build-up, no greetings.
2. The clip tells a small story by itself: a problem, rising tension, and a payoff at the end (a shock, a twist, a punchline, a confession).
3. Someone who has NOT seen the film understands what is going on from the clip alone.
4. It is NOT any of these: walking, driving, greetings, small talk, phone calls without drama, travel, scenery, prayers, introductions, long silent stares, scenes that only set up the story.
Start the clip a few seconds BEFORE the key line so the hook lands in the first seconds. If a scene is not truly a hook scene, leave it out. A short list of great scenes is better than a full list with weak ones.
Give every moment a "score" from 1 to 10 (10 = people stop scrolling). Only give scenes that score {MIN_SCORE} or more.
The audience is NIGERIAN. For each moment write, in SIMPLE English a child can read, with a LIGHT Nigerian pidgin flavour in the captions and hook (for example "Omo! See what she just did", "This one don go too far", "Na so??", "Wahala don start"). Never heavy pidgin, never hard words, never insult anyone. The title stays clear plain English with at most one pidgin word:
- "start" and "end": seconds from the start of the movie (end - start between {MIN_LEN} and {MAX_LEN})
- "title": short, curious, no spoilers of the very end, under 70 characters
- "hook": the first caption, a strong question or shock line that matches what happens in the first 10 seconds, under 60 characters
- "captions": a list of {{"t": seconds from the start of the CLIP, "text": caption}} - about one new caption every 12 to 18 seconds, first one at t=0 (the hook). Each caption reacts to what is happening at that time. Short (under 55 characters), plain words, no hashtags.
- "beats": a list of {{"t": seconds from the start of the CLIP, "face": one of {FACES}, "move": one of {MOVES}}} - the reaction man changes face every 3 to 6 seconds to match the scene (shock when something shocking is said, laugh when funny, angry when someone is wicked, sad when someone suffers). First beat at t=0. Use "punch" on a big shock, "shake" for disbelief, "pulse" for tension, "none" otherwise.
- "why": one short sentence on why this moment is strong.
- "score": a number from 1 to 10.
Answer with JSON only: {{"moments": [ ... 3 items ... ]}}"""


def clean_moments(raw, total, manual=False):
    """validate Gemini's answer: clamp times, drop overlaps, fix beats and captions"""
    items = raw.get('moments') if isinstance(raw, dict) else raw
    out = []
    for m in items or []:
        try:
            s = float(m['start']); e = float(m['end'])
        except Exception:
            continue
        if not manual and e - s > MAX_LEN + 30:
            e = s + MAX_LEN                      # far too long: keep the start (where the hook is), trim the tail
        s = max(0, s)
        if total and not manual:
            if s < 150: s = 150
            if e > total - 150: e = total - 150
        if e - s < (8 if manual else 75):
            continue
        try:
            sc = float(m['score']) if m.get('score') is not None else None
        except Exception:
            sc = None
        if sc is not None and sc < MIN_SCORE and not manual:
            print(f'dropped a weak moment (score {sc:g})')
            continue
        if not manual and any(not (e <= o['start'] or s >= o['end']) for o in out):
            continue
        L = e - s
        beats = []
        for b in m.get('beats') or []:
            try:
                t = float(b['t'])
            except Exception:
                continue
            if 0 <= t < L:
                beats.append({'t': round(t, 2), 'face': b.get('face') if b.get('face') in FACES else 'neutral',
                              'move': b.get('move') if b.get('move') in MOVES else 'none'})
        beats.sort(key=lambda b: b['t'])
        if not beats or beats[0]['t'] > 0.5:
            beats.insert(0, {'t': 0, 'face': 'neutral', 'move': 'none'})
        caps = []
        for c in m.get('captions') or []:
            try:
                t = float(c['t']); tx = str(c['text']).strip()
            except Exception:
                continue
            if tx and 0 <= t < L:
                caps.append({'t': round(t, 2), 'text': tx[:70]})
        caps.sort(key=lambda c: c['t'])
        hook = str(m.get('hook') or '').strip()[:70]
        if not caps or caps[0]['t'] > 1:
            caps.insert(0, {'t': 0, 'text': hook or 'WAIT FOR IT...'})
        out.append({'start': round(s, 1), 'end': round(e, 1), 'title': str(m.get('title') or '').strip()[:90] or 'Nollywood moment',
                    'hook': hook or caps[0]['text'], 'captions': caps, 'beats': beats, 'why': str(m.get('why') or '')[:160]})
        if len(out) == 3:
            break
    return out


# ------------------------------------------------------------------ Groq reads the film in pieces
def _ts(line):
    m = re.match(r'\[(\d+):(\d{2})\]', line)
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def split_transcript(tr, max_chars=9000, overlap=10):
    """cut the subtitles into parts that fit Groq; each part starts a little before the last one ended, so a scene is never cut in half"""
    lines = [ln for ln in tr.splitlines() if ln.strip()]
    parts, cur, size = [], [], 0
    for ln in lines:
        cur.append(ln); size += len(ln) + 1
        if size >= max_chars:
            parts.append(cur); cur = cur[-overlap:]; size = sum(len(x) + 1 for x in cur)
    if len(cur) > overlap or not parts:
        parts.append(cur)
    out = []
    for p in parts:
        a = next((t for t in (_ts(x) for x in p) if t is not None), 0)
        b = next((t for t in (_ts(x) for x in reversed(p)) if t is not None), a)
        out.append((a, b, '\n'.join(p)))
    return out


_MAP = {'cands': None}


def groq_in_pieces(tr, title, total, request, exclude=()):
    """map-reduce for the backup AI: 1) look at every part of the film and note the best scenes, 2) choose the best 3, 3) write the details of each one"""
    want = request.strip() or 'the most gripping, emotional or shocking scenes with a strong hook'
    if _MAP['cands'] is None:
        parts = split_transcript(tr)
        print(f'groq: reading the film in {len(parts)} pieces')
        cands = []
        sys1 = (f'You scan ONE PART of a movie transcript for a Shorts editor. The editor wants: "{want}". '
                f'Find up to 2 scenes in THIS part that match what the editor wants. A scene is one continuous stretch of {MIN_LEN} to {MAX_LEN} seconds. '
                'Use the [minutes:seconds] times and give "start" and "end" in SECONDS from the start of the movie. '
                '"score" is 1 to 10 for how well the scene matches what the editor wants (be strict: 8 or more only if it really matches). '
                'The scene must start with a hook in its first 5 seconds (shout, accusation, slap, threat, shock, reveal or big laugh) and end with a payoff; skip walking, greetings, small talk and set-up scenes. '
                'If nothing in this part matches, return an empty list. Answer with JSON only: {"scenes":[{"start":0,"end":0,"score":0,"title":"","summary":"one short line"}]}')
        for k, (a, b, text) in enumerate(parts, 1):
            try:
                r = groq(f'FILM: {title}\nPART {k} of {len(parts)} (from {a // 60}:{a % 60:02d} to {b // 60}:{b % 60:02d})\n{text}', sys1, temp=0.3)
                for sc in (r.get('scenes') if isinstance(r, dict) else r) or []:
                    try:
                        st, en, sco = float(sc['start']), float(sc['end']), float(sc.get('score', 5))
                    except Exception:
                        continue
                    if en - st < 40 or st < a - 30 or en > b + 30:
                        continue
                    cands.append({'start': st, 'end': en, 'score': sco, 'title': str(sc.get('title') or '')[:80], 'summary': str(sc.get('summary') or '')[:140]})
            except Exception as e:
                print(f'groq piece {k} failed:', why(e)[:200])
            time.sleep(12)          # stay under Groq's per-minute limit
        _MAP['cands'] = cands
        print(f'groq: {len(cands)} candidate scenes')
    cands = [c for c in _MAP['cands'] if not any(not (c['end'] <= x[0] or c['start'] >= x[1]) for x in exclude)]
    if not cands:
        raise RuntimeError('Groq found no matching scene in any piece of the film.')
    strong = [c for c in cands if c['score'] >= MIN_SCORE]
    if not strong:
        raise RuntimeError(f'Groq found no strong hook scene (score {MIN_SCORE}+) in this film.')
    cands = strong
    cands.sort(key=lambda c: -c['score'])
    top = cands[:14]
    picked = []
    try:
        listing = '\n'.join(f'{i}: {int(c["start"] // 60)}:{int(c["start"] % 60):02d}-{int(c["end"] // 60)}:{int(c["end"] % 60):02d} score {c["score"]:.0f} | {c["title"]} | {c["summary"]}' for i, c in enumerate(top))
        r = groq(f'The editor wants: "{want}".\nCandidate scenes:\n{listing}\nPick the 3 that match best. They must be different scenes and should not overlap. Answer with JSON only: {{"pick":[ids]}}',
                 'You choose scenes for a Shorts editor.', temp=0.2)
        for i in (r.get('pick') if isinstance(r, dict) else r) or []:
            try:
                c = top[int(i)]
            except Exception:
                continue
            if c not in picked and not any(not (c['end'] <= p['start'] or c['start'] >= p['end']) for p in picked):
                picked.append(c)
    except Exception as e:
        print('groq pick failed:', why(e)[:200])
    for c in top:                      # fill up with the best scores if the AI picked less than 3
        if len(picked) >= 3:
            break
        if c not in picked and not any(not (c['end'] <= p['start'] or c['start'] >= p['end']) for p in picked):
            picked.append(c)
    picked = picked[:3]
    lines = [ln for ln in tr.splitlines() if ln.strip()]
    items = []
    for c in picked:
        st, en = c['start'], c['end']
        if en - st > MAX_LEN:
            en = st + MAX_LEN
        seg = '\n'.join(ln for ln in lines if (_ts(ln) is not None and st - 15 <= _ts(ln) <= en + 15))
        sysd = (MOMENT_SYSTEM.replace('Find the 3 BEST moments for the clip.', 'Write the details of ONE moment that is already chosen.')
                + f' Give exactly ONE moment in the list. Its "start" is {int(st)} and its "end" is {int(en)} (seconds from the start of the movie). '
                'KEEP THE TEXT SHORT: at most 8 captions and at most 14 beats. The editor wanted: "' + want + '".')
        try:
            r = groq(f'FILM: {title}\nCHOSEN SCENE {int(st)}-{int(en)} seconds. Subtitles:\n{seg[:9000]}', sysd, temp=0.6)
            got = (r.get('moments') if isinstance(r, dict) else r) or []
            m = got[0] if got else {}
        except Exception as e:
            print('groq detail failed:', why(e)[:200]); m = {}
        m['start'], m['end'] = st, en
        m['score'] = max(float(m.get('score') or 0), c['score'])
        m.setdefault('title', c['title'] or 'Nollywood moment')
        items.append(m)
        time.sleep(8)
    return {'moments': items}


# ------------------------------------------------------------------ download
RECONNECT = ['--downloader-args', 'ffmpeg_i:-reconnect 1 -reconnect_streamed 1 -reconnect_on_network_error 1 -reconnect_delay_max 8 -rw_timeout 40000000']
_RECON = {'on': True}


def cut_section(url, start, end, dest, height=720):
    """download only start..end of the movie. Tries the wanted quality first, then lower ones, and remembers what it got.
    Exit code 146 from ffmpeg means the video server stopped answering (network timeout): the first tries now reconnect by themselves,
    and the last try uses one plain 360p file (format 18) instead of separate picture and sound streams."""
    sec = f'*{int(start)}-{int(end)}'
    ladder = []
    for h in (height, 480, 360):
        if h <= height and h not in ladder:
            ladder.append(h)
    errs = []
    tries = [(h, True, 'dash') for h in ladder] + [(ladder[-1], False, 'dash'), (360, False, 'plain')]
    for n, (h, force, mode) in enumerate(tries):
        for f in glob.glob(dest + '.*'):
            os.remove(f)
        if mode == 'plain':
            fmt = '18/b[height<=360][vcodec!=none][acodec!=none]/b[height<=480]'
        else:
            fmt = f'bv*[height<={h}]+ba/b[height<={h}]/b[height<={h}]' if h > 360 else f'bv*[height<={h}]+ba/b[height<={h}]/best[height<={h}]/best'
        args = ['--no-playlist', '--download-sections', sec] + (['--force-keyframes-at-cuts'] if force else []) + (RECONNECT if _RECON['on'] else []) + \
               ['--merge-output-format', 'mp4', '-f', fmt, '-o', dest + '.%(ext)s', url]
        rc, out, err = ytdlp(args, timeout=420 if n == 0 else 300)
        if rc != 0 and _RECON['on'] and re.search(r'unrecognized option|option not found|invalid argument', (err or ''), re.I):
            print('this ffmpeg does not know the reconnect options, I go on without them'); _RECON['on'] = False
        fs = [f for f in glob.glob(dest + '.*') if not f.endswith('.part')]
        print(f'cut {sec} at <= {h}p ({mode}): rc={rc} files={fs}\n{(err or "")[-600:]}')
        if fs and rc == 0:
            cut_section.got = h
            return fs[0]
        why_ = explain_ytdlp(err)
        if 'code 146' in (err or ''):
            why_ = 'the video server stopped answering (network timeout, ffmpeg code 146)'
        errs.append(f'{h}p{"" if force else " no-keyframes"}{" plain" if mode == "plain" else ""}: {why_}')
        if rc == 124 or 'code 146' in (err or ''):
            time.sleep(10)
    raise RuntimeError('Could not download the clip. ' + ' || '.join(errs)[-700:])


cut_section.got = None


def small_preview(src, dest):
    """about 360p so it fits Telegram's 50 MB limit"""
    run_cmd(['ffmpeg', '-y', '-loglevel', 'error', '-i', src, '-vf', 'scale=-2:360', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '30',
             '-c:a', 'aac', '-b:a', '64k', '-movflags', '+faststart', dest])
    return dest


# ------------------------------------------------------------------ the reaction man
# The pictures are normally made by the image pipeline in n8n (/newclip does it by itself the first time) and kept in Supabase at clips/man/<face>.png.
# SAFETY NET: if a picture is still missing when you pick a moment, this script makes it itself with the Agnes keys (secret AGNES_KEYS), so a
# problem in n8n never blocks a video and can be fixed here on GitHub.
GROQ_KEYS = [k for k in re.split(r'[,\s]+', os.environ.get('GROQ_KEYS', '')) if k]
GROQ_MODEL = clean(os.environ.get('GROQ_MODEL')) or 'openai/gpt-oss-120b'      # llama-3.3-70b was shut down for free accounts on 2026-08-16
GROQ_FALLBACK = ['openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'qwen/qwen3.8-27b']   # used only if Groq's own model list cannot be read
AGNES_KEYS = [k for k in re.split(r'[,\s]+', os.environ.get('AGNES_KEYS', '')) if k]
AGNES_URL = os.environ.get('AGNES_URL') or 'https://apihub.agnes-ai.com/v1/images/generations'
MAN = ('close-up head and shoulders portrait of a handsome Black African man in his thirties, short hair, neat trimmed beard, dark navy suit, white shirt, '
       'plain dark blue studio background, face centered in the frame, looking at the camera, sharp realistic photo, no text')
WOMAN = ('close-up head and shoulders portrait of a beautiful Black African woman in her late twenties, neat braids tied back, elegant red blazer over a white top, '
         'plain dark blue studio background, face centered in the frame, looking at the camera, sharp realistic photo, no text')
MAN2 = ('close-up head and shoulders portrait of a Black African man in his forties, short hair with a little grey, short grey beard, charcoal grey suit, light blue shirt, '
        'plain warm brown studio background, face centered in the frame, looking at the camera, sharp realistic photo, no text')
# who reacts on which channel: folder in Supabase and how the person looks
CHANNEL_INFO = {
    'A': {'folder': 'woman', 'who': 'the woman', 'look': WOMAN, 'label': 'A · woman'},
    'B': {'folder': 'man', 'who': 'the man', 'look': MAN, 'label': 'B · MovieeGist'},
    'C': {'folder': 'man2', 'who': 'the second man', 'look': MAN2, 'label': 'C · new man'},
}
FACE_LOOK = {
    'neutral': 'calm serious expression, mouth closed',
    'shock': 'extremely shocked, eyes wide open, mouth open in disbelief',
    'laugh': 'laughing out loud, big smile, eyes squeezed',
    'angry': 'very angry, frowning eyebrows, clenched jaw',
    'sad': 'sad and sorry, downturned mouth, worried eyebrows',
    'confused': 'confused, one eyebrow raised, head tilted slightly',
    'smirk': 'smug half smile, one eyebrow raised',
}
_AG = {'n': 0}


def agnes_picture(prompt, dest, ref_urls=None):
    if not AGNES_KEYS:
        agnes_picture.last_error = 'no AGNES_KEYS'
        return None
    agnes_picture.last_error = ''
    variants = [list(ref_urls)] if ref_urls else [None]
    if ref_urls:   # more ways to hand over the reference picture, in case Agnes cannot fetch the web link
        try:
            rr = requests.get(ref_urls[0], timeout=60)
            if rr.status_code == 200:
                b64 = base64.b64encode(rr.content).decode()
                variants.append([b64])                                  # plain base64
                variants.append(['data:image/png;base64,' + b64])       # data link
        except Exception as e:
            print('could not read reference', e)
    for refs in variants:
        body = {'model': 'agnes-image-2.1-flash', 'prompt': prompt[:1700], 'size': '1K', 'ratio': '16:9'}
        if refs:
            body['prompt'] = ('Use the reference picture for the exact same person: same face, skin tone, hair, beard and clothes. Only the expression changes. ' + prompt)[:1700]
            body['extra_body'] = {'image': refs, 'response_format': 'b64_json'}
        else:
            body['return_base64'] = True
        for rnd in range(1 if (len(variants) > 1 and refs is not variants[-1]) else 2):
            for _ in range(len(AGNES_KEYS)):
                key = AGNES_KEYS[_AG['n'] % len(AGNES_KEYS)]; _AG['n'] += 1
                try:
                    r = requests.post(AGNES_URL, headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, json=body, timeout=170)
                    if r.status_code != 200:
                        agnes_picture.last_error = f'HTTP {r.status_code}: ' + re.sub(r'[A-Za-z0-9_\-]{30,}', '…', r.text)[:260]
                        print('agnes', agnes_picture.last_error)
                        if r.status_code == 400 and refs is not variants[-1]:
                            break   # a bad request will not change with another key: try the next way of sending the picture
                        continue
                    d = (r.json().get('data') or [{}])[0]
                    if d.get('b64_json'):
                        raw = base64.b64decode(re.sub(r'^data:[^,]+,', '', d['b64_json']))
                    elif d.get('url'):
                        raw = requests.get(d['url'], timeout=90).content
                    else:
                        agnes_picture.last_error = 'answer without a picture: ' + re.sub(r'[A-Za-z0-9_\-]{30,}', '…', r.text)[:260]
                        print('agnes', agnes_picture.last_error); continue
                    if len(raw) > 5000:
                        open(dest, 'wb').write(raw)
                        return dest
                    agnes_picture.last_error = f'tiny picture ({len(raw)} bytes)'
                except Exception as e:
                    agnes_picture.last_error = str(e)[:200]; print('agnes try failed', agnes_picture.last_error)
            time.sleep(8)
    return None


agnes_picture.last_error = ''


def repair_bytes(content):
    """n8n's save can store a picture as JSON text: {"type":"Buffer","data":[137,80,...]}. Turn that back into the real picture bytes."""
    try:
        if content[:1] == b'{' and b'"Buffer"' in content[:60]:
            j = json.loads(content.decode('utf-8'))
            if isinstance(j, dict) and isinstance(j.get('data'), list):
                return bytes(j['data'])
    except Exception as e:
        print('repair failed', str(e)[:150])
    return content


def normalize_reference(folder='man'):
    """Agnes must be able to download the neutral picture. Re-save it as a proper PNG with the right content-type
    (the n8n save can leave a wrong type) and print what the public link serves."""
    url = public_url(f'clips/{folder}/neutral.png')
    try:
        h = requests.get(url, timeout=60)
        print('neutral link BEFORE:', h.status_code, h.headers.get('content-type'), len(h.content), 'bytes, starts', h.content[:8])
        if h.status_code != 200 or len(h.content) < 5000:
            return False
        from PIL import Image
        import io
        fixed = repair_bytes(h.content)
        if fixed is not h.content:
            print('neutral picture was saved as JSON text by n8n; recovered', len(fixed), 'picture bytes')
        im = Image.open(io.BytesIO(fixed)).convert('RGB')
        if im.width > 1280:
            im = im.resize((1280, int(im.height * 1280 / im.width)))
        buf = io.BytesIO(); im.save(buf, 'PNG', optimize=True)
        sb_put(f'clips/{folder}/neutral.png', buf.getvalue(), 'image/png')
        h2 = requests.get(url + '?r=' + str(int(time.time())), timeout=60)
        print('neutral link AFTER:', h2.status_code, h2.headers.get('content-type'), len(h2.content), 'bytes')
        return True
    except Exception as e:
        print('normalize failed', str(e)[:200])
        return False


def fetch_face(name, folder='man'):
    """the face picture bytes from Supabase (repairing a JSON-text save and fixing it in Supabase), or None"""
    r = requests.get(public_url(f'clips/{folder}/{name}.png'), timeout=60)
    if r.status_code != 200 or len(r.content) < 5000:
        return None
    data = repair_bytes(r.content)
    if data is not r.content:
        try:
            from PIL import Image
            import io
            im = Image.open(io.BytesIO(data)).convert('RGB')
            buf = io.BytesIO(); im.save(buf, 'PNG', optimize=True); data = buf.getvalue()
            sb_put(f'clips/{folder}/{name}.png', data, 'image/png')
            print('repaired face in Supabase:', name)
        except Exception as e:
            print('face repair failed', name, str(e)[:150]); return None
    return data


def ensure_faces(needed, ch='B'):
    info = CHANNEL_INFO.get(ch) or CHANNEL_INFO['B']
    folder, look = info['folder'], info['look']
    fd = W / 'faces'; fd.mkdir(exist_ok=True)
    have = {}
    told = False
    for name in ['neutral'] + [n for n in needed if n != 'neutral']:
        local = fd / f'{name}.png'
        data = fetch_face(name, folder)
        if data:
            local.write_bytes(data); have[name] = str(local); continue
        # missing: make it here (first time for a new person, or a safety net)
        print('face missing in Supabase, making it here:', folder, name)
        if not told and ch != 'B':
            tell(f'🎨 First time for channel {ch}: making {info["who"]}\'s pictures now. This takes a few minutes, only once.'); told = True
        ref = [public_url(f'clips/{folder}/neutral.png')] if name != 'neutral' and 'neutral' in have else None
        got = agnes_picture(f'{look}, {FACE_LOOK[name]}', str(local), ref)
        if got:
            sb_put_file(f'clips/{folder}/{name}.png', str(local), 'image/png'); have[name] = str(local); continue
        if name == 'neutral':
            raise RuntimeError(f'The pictures for channel {ch} are not ready and I could not make them. Agnes said: {agnes_picture.last_error or "nothing"}')
        print('face unavailable, using neutral:', name, '|', agnes_picture.last_error); have[name] = have['neutral']
        tell(f'⚠️ Could not make the "{name}" face, using the neutral one. Agnes said: {agnes_picture.last_error}')
    return have


# ------------------------------------------------------------------ actions
JUDGE_SYSTEM = """You are a STRICT editor of viral Shorts. You get candidate clips. For each one you see the exact transcript lines (seconds from the start of the film | words) from 15 seconds before its start to 15 seconds after its end.
Decide for each clip: KEEP or DROP.
DROP it if ANY of these is true: the first 5 seconds have no shout, quarrel, shock, accusation, demand, confession or joke; most of it is small talk, greetings, explanation or filler; nothing happens at the end (no payoff: laugh, slap, reveal, comeback, reaction); it would confuse someone who has not seen the film; the wanted kind of scene (given below) is not really there.
If you KEEP it, fix its edges: "start" = the second where the hook line begins (at most 2 seconds before it, at the beginning of a sentence), "end" = right after the payoff line finishes (at most 3 seconds after it, at the end of a sentence). Cut off any boring lead-in and any tail after the payoff. Use only seconds that exist in the lines you were given.
Answer with JSON only: {"verdicts": [{"id": 1, "keep": true, "start": 412, "end": 497, "reason": "short reason"}, ...]}"""


def _tr_rows(tr):
    rows = []
    for ln in tr.splitlines():
        m = re.match(r'^\[(\d+):(\d\d)\]\s*(.*)$', ln)
        if m:
            rows.append((int(m.group(1)) * 60 + int(m.group(2)), m.group(3)))
    return rows


def _shift_moment(m, ns, ne):
    d = ns - m['start']; L = ne - ns
    caps = [{'t': round(c['t'] - d, 2), 'text': c['text']} for c in m['captions'] if 0 <= c['t'] - d < L]
    if not caps or caps[0]['t'] > 1:
        caps.insert(0, {'t': 0, 'text': m['hook'] or 'WAIT FOR IT...'})
    beats = [{'t': round(b['t'] - d, 2), 'face': b['face'], 'move': b['move']} for b in m['beats'] if 0 <= b['t'] - d < L]
    if not beats or beats[0]['t'] > 0.5:
        beats.insert(0, {'t': 0, 'face': 'neutral', 'move': 'none'})
    out = dict(m); out.update({'start': round(ns, 1), 'end': round(ne, 1), 'captions': caps, 'beats': beats})
    return out


_JUDGED = {}
GEM_DOWN = {'n': 0}      # how many times in this run Gemini failed on every model (503 busy, timeouts)


def judge_moments(tr, moments, wanted=''):
    """second, independent check: the AI that picked a scene also scored it itself, which is too kind.
    A strict editor now reads the exact lines of each scene, drops the ones with no hook or no payoff and fixes the cut points to sentence edges."""
    rows = _tr_rows(tr)
    todo = [m for m in moments if (int(m['start']), int(m['end'])) not in _JUDGED]
    if todo and rows:
        blocks = []
        for i, m in enumerate(todo, 1):
            a, b = m['start'] - 15, m['end'] + 15
            lines = '\n'.join(f'{t} | {x}' for t, x in rows if a <= t <= b)
            blocks.append(f'CLIP {i}: currently {int(m["start"])} to {int(m["end"])} seconds\n{lines}')
        text = (f'THE WANTED KIND OF SCENE: {wanted or "a strong hook scene with a payoff"}\n\n' + '\n\n'.join(blocks))
        verdicts = None
        fns = [lambda: gemini([{'text': text}], JUDGE_SYSTEM, temp=0.2), lambda: groq(text, JUDGE_SYSTEM, temp=0.2) if GROQ_KEYS else None]
        if GEM_DOWN['n'] >= 2 and GROQ_KEYS:
            fns = fns[::-1][:1] + fns[:1]        # Gemini is down in this run: Groq judges first
        for fn in fns:
            try:
                r = fn()
                if r:
                    verdicts = r.get('verdicts') if isinstance(r, dict) else r
                    if verdicts:
                        break
            except Exception as e:
                print('judge failed:', str(e)[:160])
        by_id = {}
        for v in verdicts or []:
            try:
                by_id[int(v.get('id'))] = v
            except Exception:
                pass
        for i, m in enumerate(todo, 1):
            key = (int(m['start']), int(m['end']))
            v = by_id.get(i)
            if v is None:
                _JUDGED[key] = m                      # the judge could not answer: keep the scene as it is
                continue
            if not v.get('keep'):
                print(f'judge dropped {key}: {str(v.get("reason"))[:120]}')
                _JUDGED[key] = None
                continue
            try:
                ns, ne = float(v['start']), float(v['end'])
            except Exception:
                _JUDGED[key] = m; continue
            ns, ne = max(ns, m['start'] - 15), min(ne, m['end'] + 15)
            if ne - ns < 35 or ne - ns > MAX_LEN + 30 or ne <= ns:
                _JUDGED[key] = m; continue            # the edges look wrong: keep the original edges
            print(f'judge kept {key} -> {int(ns)} to {int(ne)}: {str(v.get("reason"))[:100]}')
            _JUDGED[key] = _shift_moment(m, ns, ne)
    elif todo:
        for m in todo:
            _JUDGED[(int(m['start']), int(m['end']))] = m
    out = []
    for m in moments:
        j = _JUDGED.get((int(m['start']), int(m['end'])))
        if j and not any(not (j['end'] <= o['start'] or j['start'] >= o['end']) for o in out):
            out.append(j)
    return out


def a_find():
    if SCHED_CH and clean(os.environ.get('SCHED_AUTO')):
        # timer run: if this channel already started today (the first try worked), the backup try stays quiet
        day = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 3600))
        mark = sb_json(f'clips/sched_{SCHED_CH}.json') or {}
        if mark.get('day') == day:
            print(f'channel {SCHED_CH} already started today, backup try stops here')
            return
        sb_put_json(f'clips/sched_{SCHED_CH}.json', {'day': day, 'time': int(time.time())})
    if SCHED_CH and not URL:
        tell(f'🗓 Channel {SCHED_CH} timer: mode = {SCHEDULE_MODE.upper()}, searching "{QUERY}"')
    used = (sb_json('clips/used.json') or {}).get('ids', [])
    candidates = []
    if URL:
        info = movie_info(URL); candidates = [info]
    else:
        if not QUERY:
            raise RuntimeError('Tell me what film to look for, e.g. /newclip nollywood action revenge')
        tell((f'📅 Channel {SCHED_CH} time. ' if SCHED_CH else '') + f'🔎 Looking for a film: {QUERY}' + (f' (+ {EXTRA_QUERIES[0]})' if EXTRA_QUERIES else ''))
        items = search_movies(QUERY, EXTRA_QUERIES)
        if SCHED_CH and SCHEDULE_MODE == 'comedy' and not _HUNT['on']:
            # comedy timers: English-language films only (no Yoruba, Igbo, Hausa)
            eng = [i for i in items if not re.search(r'yoruba|yorùbá|igbo|hausa|ibibio|efik|edo movie|benin', f"{i['title']} {i['channel'] or ''}", re.I)]
            print(f'English filter: {len(items)} films -> {len(eng)}')
            items = eng
        if _HUNT['on']:
            items = [i for i in items if re.search(r'miraj|hunt game', i['channel'] or '', re.I)]
            if not items:
                raise RuntimeError('I could not find The Hunt Game Show episodes for this search. Send a link of an episode instead.')
        elif items:
            items = by_views(items)
        if not items:
            raise RuntimeError('I found no full-length film for that search. Try other words, or send a YouTube link.')
        fresh = [i for i in items if i['id'] not in used] or items
        top = sorted(fresh, key=lambda i: -i['views'])[:(30 if _HUNT['on'] else 16)]
        random.shuffle(top)
        candidates = top[:12]
    tr, info = None, None
    for c in candidates:
        t = get_transcript(f'https://www.youtube.com/watch?v={c["id"]}', c['id'])
        print('subtitles for', c['title'][:60], '->', bool(t))
        if t:
            tr, info = t, c
            break
    if not tr and URL and parse_ranges(QUERY):
        # the owner gave exact times: no need to listen to the whole video, simple captions are fine
        tr, info = '\n', candidates[0]
        tell('ℹ️ This video has no subtitles, so I will use simple captions. Your times stay exact.')
    if not tr and 'yoruba' in (QUERY or '').lower():
        raise RuntimeError('None of the Yoruba films I checked has English subtitles (my ear is not good in Yoruba). Try again later or send me a link of a film with English captions.')
    if not tr:
        # no film with subtitles: listen to one ourselves (free, but slower)
        shorter = sorted([c for c in candidates if (c.get('duration') or 0) <= 105 * 60], key=lambda c: -c['views']) or candidates
        info = shorter[0]
        mins = int((info.get('duration') or 0) // 60)
        tell(f'🎧 None of the {len(candidates)} films I checked has subtitles. I will listen to "{info["title"][:60]}" myself ({mins} min). This takes about 20 to 30 minutes.')
        tr = whisper_transcript(f'https://www.youtube.com/watch?v={info["id"]}', info['id'], mins)
        if not tr:
            raise RuntimeError('This film has no subtitles and I could not transcribe it. Send another search or a YouTube link.')
    url = f'https://www.youtube.com/watch?v={info["id"]}'
    total = info.get('duration') or 0
    vid = info['id']
    tell(f'🎬 Film: {info["title"]} ({info["channel"]}, {int(total // 60)} min). Reading it to find the 3 best moments...')
    if re.search(r'miraj|hunt game', info.get('channel') or '', re.I) or re.search(r'pop the balloon|hunt game', info.get('title') or '', re.I):
        _HUNT['on'] = True
    ranges = parse_ranges(QUERY) if URL else []
    if ranges:
        tell(f'✂️ I will cut exactly the time(s) you gave me: ' + ', '.join(f'{a // 60}:{a % 60:02d} to {b // 60}:{b % 60:02d}' for a, b in ranges) + '. No AI guessing of the cut.')
        moments = manual_moments(tr, info, ranges, total)
        if not moments:
            raise RuntimeError('I could not use those times. Write them like 09:23 to 10:07 (minutes:seconds) after the link.')
        send_previews(url, info, moments, used, vid)
        return
    focus = ''
    if _HUNT['on']:
        focus = '\n' + HUNT_FOCUS + '\n'
        if URL and QUERY:
            focus += f'The owner also asked for: "{QUERY}".\n'
        tell('🎯 The Hunt Game Show: I look for the moments that make people take sides.')
    elif URL and QUERY:
        focus = (f'\nTHE OWNER ASKED FOR THIS KIND OF SCENE: "{QUERY}". All 3 moments must be this kind of scene. '
                 'Look for the scenes that match it best, even if other scenes are more dramatic. If the film has fewer than 3 such scenes, use the closest ones.\n')
        tell(f'🎯 Looking for: {QUERY}')
    elif SCHED_CH:
        focus = (f'\nTHIS VIDEO IS FOR A CHANNEL THAT WANTS: {sched_flavor()}. All moments must be this kind of scene. Only the strongest hook scenes.\n')
    parts = [{'text': f'MOVIE: {info["title"]} ({int(total // 60)} minutes){focus}\nTRANSCRIPT:\n{tr[:350000]}'}]
    full_text = f'MOVIE: {info["title"]} ({int(total // 60)} minutes){focus}\nTRANSCRIPT:\n{tr[:350000]}'
    short_text = f'MOVIE: {info["title"]} ({int(total // 60)} minutes){focus}\nTRANSCRIPT (shortened):\n{shrink_transcript(tr)}'
    errs = []
    told_backup = {'v': False}

    def ask(extra='', patient=240, exclude=()):
        """Gemini first (retried patiently: its 'busy' usually clears in a minute or two), then Groq reading the film in pieces."""
        raw = None
        t_end = time.time() + patient
        while GEM_DOWN['n'] < 2 or not GROQ_KEYS:
            try:
                raw = gemini([{'text': parts[0]['text'] + extra}], MOMENT_SYSTEM)
                GEM_DOWN['n'] = 0
                break
            except Exception as ge:
                errs.append(str(ge)[:200]); print('gemini failed:', errs[-1])
            if time.time() + 30 > t_end:
                GEM_DOWN['n'] += 1
                break
            time.sleep(30)
        if raw is None and GEM_DOWN['n'] >= 2:
            print('Gemini is down in this run: going straight to Groq')
        if raw is None and GROQ_KEYS:
            if not told_backup['v']:
                tell('ℹ️ Gemini is busy, so I let Groq (backup AI) read the film in pieces to find the moments.'); told_backup['v'] = True
            try:
                raw = groq_in_pieces(tr, info['title'], total, (HUNT_FOCUS if _HUNT['on'] else (QUERY if (URL and QUERY) else sched_flavor())), exclude)
            except Exception as qe:
                errs.append(why(qe)[:300]); print('groq failed:', errs[-1])
        return raw

    raw = ask()
    if raw is None:
        raise RuntimeError('No AI could read the film. ' + ' | '.join(errs) + ('' if GROQ_KEYS else ' (GROQ_KEYS secret is empty.)'))
    n_raw = len((raw.get('moments') if isinstance(raw, dict) else raw) or [])
    wanted_txt = HUNT_FOCUS if _HUNT['on'] else (QUERY if (URL and QUERY) else sched_flavor())
    moments = clean_moments(raw, total)
    print(f'AI gave {n_raw} moments, {len(moments)} usable')
    moments = judge_moments(tr, moments, wanted_txt)
    print(f'after the strict check: {len(moments)} kept')
    all_items = list((raw.get('moments') if isinstance(raw, dict) else raw) or [])
    for attempt in range(4):
        if len(moments) >= 3:
            break
        need = 3 - len(moments)
        have = '; '.join(f'{int(m["start"])}-{int(m["end"])} s' for m in moments)
        extra = (f'\nYou already have {len(moments)} usable moment(s): {have or "none"}. Give {need} MORE moment(s) that do NOT overlap those. '
                 f'Every moment must be {MIN_LEN} to {MAX_LEN} seconds long and must be a real hook scene (score {MIN_SCORE}+). If there are no more truly strong scenes, answer with fewer or an empty list. Answer with a list of at most {need} NEW moment(s).\n')
        raw2 = ask(extra, patient=60, exclude=[(m['start'], m['end']) for m in moments])
        if raw2 is None:
            break
        all_items += list((raw2.get('moments') if isinstance(raw2, dict) else raw2) or [])
        more = judge_moments(tr, clean_moments({'moments': all_items}, total), wanted_txt)
        print(f'retry {attempt + 1}: asked for {need} more, now {len(more)} usable')
        if len(more) > len(moments):
            moments = more
    if len(moments) < 1:
        raise RuntimeError('The AI did not give usable moments. ' + (' | '.join(errs) or '') + ' Try again or send another link.')
    if len(moments) < 3:
        tell(f'ℹ️ Only {len(moments)} strong hook moment(s) in this film. I kept the best only, no weak ones.')

    send_previews(url, info, moments, used, vid)


SHORTS_MAX = 180        # a YouTube Short can be 3 minutes at most
TIME_RE = r'(\d{1,2}(?::\d{2}){1,2})'
RANGE_RE = re.compile(TIME_RE + r'\s*(?:-|–|—|to|till|until|->)\s*' + TIME_RE, re.I)


def _secs(t):
    p = [int(x) for x in t.split(':')]
    return p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else p[0] * 60 + p[1]


def parse_ranges(text):
    """the owner can write times next to the link, e.g. 09:23 to 10:07 (minutes:seconds). Returns [(start, end), ...]"""
    out = []
    for a, b in RANGE_RE.findall(text or ''):
        s, e = _secs(a), _secs(b)
        if e > s:
            out.append((s, e))
    return out[:3]


MANUAL_SYSTEM = f"""You are the editor of a YouTube Shorts channel that shows a real movie clip with a silent man in a suit reacting on top.
The owner already CHOSE the exact scene. Do NOT change its times. You are given the subtitles of that scene with [minutes:seconds] times (the scene starts at 0:00 of the clip, but the subtitle times are from the start of the movie).
The audience is NIGERIAN: write in SIMPLE English a child can read, with a LIGHT Nigerian pidgin flavour in captions and hook (for example "Omo! See what she just did", "Na so??"). Never heavy pidgin, no hard words. The film can be a comedy: Nigerian humour often sits in the way people talk, so read the lines carefully and point at the funny line.
Answer with JSON only: {{"title": "short curious title under 70 characters", "hook": "first caption under 60 characters that matches the first 10 seconds",
"captions": [{{"t": seconds from the start of the CLIP, "text": "caption under 55 characters"}}] (about one every 12 to 18 seconds, first at t=0),
"beats": [{{"t": seconds from the start of the CLIP, "face": one of {FACES}, "move": one of {MOVES}}}] (change face every 3 to 6 seconds to match the scene, first at t=0),
"why": "one short sentence on why this scene works"}}"""


def manual_moments(tr, info, ranges, total):
    """build moments from the owner's own times. The AI only writes the title, captions and reactions; the times stay exactly as the owner gave them."""
    out = []
    for (s, e) in ranges:
        if total and s >= total:
            tell(f'⚠️ {s // 60}:{s % 60:02d} is after the end of the film ({int(total // 60)} min). Skipped.')
            continue
        if total and e > total:
            e = int(total)
        if e - s > SHORTS_MAX:
            tell(f'✂️ {s // 60}:{s % 60:02d} to {e // 60}:{e % 60:02d} is longer than 3 minutes. A Short can only be 3 minutes, so I cut it at {(s + SHORTS_MAX) // 60}:{(s + SHORTS_MAX) % 60:02d}.')
            e = s + SHORTS_MAX
        if e - s < 8:
            tell('⚠️ That time range is too short to make a clip. Skipped.')
            continue
        lines = [ln for ln in tr.splitlines() if ln.strip() and (_ts(ln) is not None) and s - 2 <= _ts(ln) <= e + 2]
        text = '\n'.join(lines)[:30000] or '(no subtitles in this part)'
        user = f'MOVIE: {info["title"]}\nTHE SCENE: {s // 60}:{s % 60:02d} to {e // 60}:{e % 60:02d} ({e - s} seconds long)\nSUBTITLES OF THE SCENE:\n{text}'
        raw = None
        if GEM_DOWN['n'] < 2 or not GROQ_KEYS:
            try:
                raw = gemini([{'text': user}], MANUAL_SYSTEM)
            except Exception as ge:
                print('gemini failed (manual):', str(ge)[:200])
        if raw is None and GROQ_KEYS:
            try:
                raw = groq(user, MANUAL_SYSTEM, temp=0.5)
            except Exception as qe:
                print('groq failed (manual):', why(qe)[:200])
        if isinstance(raw, list):
            raw = raw[0] if raw else {}
        if not isinstance(raw, dict):
            raw = {}
            tell('ℹ️ The AI is busy, so I used a simple caption. Your times are exact.')
        m = clean_moments({'moments': [dict(raw, start=s, end=e)]}, 0, manual=True)
        out.append(m[0])
    return out


def send_previews(url, info, moments, used, vid):
    job = {'id': JOB, 'url': url, 'movie': info, 'moments': moments, 'hunt': _HUNT['on'], 'time': int(time.time())}
    sb_put_json(f'clips/{JOB}/job.json', job)
    sb_put_json('clips/used.json', {'ids': (used + [vid])[-60:]})

    for i, m in enumerate(moments, 1):
        try:
            raw_clip = cut_section(url, m['start'], m['end'], str(W / f'p{i}'), height=360)
            prev = small_preview(raw_clip, str(W / f'prev{i}.mp4'))
            ok = send_video(prev, f'{i}️⃣ {m["title"]}\n🪝 {m["hook"]}\n⏱ {int(m["end"] - m["start"])} s · starts at {int(m["start"] // 60)}:{int(m["start"] % 60):02d}\n💡 {m["why"]}')
            if not ok:
                tell(f'{i}. {m["title"]}\n🪝 {m["hook"]}\n(preview video could not be sent)')
        except Exception as e:
            tell(f'{i}. {m["title"]} — preview failed: {why(e)}')
    sfx = f'_ch{CH}' if CH else ''
    btn = [[{'text': f'✅ Make {i}', 'callback_data': f'clip_pick:{JOB}{sfx}:{i}'} for i in range(1, len(moments) + 1)],
           [{'text': '🗑 None of these', 'callback_data': f'clip_skip:{JOB}{sfx}'}]]
    tell((f'Channel {CH}: ' if CH else '') + 'Which moment should I make into the Short?', btn)


def fit_size(path, limit_mb=44):
    """Supabase free storage refuses files over 50 MB. If the video is bigger than the limit, re-encode it to fit
    (a smaller picture size gives better quality for the same bytes)."""
    limit = limit_mb * 1024 * 1024
    size = os.path.getsize(path)
    if size <= limit:
        return path
    pr = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path], capture_output=True, text=True)
    dur = max(1.0, float((pr.stdout or '0').strip() or 0))
    total_bps = limit * 8 / dur * 0.96
    vbps = int(total_bps - 128000)
    small = path[:-4] + '_small.mp4'
    vf = 'scale=720:1280:flags=lanczos' if vbps < 2800000 else 'scale=1080:1920:flags=lanczos'
    print(f'video is {size // 1048576} MB, shrinking to about {limit_mb} MB ({vbps // 1000} kbps, {vf})')
    run_cmd(['ffmpeg', '-y', '-loglevel', 'error', '-i', path, '-vf', vf, '-c:v', 'libx264', '-preset', 'medium',
             '-b:v', str(vbps), '-maxrate', str(int(vbps * 1.25)), '-bufsize', str(vbps * 2),
             '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', small], timeout=1800)
    if os.path.getsize(small) > limit * 1.06:       # still too big: one more, tighter pass
        vb2 = int(vbps * 0.8)
        run_cmd(['ffmpeg', '-y', '-loglevel', 'error', '-i', path, '-vf', 'scale=720:1280:flags=lanczos', '-c:v', 'libx264', '-preset', 'medium',
                 '-b:v', str(vb2), '-maxrate', str(int(vb2 * 1.25)), '-bufsize', str(vb2 * 2), '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', small], timeout=1800)
    print(f'now {os.path.getsize(small) // 1048576} MB')
    return small


def with_outro(caps, L):
    """every clip ends with the caption PLEASE SUBSCRIBE FOR MORE in its last 4 seconds. The caption before it (for the Hunt: the
    'who is wrong?' question) keeps its place and stays up until the outro starts."""
    caps = [dict(c) for c in caps]
    if caps and caps[-1]['t'] > L - 9:
        prev = caps[-2]['t'] if len(caps) > 1 else -3
        caps[-1]['t'] = round(max(prev + 3, L - 9, 0), 2)
    caps = [c for c in caps if c['t'] < L - 5 and 'SUBSCRIBE' not in c['text'].upper()]
    caps.append({'t': round(max(L - 4.0, 0), 2), 'text': 'PLEASE SUBSCRIBE FOR MORE'})
    return caps


def a_make():
    job = sb_json(f'clips/{JOB}/job.json')
    if not job:
        raise RuntimeError('That clip job is no longer saved. Send /newclip again.')
    if PICK < 1 or PICK > len(job['moments']):
        raise RuntimeError('Pick 1, 2 or 3.')
    m = job['moments'][PICK - 1]
    if not CH:
        btns = [[{'text': CHANNEL_INFO[c]['label'], 'callback_data': f'clip_pick:{JOB}_ch{c}:{PICK}'} for c in 'ABC']]
        tell(f'🎯 Moment {PICK}: {m["title"]}\n\nWhich channel is this video for? Your choice decides who reacts on top:\nA = the woman, B = the man, C = the second man.', btns)
        return
    tell(f'🛠 Making moment {PICK} for channel {CH}: {m["title"]}')
    faces = ensure_faces(sorted({b['face'] for b in m['beats']}), CH)
    movie = cut_section(job['url'], m['start'], m['end'], str(W / 'movie'), height=720)
    if cut_section.got and cut_section.got < 720:
        tell(f'ℹ️ YouTube only gave me {cut_section.got}p for this clip, so the picture will be a bit soft.')
    plan = {'movie': os.path.abspath(movie), 'faces': {k: os.path.abspath(v) for k, v in faces.items()}, 'title': m['title'],
            'movie_title': short_tag_title(clean_movie_title(job['movie'].get('title'))),
            'captions': with_outro(m['captions'], m['end'] - m['start']), 'beats': m['beats'], 'fill': 'crop'}
    pj = W / 'plan.json'; pj.write_text(json.dumps(plan))
    out = str(W / 'final.mp4')
    run_cmd([sys.executable, str(HERE / 'assemble_clip.py'), str(pj), out], timeout=2400)
    out = fit_size(out)
    size = os.path.getsize(out)
    sb_put_file(f'clips/{JOB}/final.mp4', out, 'video/mp4')
    job['made'] = {'pick': PICK, 'title': m['title'], 'hook': m['hook'], 'movie_title': job['movie']['title'], 'channel': CH}
    sb_put_json(f'clips/{JOB}/job.json', job)
    cap = f'🎞 {m["title"]}\n{int(m["end"] - m["start"])} s · channel {CH}'
    btn = [[{'text': f'✅ Post to channel {CH}', 'callback_data': f'clip_post:{JOB}_ch{CH}'}, {'text': '🗑 Skip it', 'callback_data': f'clip_skip:{JOB}_ch{CH}'}]]
    if size < 49 * 1024 * 1024 and send_video(out, cap, btn):
        return
    tell(f'{cap}\n(too big for Telegram: {size // 1048576} MB) Watch: {public_url(f"clips/{JOB}/final.mp4")}', btn)


JUNK = re.compile(r'\b(full\s*movie|full\s*film|latest|new|nigerian|nollywood|african|ghana(?:ian)?|movies?|films?|20\d\d|hd|official|trending|part\s*\d+|episode\s*\d+)\b', re.I)


def clean_movie_title(raw):
    """'MY HOUSEMATE- NIGERIAN MOVIES 2026 LATEST FULL MOVIE (BOLAJI OGUNMOLA TV and BabarexTV)' -> 'My Housemate'"""
    raw = raw or ''
    head = re.split(r'[\(\[]', raw, 1)[0]
    t = head if len(head.strip()) >= 3 else re.sub(r'[\(\[][^\)\]]*[\)\]]', ' ', raw)
    parts = [p.strip() for p in re.split(r'\s*[|\u2013\u2014]\s*|\s-\s|-\s|\s-|:', t) if p.strip()]
    best = ''
    for p in parts:
        c = re.sub(r'\s+', ' ', JUNK.sub(' ', p)).strip(' -|:,.!')
        if len(c) >= 3:
            best = c
            break
    if not best:
        best = re.sub(r'\s+', ' ', JUNK.sub(' ', t)).strip(' -|:,.!') or (raw or '').strip()
    if best.isupper() or best.islower():
        best = best.title()
    return best[:80]


def short_tag_title(t):
    """film title for the small red box: short, no full stop at the end"""
    t = (t or '').strip()
    m = re.match(r'^(.{4,}?)\.\s+\S', t)          # "A Child Called Stay. Starring ..." -> "A Child Called Stay"
    if m:
        t = m.group(1)
    if len(t) > 24:
        out = ''
        for w in t.split():
            if len((out + ' ' + w).strip()) > 24:
                break
            out = (out + ' ' + w).strip()
        t = out or t[:24]
    return t.strip(' .,-:;|!').upper()


def a_post():
    job = sb_json(f'clips/{JOB}/job.json')
    if not job or not job.get('made'):
        raise RuntimeError('That video is no longer saved (already posted or skipped).')
    mm = job['made']
    ch = CH or mm.get('channel') or 'B'
    cinfo = CHANNELS.get(ch) or {}
    yt_url = cinfo.get('url') or YT_URL
    yt_token = cinfo.get('token') or YT_TOKEN
    if not yt_url or not yt_token:
        raise RuntimeError(f'No upload address or token for channel {ch}. Add the GitHub secret CHANNELS.')
    yt_title = (clean_movie_title(mm.get('movie_title')) or mm['title'])
    desc = (f'{mm["hook"]}\n\n🎬 {mm["movie_title"]}\n\nClip from the movie "{mm["movie_title"]}". Watch the full film on its original channel.\n\n' + ('What do you think? Tell us in the comments 👇\n\n' if job.get('hunt') else '') + f'#moviegist #movieclips #nollywood #hollywood #shorts')
    r = requests.post(yt_url, headers={'x-api-token': yt_token, 'Content-Type': 'application/json'},
                      json={'video_url': public_url(f'clips/{JOB}/final.mp4'), 'title': (yt_title + ' #shorts')[:100], 'description': desc,
                            'privacy': YT_PRIVACY, 'thumbnail_url': None}, timeout=900)
    if r.status_code < 300:
        link = ''
        try:
            rj = r.json()
            link = rj.get('video_url') or (f"https://youtube.com/watch?v={rj['video_id']}" if rj.get('video_id') else '')
        except Exception:
            pass
        tell(f'✅ Channel {ch}: "{yt_title}" is on YouTube.\n' + (link or r.text[:200]))
        sb_delete([f'clips/{JOB}/job.json', f'clips/{JOB}/final.mp4'])
    else:
        tell(f'⚠️ The YouTube upload failed ({r.status_code}): {r.text[:300]}\nThe video is still saved. Press Post again to retry.',
             [[{'text': f'✅ Post to channel {ch}', 'callback_data': f'clip_post:{JOB}_ch{ch}'}, {'text': '🗑 Skip it', 'callback_data': f'clip_skip:{JOB}_ch{ch}'}]])
        raise SystemExit(1)


def a_faces():
    """run by hand from GitHub (action = faces): makes the missing reaction pictures. Put letters in the query: A, B, C or ABC (default B)."""
    if not AGNES_KEYS:
        raise RuntimeError('No AGNES_KEYS secret on GitHub.')
    chs = [c for c in (QUERY.upper() or 'B') if c in 'ABC'] or ['B']
    fd = W / 'faces'; fd.mkdir(exist_ok=True)
    report = []
    for ch in chs:
        info = CHANNEL_INFO[ch]; folder = info['folder']
        made, failed = [], []
        if ch == 'B':
            normalize_reference(folder)
        for name in list(FACE_LOOK):
            if fetch_face(name, folder):
                continue
            local = fd / f'{ch}_{name}.png'
            ref = [public_url(f'clips/{folder}/neutral.png')] if name != 'neutral' else None
            got = agnes_picture(f'{info["look"]}, {FACE_LOOK[name]}', str(local), ref)
            if got:
                sb_put_file(f'clips/{folder}/{name}.png', str(local), 'image/png'); made.append(name)
            else:
                failed.append(name)
                if name == 'neutral':
                    break
        line = f'Channel {ch} ({info["who"]}): made ' + (', '.join(made) or 'none')
        line += ('. FAILED: ' + ', '.join(failed) + ' | Agnes said: ' + (agnes_picture.last_error or 'nothing')) if failed else '. All 7 are ready.'
        report.append(line)
    tell('🎨 ' + '\n'.join(report))


def a_skip():
    sb_delete([f'clips/{JOB}/job.json', f'clips/{JOB}/final.mp4'])
    tell('🗑 Skipped. Send /newclip for another one.')


if __name__ == '__main__':
    try:
        {'find': a_find, 'make': a_make, 'post': a_post, 'skip': a_skip, 'faces': a_faces}[ACTION]()
    except SystemExit:
        raise
    except Exception as e:
        import traceback; traceback.print_exc()
        tell(f'⚠️ Clip lane ({ACTION}) stopped: {why(e)}' + (f'\n\nFull log: {run_link()}' if run_link() else ''))
        print('FAILED:', why(e))
        raise SystemExit(1)
