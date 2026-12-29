#!/usr/bin/env python3
"""Builds the 9:16 reaction Short.
top    : reaction man (pictures + code motion) with the hook caption on it
middle : the real movie clip (own audio)
bottom : blurred band (YouTube hides it); film title is a red box on the movie
Usage: assemble_clip.py plan.json out.mp4
plan.json = {"movie": "clip.mp4", "faces": {"shock":"faces/shock.png", ...}, "title": "...", "hook": "...",
             "captions": [{"t": 0, "text": "..."}, {"t": 14, "text": "..."}],
             "beats": [{"t": 0.0, "face": "neutral", "move": "punch|shake|pulse|none"}...], "font": "path.ttf"?}
"""
import sys, os, json, math, subprocess, textwrap, glob
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1080, 1920
TOP_H, MID_H, BOT_H = 580, 1020, 320
FPS = 30


def find_font(plan, bold=True):
    if plan.get('font') and os.path.exists(plan['font']):
        return plan['font']
    for p in glob.glob('/usr/share/fonts/**/*.ttf', recursive=True) + glob.glob('/usr/share/fonts/**/*.otf', recursive=True):
        n = os.path.basename(p).lower()
        if bold and ('bold' in n or 'black' in n) and 'italic' not in n and 'mono' not in n:
            return p
    return None


def src_height(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=height', '-of', 'csv=p=0', path], capture_output=True, text=True)
    try:
        return int(r.stdout.strip().splitlines()[0])
    except Exception:
        return 720


def probe(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height',
                        '-of', 'json', path], capture_output=True, text=True)
    j = json.loads(r.stdout)
    dur = float(j['format']['duration'])
    has_a = any(s.get('codec_type') == 'audio' for s in j['streams'])
    return dur, has_a


def cover(img, w, h, zoom=1.0, dx=0, dy=0):
    iw, ih = img.size
    s = max(w / iw, h / ih) * zoom
    nw, nh = int(iw * s) + 1, int(ih * s) + 1
    im = img.resize((nw, nh), Image.BILINEAR)
    x = (nw - w) // 2 + int(dx); y = (nh - h) // 2 + int(dy)
    x = max(0, min(nw - w, x)); y = max(0, min(nh - h, y))
    return im.crop((x, y, x + w, y + h))


def wrap_caption(draw, text, font, maxw):
    words = text.split(); lines = []; cur = ''
    for w_ in words:
        t = (cur + ' ' + w_).strip()
        if draw.textlength(t, font=font) <= maxw:
            cur = t
        else:
            if cur: lines.append(cur)
            cur = w_
    if cur: lines.append(cur)
    return lines


def caption_layer(text, font_path, w, h, size=56):
    """transparent layer with big white text, black outline, bottom of the top strip"""
    lay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
    lines = wrap_caption(d, text.upper(), font, w - 120)[:3]
    lh = size + 12
    y = h - 30 - lh * len(lines)
    for ln in lines:
        tw = d.textlength(ln, font=font)
        x = (w - tw) / 2
        d.text((x, y), ln, font=font, fill=(255, 255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))
        y += lh
    return lay


def bottom_fill():
    """not used any more: the bottom band is a blurred copy of the movie (made in ffmpeg)"""
    return None


def movie_tag(text, font_path):
    """film title: see-through white box with a yellow outline and bold black text.
    Top-right of the movie area, pulled in from the edge (same place as before)."""
    lay = Image.new('RGBA', (W, MID_H), (0, 0, 0, 0))
    text = (text or '').strip()
    if not text:
        return lay
    d = ImageDraw.Draw(lay)
    size, maxw, padx, pady = 40, 600, 30, 14
    def fit(sz):
        return ImageFont.truetype(font_path, sz) if font_path else ImageFont.load_default()
    font = fit(size)
    while d.textlength(text, font=font) > maxw and size > 28:
        size -= 2; font = fit(size)
    while d.textlength(text, font=font) > maxw and len(text) > 6:
        text = text[:-2].rstrip()
    tw = d.textlength(text, font=font)
    bw, bh = int(tw + padx * 2), int(size + pady * 2 + 4)
    x1, y0 = W - 120, 28
    x0, y1 = x1 - bw, y0 + bh
    box = Image.new('RGBA', (W, MID_H), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle((x0, y0, x1, y1), radius=14, fill=(255, 255, 255, 110))   # see-through white glass
    lay = Image.alpha_composite(lay, box)
    d = ImageDraw.Draw(lay)
    d.rounded_rectangle((x0, y0, x1, y1), radius=14, outline=(255, 196, 0, 255), width=5)       # yellow outline
    d.text((x0 + padx, y0 + pady - 3), text, font=font, fill=(0, 0, 0, 255))
    return lay


SUB_W, SUB_H, SUB_SECS = 400, 200, 8.0
TAP_AT = 4.0        # the finger taps the button at this second


def _arrow(d, x, y, k):
    pts = [(0, 0), (0, 30), (8, 23), (14, 36), (20, 33), (14, 21), (24, 21)]
    pts = [(x + px * k, y + py * k) for px, py in pts]
    d.polygon(pts, fill=(255, 255, 255, 255), outline=(0, 0, 0, 255))


def subscribe_frame(t, font_path, ss=2):
    """one frame (RGBA) of the Subscribe pop-up at time t seconds: pops in, a finger taps, it turns to Subscribed, fades out"""
    cw, ch = SUB_W * ss, SUB_H * ss
    lay = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
    # pop in with a small bounce, fade out at the end
    if t < 0.35:
        u = t / 0.35
        sc = 0.55 + 0.6 * u if u < 0.75 else 1.15 - 0.15 * ((u - 0.75) / 0.25)
        al = min(1.0, u * 1.6)
    elif t > SUB_SECS - 0.35:
        u = (t - (SUB_SECS - 0.35)) / 0.35
        sc, al = 1.0 - 0.15 * u, 1.0 - u
    else:
        sc, al = 1.0, 1.0
    pressed = TAP_AT <= t < TAP_AT + 0.2
    done = t >= TAP_AT + 0.1
    if 0.4 <= t < TAP_AT and not done:
        sc *= 1 + 0.025 * math.sin((t - 0.4) * 5)       # gentle pulse while waiting
    if pressed:
        sc *= 0.93
    bw, bh = 250 * ss * sc, 76 * ss * sc
    cx, cy = 150 * ss, 90 * ss
    box = (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)
    d = ImageDraw.Draw(lay)
    sh = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((box[0] + 3 * ss, box[1] + 6 * ss, box[2] + 3 * ss, box[3] + 6 * ss), radius=int(14 * ss * sc), fill=(0, 0, 0, 120))
    lay = Image.alpha_composite(lay, sh.filter(ImageFilter.GaussianBlur(5 * ss)))
    d = ImageDraw.Draw(lay)
    color = (70, 70, 70, 255) if done else (230, 20, 30, 255)
    d.rounded_rectangle(box, radius=int(14 * ss * sc), fill=color)
    label = 'SUBSCRIBED' if done else 'SUBSCRIBE'
    fs = int((30 if not done else 26) * ss * sc)
    font = ImageFont.truetype(font_path, fs) if font_path else ImageFont.load_default()
    tw = d.textlength(label, font=font)
    tx = box[0] + (bw - tw) / 2 + (14 * ss * sc if done else 0)
    d.text((tx, cy - fs * 0.62), label, font=font, fill=(255, 255, 255, 255))
    if done:   # little bell
        bx, by, r = box[0] + 34 * ss * sc, cy, 11 * ss * sc
        d.ellipse((bx - r, by - r * 1.2, bx + r, by + r * 0.9), fill=(255, 255, 255, 255))
        d.rectangle((bx - r * 1.2, by + r * 0.4, bx + r * 1.2, by + r * 0.9), fill=(255, 255, 255, 255))
        d.ellipse((bx - r * 0.3, by + r * 0.95, bx + r * 0.3, by + r * 1.5), fill=(255, 255, 255, 255))
    # the finger/cursor comes in from the lower right and taps
    if TAP_AT - 0.8 <= t < TAP_AT + 0.9:
        if t < TAP_AT:
            u = (t - (TAP_AT - 0.8)) / 0.8; u = 1 - (1 - u) ** 2
            ax, ay = (cx + 190 * ss) + (cx + 45 * ss - (cx + 190 * ss)) * u, (cy + 130 * ss) + (cy + 10 * ss - (cy + 130 * ss)) * u
        else:
            ax, ay = cx + 45 * ss, cy + 10 * ss
        a = min(1.0, (TAP_AT + 0.9 - t) / 0.3) if t > TAP_AT + 0.6 else 1.0
        cur = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
        _arrow(ImageDraw.Draw(cur), ax, ay, 1.5 * ss)
        if a < 1.0:
            cur.putalpha(cur.getchannel('A').point(lambda v: int(v * a)))
        lay = Image.alpha_composite(lay, cur)
    if al < 1.0:
        lay.putalpha(lay.getchannel('A').point(lambda v: int(v * max(al, 0))))
    return lay.resize((SUB_W, SUB_H), Image.LANCZOS)


def make_subscribe_mov(path, font_path):
    """3-second Subscribe animation with a see-through background (mov, png frames)"""
    enc = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{SUB_W}x{SUB_H}', '-r', str(FPS),
                            '-i', '-', '-c:v', 'qtrle', path], stdin=subprocess.PIPE)
    for f in range(int(SUB_SECS * FPS)):
        enc.stdin.write(np.asarray(subscribe_frame(f / FPS, font_path)).tobytes())
    enc.stdin.close(); enc.wait()
    return path


def sub_times(dur):
    """when the button pops up: at every full minute (1:00, 2:00 ...) and once near the end"""
    ts = [60.0 * k for k in range(1, int(dur // 60) + 1) if 60.0 * k + SUB_SECS < dur - 1]
    end = dur - SUB_SECS - 1.2
    if end > 8 and all(end - t > 12 for t in ts):
        ts.append(end)
    return ts


def motion(move, age):
    """returns zoom, dx, dy for a beat `age` seconds after it started (code motion, silent man)"""
    if move == 'punch':      # quick punch-in that settles
        z = 1.0 + 0.16 * max(0.0, 1 - age / 0.35) ** 2 + 0.04
        return z, 0, 0
    if move == 'shake':      # head shake left-right, fades out
        a = max(0.0, 1 - age / 1.2)
        return 1.06, math.sin(age * 26) * 38 * a, 0
    if move == 'pulse':      # zoom pulse
        return 1.04 + 0.05 * abs(math.sin(age * 5)) * max(0.0, 1 - age / 1.6), 0, 0
    return 1.03 + 0.01 * math.sin(age * 2), 0, 0   # tiny idle drift so he never looks frozen


def main(plan_path, out_path):
    plan = json.load(open(plan_path))
    base = os.path.dirname(os.path.abspath(plan_path))
    P = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    movie = P(plan['movie'])
    dur, has_a = probe(movie)
    font = find_font(plan)
    faces = {k: Image.open(P(v)).convert('RGB') for k, v in plan['faces'].items()}
    default_face = 'neutral' if 'neutral' in faces else list(faces)[0]
    beats = sorted(plan.get('beats') or [{'t': 0, 'face': default_face, 'move': 'none'}], key=lambda b: b['t'])
    if beats[0]['t'] > 0:
        beats.insert(0, {'t': 0, 'face': default_face, 'move': 'none'})
    caps = sorted(plan.get('captions') or [{'t': 0, 'text': plan.get('hook', '')}], key=lambda c: c['t'])
    cap_layers = {}
    def cap_at(t):
        i = 0
        while i + 1 < len(caps) and caps[i + 1]['t'] <= t:
            i += 1
        if i not in cap_layers:
            cap_layers[i] = caption_layer(caps[i]['text'], font, W, TOP_H)
        return cap_layers[i]
    tag = movie_tag(plan.get('movie_title') or '', font)

    n = int(dur * FPS)
    tmp_top = out_path + '.top.mp4'
    enc = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{TOP_H}',
                            '-r', str(FPS), '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', tmp_top],
                           stdin=subprocess.PIPE)
    cache = {}
    bi = 0
    for f in range(n):
        t = f / FPS
        while bi + 1 < len(beats) and beats[bi + 1]['t'] <= t:
            bi += 1
        b = beats[bi]
        z, dx, dy = motion(b.get('move', 'none'), t - b['t'])
        im = cover(faces.get(b.get('face'), faces[default_face]), W, TOP_H, z, dx, dy + 40).convert('RGBA')   # +40: keep the head high so the caption sits below the chin
        # soft dark gradient under the caption is baked by the caption outline; keep it simple and sharp
        im.alpha_composite(cap_at(t))
        ImageDraw.Draw(im).rectangle((0, TOP_H - 8, W, TOP_H), fill=(255, 196, 0, 255))   # thin yellow line between the reaction man and the movie
        enc.stdin.write(np.asarray(im.convert('RGB')).tobytes())
    enc.stdin.close(); enc.wait()

    bar_png = out_path + '.tag.png'
    tag.save(bar_png)
    # clean-up for soft sources: sharp scaling (lanczos), light noise removal, gentle sharpen. Stronger when the source is small.
    sh = src_height(movie)
    clean = ',hqdn3d=1.6:1.6:6:6,unsharp=5:5:0.9:5:5:0.0' if sh < 540 else (',hqdn3d=1.0:1.0:4:4,unsharp=5:5:0.5:5:5:0.0' if sh < 720 else ',unsharp=5:5:0.35:5:5:0.0')
    print('movie source height', sh, '-> clean-up', clean)
    fc = (f'[1:v]split[m1][m2];[m1]scale=-2:{MID_H}:flags=lanczos,crop={W}:{MID_H}{clean},setsar=1[mc];' if plan.get('fill', 'crop') == 'crop'
          else f'[1:v]split[m1][m2];[m1]scale={W}:-2:flags=lanczos,pad={W}:{MID_H}:(ow-iw)/2:(oh-ih)/2:black{clean},setsar=1[mc];')
    # red film-title box on the movie, and a dark blurred band at the bottom (YouTube covers that part with its own text)
    fc += '[mc][2:v]overlay=0:0:shortest=1[mid0];'
    subs = sub_times(dur)
    sub_mov = out_path + '.sub.mov'
    sub_inputs, last = [], 'mid0'
    if subs:
        make_subscribe_mov(sub_mov, font)
        for k, ts in enumerate(subs):
            sub_inputs += ['-itsoffset', f'{ts:.2f}', '-i', sub_mov]
            nxt = f'mids{k}'
            fc += f'[{last}][{3 + k}:v]overlay=36:{MID_H - SUB_H - 10}:eof_action=pass[{nxt}];'
            last = nxt
        print('subscribe button at', [round(x, 1) for x in subs])
    fc += f'[{last}]null[mid];'
    fc += f'[m2]scale={W}:{BOT_H}:force_original_aspect_ratio=increase,crop={W}:{BOT_H},boxblur=28:3,eq=brightness=-0.22,drawbox=0:0:{W}:8:color=0xFFC400:t=fill,setsar=1[bot];'
    fc += '[0:v][mid]vstack=inputs=2[tm];[tm][bot]vstack=inputs=2[v]'
    inputs = ['-i', tmp_top, '-i', movie, '-loop', '1', '-framerate', str(FPS), '-t', f'{dur:.3f}', '-i', bar_png] + sub_inputs
    amap = ['-map', '1:a'] if has_a else []
    cmd = ['ffmpeg', '-y', '-loglevel', 'error'] + inputs + ['-filter_complex', fc, '-map', '[v]'] + amap + \
          ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
           '-t', f'{dur:.3f}', '-movflags', '+faststart', out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    for tmp in (tmp_top, bar_png, sub_mov):
        try: os.remove(tmp)
        except OSError: pass
    if r.returncode != 0:
        raise SystemExit('ffmpeg failed: ' + r.stderr[-1500:])
    print('made', out_path, f'{dur:.1f}s')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
