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
TOP_H, MID_H, BOT_H = 760, 900, 260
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


def caption_layer(text, font_path, w, h, size=64):
    """transparent layer with big white text, black outline, bottom of the top strip"""
    lay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
    lines = wrap_caption(d, text.upper(), font, w - 120)[:3]
    lh = size + 12
    y = h - 40 - lh * len(lines)
    for ln in lines:
        tw = d.textlength(ln, font=font)
        x = (w - tw) / 2
        d.text((x, y), ln, font=font, fill=(255, 255, 255, 255), stroke_width=7, stroke_fill=(0, 0, 0, 255))
        y += lh
    return lay


def bottom_fill():
    """not used any more: the bottom band is a blurred copy of the movie (made in ffmpeg)"""
    return None


def movie_tag(text, font_path):
    """film title: rounded pill, black-to-red fade, thin white outline, soft shadow. Top-right of the movie area, pulled in from the edge."""
    lay = Image.new('RGBA', (W, MID_H), (0, 0, 0, 0))
    text = (text or '').strip()
    if not text:
        return lay
    d = ImageDraw.Draw(lay)
    size, maxw, padx, pady = 40, 600, 28, 14
    def fit(sz):
        return ImageFont.truetype(font_path, sz) if font_path else ImageFont.load_default()
    font = fit(size)
    while d.textlength(text, font=font) > maxw and size > 28:
        size -= 2; font = fit(size)
    while d.textlength(text, font=font) > maxw and len(text) > 6:
        text = text[:-2].rstrip()
    tw = d.textlength(text, font=font)
    bw, bh = int(tw + padx * 2), int(size + pady * 2 + 6)
    x1, y0 = W - 130, 30                      # 130 px from the right edge (phones crop the sides), just under the yellow line
    x0, y1 = x1 - bw, y0 + bh
    shadow = Image.new('RGBA', (W, MID_H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x0 + 4, y0 + 8, x1 + 4, y1 + 8), radius=bh // 2, fill=(0, 0, 0, 150))
    lay = Image.alpha_composite(lay, shadow.filter(ImageFilter.GaussianBlur(7)))
    grad = Image.new('RGBA', (bw, bh))
    gp = grad.load()
    for xx in range(bw):
        t = xx / max(1, bw - 1)
        col = (int(20 + (214 - 20) * t), int(20 + (24 - 20) * t), int(22 + (24 - 22) * t), 255)
        for yy in range(bh):
            gp[xx, yy] = col
    mask = Image.new('L', (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), radius=bh // 2, fill=255)
    box = Image.new('RGBA', (bw, bh), (0, 0, 0, 0))
    box.paste(grad, (0, 0), mask)
    bd = ImageDraw.Draw(box)
    bd.rounded_rectangle((1, 1, bw - 2, bh - 2), radius=bh // 2, outline=(255, 255, 255, 235), width=3)
    bd.text((padx, pady - 2), text, font=font, fill=(255, 255, 255, 255))
    lay.alpha_composite(box, (x0, y0))
    return lay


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
        im = cover(faces.get(b.get('face'), faces[default_face]), W, TOP_H, z, dx, dy).convert('RGBA')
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
    fc += '[mc][2:v]overlay=0:0:shortest=1[mid];'
    fc += f'[m2]scale={W}:{BOT_H}:force_original_aspect_ratio=increase,crop={W}:{BOT_H},boxblur=28:3,eq=brightness=-0.22,drawbox=0:0:{W}:8:color=0xFFC400:t=fill,setsar=1[bot];'
    fc += '[0:v][mid]vstack=inputs=2[tm];[tm][bot]vstack=inputs=2[v]'
    inputs = ['-i', tmp_top, '-i', movie, '-loop', '1', '-framerate', str(FPS), '-t', f'{dur:.3f}', '-i', bar_png]
    amap = ['-map', '1:a'] if has_a else []
    cmd = ['ffmpeg', '-y', '-loglevel', 'error'] + inputs + ['-filter_complex', fc, '-map', '[v]'] + amap + \
          ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
           '-t', f'{dur:.3f}', '-movflags', '+faststart', out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    for tmp in (tmp_top, bar_png):
        try: os.remove(tmp)
        except OSError: pass
    if r.returncode != 0:
        raise SystemExit('ffmpeg failed: ' + r.stderr[-1500:])
    print('made', out_path, f'{dur:.1f}s')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
