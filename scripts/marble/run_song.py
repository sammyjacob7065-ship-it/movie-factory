#!/usr/bin/env python3
"""Marble song video: pick song + look, make voice, render, upload to Supabase, post to YouTube channel A, tell Telegram.
usage: python scripts/marble/run_song.py [song_id]   (env: SUPABASE_*, TG_TOKEN, TG_CHAT)"""
import json, os, random, subprocess, sys, time, traceback, re
import requests

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import songs, marble2

clean = lambda s: re.sub(r'\s+', '', s or '')
SB_URL = clean(os.environ.get('SUPABASE_URL')); SB_KEY = clean(os.environ.get('SUPABASE_SERVICE_KEY'))
BUCKET = clean(os.environ.get('SUPABASE_BUCKET')) or 'betrayer-assets'
TG_TOKEN = clean(os.environ.get('TG_TOKEN')); TG_CHAT = clean(os.environ.get('TG_CHAT'))
YT_URL = 'https://footymedianews.vercel.app/api/youtube/post-video'      # channel A
YT_TOKEN = 'Samson7065'
TTS = 'https://openai-edge-tts-9mrp.onrender.com/v1/audio/speech'
VOICE = 'en-NG-AbeoNeural'
W = os.path.join(HERE, 'work'); os.makedirs(W, exist_ok=True)
HDR = {'Authorization': 'Bearer ' + SB_KEY, 'apikey': SB_KEY}

INTRO = ['Guess the song!', 'Can you guess this song?', 'Guess the song before it ends!', 'Name this song. Go!', 'Only a genius can guess this song.', 'Guess the song. Do not cheat.']
OUTRO = ['Did you get it? It was {t}. Comment your answer, and subscribe.', 'It was {t}! Tell me if you got it right, and subscribe for more.',
         'The song was {t}. Comment how many you guessed, and subscribe.', 'Did you know it? It was {t}. Subscribe for the next one.']


def tell(msg):
    if not (TG_TOKEN and TG_CHAT): print('TG:', msg); return
    try: requests.post(f'https://api.telegram.org/bot{TG_TOKEN}/sendMessage', json={'chat_id': TG_CHAT, 'text': msg[:3800]}, timeout=20)
    except Exception as e: print('telegram failed', e)


def sb_get_json(path):
    try:
        r = requests.get(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers=HDR, timeout=30)
        return r.json() if r.status_code == 200 else None
    except Exception: return None


def sb_put(path, data, ctype):
    r = requests.post(f'{SB_URL}/storage/v1/object/{BUCKET}/{path}', headers={**HDR, 'Content-Type': ctype, 'x-upsert': 'true'}, data=data, timeout=600)
    if r.status_code >= 300: raise RuntimeError(f'Supabase upload failed {r.status_code}: {r.text[:200]}')


def public_url(path):
    pu = f'{SB_URL}/storage/v1/object/public/{BUCKET}/{path}'
    try:
        if requests.head(pu, timeout=30).status_code == 200: return pu
    except Exception: pass
    r = requests.post(f'{SB_URL}/storage/v1/object/sign/{BUCKET}/{path}', headers={**HDR, 'Content-Type': 'application/json'}, json={'expiresIn': 7200}, timeout=30)
    r.raise_for_status(); s = r.json().get('signedURL') or r.json().get('signedUrl')
    return SB_URL + '/storage/v1' + s if s.startswith('/object') else SB_URL + s


def speak(text, name):
    for i in range(4):
        try:
            r = requests.post(TTS, json={'input': text, 'voice': VOICE, 'response_format': 'mp3', 'speed': 1.0}, timeout=120)
            if r.status_code == 200 and len(r.content) > 2000:
                mp3 = os.path.join(W, name + '.mp3'); wav = os.path.join(W, name + '.wav'); open(mp3, 'wb').write(r.content)
                subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', mp3, '-ar', '44100', '-ac', '1', wav], check=True)
                return wav
            print('tts status', r.status_code)
        except Exception as e: print('tts try', i, e)
        time.sleep(8 * (i + 1))
    return None


def main():
    forced = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in songs.LIB else None
    rec = sb_get_json('marble/recent.json') or {'songs': [], 'looks': []}
    ids = list(songs.LIB)
    fresh = [s for s in ids if s not in rec['songs'][-min(len(ids) - 1, 15):]]
    sid = forced or random.choice(fresh or ids)
    song = songs.make(sid, random.randrange(10 ** 9))
    rnd = random.Random()
    for _ in range(20):
        st = dict(layout=rnd.choice(marble2.LAYOUTS), skin=rnd.choice(marble2.SKINS), backdrop=rnd.choice(marble2.BACKDROPS), ball=rnd.choice(marble2.BALLS))
        if st not in rec['looks'][-6:] and st['layout'] != (rec['looks'][-1]['layout'] if rec['looks'] else ''): break
    song['style'] = st
    title = re.sub(r'\s*\(.*?\)', '', song['title']).strip()
    voice = {}
    vi = speak(rnd.choice(INTRO), 'intro'); vo = speak(rnd.choice(OUTRO).format(t=title), 'outro')
    if vi: voice['intro'] = vi
    if vo: voice['outro'] = vo
    song['voice'] = voice
    out = os.path.join(W, 'song.mp4')
    info = marble2.render(song, out, 1.0)
    print(info)
    stamp = int(time.time()); path = f'marble/{stamp}_{sid}.mp4'
    sb_put(path, open(out, 'rb').read(), 'video/mp4')
    url = public_url(path)
    yt_title = rnd.choice(['Guess The Song 🎵 Marble Music', 'Can You Guess This Song? 🎵', 'Guess The Song Challenge 🎶', 'Only Geniuses Guess This Song 🎵'])
    desc = f'Guess the song! 🎵 The answer: {title}.\nComment your answer and subscribe for a new song game every day.\n\n#shorts #guessthesong #marblemusic #musicgame #satisfying'
    r = requests.post(YT_URL, headers={'x-api-token': YT_TOKEN, 'Content-Type': 'application/json'},
                      json={'video_url': url, 'title': yt_title, 'description': desc, 'privacy': 'public', 'thumbnail_url': None}, timeout=900)
    ok = r.status_code < 300
    rec['songs'] = (rec['songs'] + [sid])[-40:]; rec['looks'] = (rec['looks'] + [st])[-20:]
    try: sb_put('marble/recent.json', json.dumps(rec).encode(), 'application/json')
    except Exception as e: print('recent not saved', e)
    note = 'with voice' if len(voice) == 2 else ('NO voice (voice service did not answer)' if not voice else 'only one voice line')
    if ok: tell(f'🎵 Channel A: "{title}" uploaded ({info["seconds"]} s, {st["layout"]}/{st["backdrop"]}, {note}).\n{r.text[:200]}')
    else:
        tell(f'⚠️ Channel A: video "{title}" was made but YouTube upload failed ({r.status_code}): {r.text[:300]}\nVideo: {url}'); sys.exit(1)


if __name__ == '__main__':
    try: main()
    except SystemExit: raise
    except Exception as e:
        tell('⚠️ Channel A song video FAILED: ' + repr(e)[:300]); traceback.print_exc(); sys.exit(1)
