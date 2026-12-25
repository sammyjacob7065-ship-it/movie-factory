#!/usr/bin/env python3
"""Lyric video maker for story songs.
  - flatten_lines(job)      -> list of lyric lines with their section
  - align_lines(lines, heard, duration) -> start/end time for every line (Whisper words matched to the KNOWN lyrics)
  - render_video(...)       -> vertical 1080x1920 video: full-screen lyrics with a yellow highlight, or pictures + captions
No song name, no story: everything comes from the job json, so a new song every day works the same way."""
import difflib, glob, math, os, re, subprocess, sys, urllib.parse

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
try:
    import cv2
except Exception:                                   # without OpenCV the pictures use the plain slow push-in
    cv2 = None

W, H, FPS = 1080, 1920, 30
YELLOW = (255, 210, 31)
WHITE = (255, 255, 255)
HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- lyrics -> lines
def norm_word(w):
    return re.sub(r"[^a-z0-9']", "", str(w).lower()).strip("'")


def skel(w):
    """a word's rough sound: first letter + its consonants (night/nite, wetin/wetn). Short words stay as they are."""
    w = re.sub(r"[^a-z]", "", str(w).lower())
    if len(w) <= 3:
        return w
    return re.sub(r"(.)\1+", r"\1", w[0] + re.sub(r"[aeiouyh]", "", w[1:]))


def flatten_lines(job):
    """[{i, text, words, sec, sec_name}] in singing order. Empty lines are dropped."""
    out = []
    for si, sec in enumerate(job.get('sections') or []):
        for t in sec.get('lines') or []:
            t = re.sub(r'\s+', ' ', str(t)).strip()
            if not t or re.fullmatch(r'\[.*\]', t):
                continue
            words = [norm_word(x) for x in t.split()]
            words = [x for x in words if x]
            if not words:
                continue
            out.append({'i': len(out), 'text': t, 'words': words, 'sec': si, 'sec_name': str(sec.get('name') or '')})
    return out


# ---------------------------------------------------------------- timing
def align_lines(lines, heard, duration):
    """Match the words Whisper heard (list of (word, start, end)) to the known lyric words, in order.
    Returns (times, ratio): times[i] = {'start','end'} and ratio = share of lyric words that were found.
    If Whisper heard almost nothing, the lines are spread over the singing time by their length."""
    duration = float(duration)
    lw = []                                   # (line index, word)
    for ln in lines:
        for w in ln['words']:
            lw.append((ln['i'], w))
    n = len(lw)
    if n == 0:
        return [], 0.0
    hw = [norm_word(h[0]) for h in heard]
    keep = [k for k, w in enumerate(hw) if w]
    hw = [hw[k] for k in keep]
    heard = [heard[k] for k in keep]
    anchors = {}                              # lyric word index -> time
    aend = {}                                 # lyric word index -> time the word ended
    if hw:
        sm = difflib.SequenceMatcher(None, [skel(x[1]) for x in lw], [skel(h) for h in hw], autojunk=False)
        for a, b, size in sm.get_matching_blocks():
            if size >= 2 or (size == 1 and len(lw[a][1]) >= 4):
                for k in range(size):
                    anchors[a + k] = float(heard[b + k][1])
                    aend[a + k] = float(heard[b + k][2])
    ratio = len(anchors) / float(n)
    align_lines.cov = None                    # per line: share of its words that were really sung (None = could not tell)
    if ratio < 0.2:
        return _spread(lines, lw, heard, duration), ratio
    # time for every lyric word: straight lines between anchors, an average word length outside them
    idx = sorted(anchors)
    gaps = [(anchors[idx[k + 1]] - anchors[idx[k]]) / max(1, idx[k + 1] - idx[k]) for k in range(len(idx) - 1)]
    avg = float(np.median(gaps)) if gaps else 0.4
    avg = min(0.9, max(0.18, avg))
    tw = [0.0] * n
    for k in range(n):
        if k in anchors:
            tw[k] = anchors[k]
            continue
        left = max([a for a in idx if a < k], default=None)
        right = min([a for a in idx if a > k], default=None)
        if left is not None and right is not None:
            tw[k] = anchors[left] + (anchors[right] - anchors[left]) * (k - left) / float(right - left)
        elif left is not None:
            tw[k] = anchors[left] + avg * (k - left)
        else:
            tw[k] = anchors[right] - avg * (right - k)
    # monotonic
    for k in range(1, n):
        if tw[k] < tw[k - 1]:
            tw[k] = tw[k - 1]
    first = {}
    last = {}
    for k, (li, _) in enumerate(lw):
        first.setdefault(li, k)
        last[li] = k
    times = []; cov = []
    for ln in lines:
        f0, l0 = first[ln['i']], last[ln['i']]
        ids = [k for k in range(f0, l0 + 1) if k in anchors]
        cov.append(len(ids) / float(l0 - f0 + 1))
        if ids:      # timed by the words that were really heard: first heard word in, last heard word out
            lead = min(2, ids[0] - f0); tail = min(2, l0 - ids[-1])
            s = max(0.0, anchors[ids[0]] - avg * lead - 0.08)
            e = aend.get(ids[-1], anchors[ids[-1]] + avg) + avg * tail + 0.2
        else:
            s = max(0.0, tw[f0]); e = tw[l0] + min(0.9, avg + 0.25)
        times.append({'start': s, 'end': min(duration, max(e, s + 0.8))})
    align_lines.cov = cov
    return _tidy(times, duration), ratio


def _spread(lines, lw, heard, duration):
    if heard:
        v0 = max(0.0, float(heard[0][1]) - 0.3)
        v1 = min(duration, float(heard[-1][2]) + 0.5)
    else:
        v0, v1 = duration * 0.06, duration * 0.96
    if v1 - v0 < duration * 0.4:
        v0, v1 = duration * 0.06, duration * 0.96
    weights = []
    for ln in lines:
        w = sum(max(2, len(x)) for x in ln['words'])
        if ln['i'] > 0 and ln['sec'] != lines[ln['i'] - 1]['sec']:
            w += 12                           # small breathing room between sections
        weights.append(w)
    tot = float(sum(weights))
    t = v0
    times = []
    for ln, w in zip(lines, weights):
        d = (v1 - v0) * w / tot
        times.append({'start': t, 'end': t + d * 0.92})
        t += d
    return _tidy(times, duration)


def _tidy(times, duration):
    """starts only go forward, a line lasts at least 0.8 s, nothing past the end of the song"""
    prev = 0.0
    for t in times:
        t['start'] = min(max(t['start'], prev), max(0.0, duration - 0.8))
        prev = t['start']
    for k, t in enumerate(times):
        nxt = times[k + 1]['start'] if k + 1 < len(times) else duration
        t['end'] = max(t['start'] + 0.8, min(t['end'], nxt if nxt > t['start'] + 0.8 else t['start'] + 0.8))
        t['end'] = min(t['end'], duration)
    return times


# ---------------------------------------------------------------- fonts / drawing helpers
def _find(paths):
    for p in paths:
        for q in glob.glob(p):
            if os.path.isfile(q) and os.path.getsize(q) > 1000:
                return q
    return None


def load_font(kind, size):
    """kind: 'bold' (lyrics), 'title' (italic serif)"""
    fdir = os.path.join(HERE, 'fonts')
    if kind == 'title':
        p = _find([fdir + '/Lora-Italic*.ttf', '/usr/share/fonts/truetype/google-fonts/Lora-Italic*.ttf', fdir + '/Poppins-BoldItalic.ttf',
                   '/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf'])
        var = b'Bold Italic'
    else:
        p = _find([fdir + '/Lora[[]wght[]].ttf', fdir + '/Lora-[Vv]ariable.ttf', '/usr/share/fonts/truetype/google-fonts/Lora-Variable.ttf',
                   fdir + '/Poppins-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'])
        var = b'Bold'
    if not p:
        return ImageFont.load_default()
    f = ImageFont.truetype(p, size)
    try:
        names = f.get_variation_names()
        if var in names:
            f.set_variation_by_name(var)
        elif names:
            f.set_variation_by_name(names[-1])
    except Exception:
        pass
    return f


def hex_rgb(h, default):
    try:
        h = str(h).lstrip('#')
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


STYLE_COLORS = [
    (r'gospel|worship|praise|hymn|church|choir', ((255, 196, 87), (18, 48, 102))),
    (r'hip.?hop|rap|trap|drill', ((126, 34, 206), (20, 12, 46))),
    (r'afro|highlife|amapiano|naija|juju|fuji', ((255, 120, 40), (8, 70, 52))),
    (r'r&b|rnb|soul|love|romantic|ballad', ((214, 79, 116), (36, 18, 64))),
    (r'country|folk|acoustic', ((200, 150, 90), (36, 46, 40))),
]


def palette_for(job):
    pal = job.get('palette') or []
    if len(pal) >= 2:
        a, b = hex_rgb(pal[0], None), hex_rgb(pal[1], None)
        if a and b:
            return a, b
    s = str(job.get('style_tags') or '') + ' ' + str(job.get('genre') or '')
    for pat, cols in STYLE_COLORS:
        if re.search(pat, s, re.I):
            return cols
    return ((96, 132, 190), (14, 36, 82))


def make_background(top, bottom, seed=7):
    """tall canvas (a little wider and taller than the screen) so the camera can drift slowly over it"""
    cw, ch = W + 240, H + 700
    y = np.linspace(0, 1, ch, dtype=np.float32)[:, None, None]
    top = np.array(top, np.float32)[None, None, :]
    bot = np.array(bottom, np.float32)[None, None, :]
    img = top * (1 - y) * 0.55 + bot * (0.45 + 0.55 * y)
    img = np.broadcast_to(img, (ch, cw, 3)).copy()
    rng = np.random.RandomState(seed)
    glow = Image.new('RGB', (cw, ch), (0, 0, 0))
    d = ImageDraw.Draw(glow)
    for _ in range(5):
        cx, cy, r = rng.randint(0, cw), rng.randint(0, ch), rng.randint(260, 520)
        c = tuple(int(min(255, v * 0.55)) for v in (top[0, 0] if rng.rand() < 0.5 else bot[0, 0]))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    glow = glow.filter(ImageFilter.GaussianBlur(170))
    img = np.clip(img + np.asarray(glow, np.float32) * 0.45, 0, 255)
    # darker towards the edges so white text always reads well
    yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
    v = 1.0 - 0.28 * (((xx - cw / 2) / (cw / 2)) ** 2 + ((yy - ch / 2) / (ch / 2)) ** 2) / 2.0
    return np.clip(img * v[:, :, None], 0, 255).astype(np.uint8)


def wrap_text(draw, text, font, maxw):
    words, rows, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if draw.textlength(t, font=font) <= maxw or not cur:
            cur = t
        else:
            rows.append(cur)
            cur = w
    if cur:
        rows.append(cur)
    return rows


def text_with_shadow(img_rgba, xy, text, font, fill, anchor='ma', shadow=4):
    d = ImageDraw.Draw(img_rgba)
    x, y = xy
    for dx, dy in ((shadow, shadow), (shadow // 2, shadow + 1)):
        d.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0, 150), anchor=anchor)
    d.text((x, y), text, font=font, fill=fill + (255,), anchor=anchor)


# ---------------------------------------------------------------- pages (what is on screen together)
def make_pages(lines, max_lines=10):
    """Group lines into pages. A page never mixes a half section: short sections are packed together,
    long sections are cut into even parts."""
    secs = []
    for ln in lines:
        if secs and secs[-1][0] == ln['sec']:
            secs[-1][1].append(ln['i'])
        else:
            secs.append((ln['sec'], [ln['i']]))
    chunks = []
    for _, ids in secs:
        if len(ids) > max_lines:
            parts = math.ceil(len(ids) / float(max_lines))
            per = math.ceil(len(ids) / float(parts))
            chunks += [ids[k:k + per] for k in range(0, len(ids), per)]
        else:
            chunks.append(ids)
    pages, cur = [], []
    for c in chunks:
        if cur and len(cur) + len(c) > max_lines:
            pages.append(cur)
            cur = []
        cur = cur + c
    if cur:
        pages.append(cur)
    return pages


class Layers:
    """draws the text layer for a page / active line, remembers the last few"""

    def __init__(self, job, lines, pages, mode):
        self.job, self.lines, self.pages, self.mode = job, lines, pages, mode
        self.cache = {}
        self.title = str(job.get('title') or 'Song')
        self.byline = str(job.get('byline') or 'Original song')
        self.f_title = load_font('title', 84)
        self.f_by = load_font('title', 38)

    def _font_for_page(self, ids, maxw, top, bottom):
        probe = ImageDraw.Draw(Image.new('RGBA', (10, 10)))
        for size in (68, 62, 56, 52, 48, 44, 40, 36):
            f = load_font('bold', size)
            gap = int(size * 0.42)
            rows = {i: wrap_text(probe, self.lines[i]['text'], f, maxw) for i in ids}
            hgt = sum(len(r) * int(size * 1.12) + gap for r in rows.values())
            if hgt <= bottom - top:
                return f, size, rows, gap
        f = load_font('bold', 34)
        return f, 34, {i: wrap_text(probe, self.lines[i]['text'], f, maxw) for i in ids}, 14

    def layer(self, page_idx, active):
        key = (page_idx, active)
        if key in self.cache:
            return self.cache[key]
        if len(self.cache) > 8:
            self.cache.pop(next(iter(self.cache)))
        img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        if self.mode == 'lyrics':
            self._draw_title(img)
            ids = self.pages[page_idx]
            top, bottom, maxw = 400, 1760, 940
            f, size, rows, gap = self._font_for_page(ids, maxw, top, bottom)
            total = sum(len(rows[i]) * int(size * 1.12) + gap for i in ids) - gap
            y = top + max(0, (bottom - top - total) // 2)
            for i in ids:
                col = YELLOW if i == active else WHITE
                for r in rows[i]:
                    text_with_shadow(img, (W // 2, y), r, f, col, 'ma', 3)
                    y += int(size * 1.12)
                y += gap
        else:
            ids = self.pages[page_idx]
            probe = ImageDraw.Draw(Image.new('RGBA', (10, 10)))
            # a dark band at the bottom for the captions
            band = Image.new('RGBA', (W, 900), (0, 0, 0, 0))
            bd = ImageDraw.Draw(band)
            for k in range(900):
                bd.line([(0, k), (W, k)], fill=(0, 0, 0, int(190 * (k / 900.0) ** 1.4)))
            img.alpha_composite(band, (0, H - 900))
            cur = active if active is not None else (ids[0] if ids else 0)
            neigh = [x for x in (cur - 1, cur, cur + 1) if 0 <= x < len(self.lines)]
            y = 1360
            for i in neigh:
                big = (i == cur)
                f = load_font('bold', 70 if big else 46)
                col = YELLOW if (big and active is not None) else (WHITE if big else (235, 235, 235))
                for r in wrap_text(probe, self.lines[i]['text'], f, 920):
                    text_with_shadow(img, (W // 2, y), r, f, col, 'ma', 4)
                    y += int((70 if big else 46) * 1.18)
                y += 26
            self._draw_title(img, small=True)
        arr = np.asarray(img, np.uint8)
        a = arr[:, :, 3:4].astype(np.uint16)
        prem = (arr[:, :, :3].astype(np.uint16) * a // 255).astype(np.uint8)
        inv = (255 - a).astype(np.uint8)
        self.cache[key] = (prem, inv)
        return self.cache[key]

    def _draw_title(self, img, small=False):
        if small:
            f = load_font('title', 56)
            text_with_shadow(img, (W // 2, 120), self.title, f, WHITE, 'ma', 3)
            return
        f = self.f_title
        rows = wrap_text(ImageDraw.Draw(img), self.title, f, 900)[:2]
        y = 110
        for r in rows:
            text_with_shadow(img, (W // 2, y), r, f, WHITE, 'ma', 3)
            y += 98
        text_with_shadow(img, (W // 2 + 250, y + 4), self.byline, self.f_by, (235, 235, 235), 'ma', 2)


# ---------------------------------------------------------------- pictures (picture mode)
def fit_picture(path):
    im = Image.open(path).convert('RGB')
    sc = max((W + 160) / im.width, (H + 280) / im.height)
    im = im.resize((int(im.width * sc), int(im.height * sc)), Image.LANCZOS)
    return np.asarray(im, np.uint8)


def kenburns(big, p, flip):
    """p goes 0..1 over the time the picture is on screen"""
    h, w = big.shape[:2]
    z = 1.0 + 0.10 * p
    cw = min(w, int((W + 160) / z))
    ch = min(h, int((H + 280) / z))
    x0 = int(((w - cw) * (0.15 + 0.7 * (1 - p if flip else p))))
    y0 = int((h - ch) * 0.5)
    crop = big[y0:y0 + ch, x0:x0 + cw]
    return np.asarray(Image.fromarray(crop).resize((W, H), Image.BILINEAR), np.uint8)


# ---------------------------------------------------------------- 2D parallax pictures, a new picture about every 5 seconds
SLOT_SECONDS = 5.0
CAMERAS = ['push', 'truck_r', 'pull', 'truck_l', 'push_rise', 'truck_r_pull']
DEPTH_URLS = ['https://github.com/isl-org/MiDaS/releases/download/v2_1/model-small.onnx']
_DEPTH = {'tried': False, 'sess': None}


def plan_slots(job, lines, times, dur, every=SLOT_SECONDS):
    """Cut the song into slots of about `every` seconds. Each slot knows which section is being sung and how far into it we are."""
    n = max(1, int(round(float(dur) / every)))
    L = float(dur) / n
    rng = {}
    for ln in lines:
        a, b = times[ln['i']]['start'], times[ln['i']]['end']
        r = rng.setdefault(ln['sec'], [a, b])
        r[0], r[1] = min(r[0], a), max(r[1], b)
    slots = []
    for k in range(n):
        t0, t1 = k * L, (k + 1) * L
        tm = (t0 + t1) / 2.0
        best, bd = None, 1e9
        for si, (a, b) in rng.items():
            d = 0.0 if a <= tm <= b else min(abs(tm - a), abs(tm - b))
            if d < bd:
                best, bd = si, d
        a, b = rng[best]
        slots.append({'k': k, 't0': t0, 't1': t1, 'sec': best, 'pos': min(1.0, max(0.0, (tm - a) / max(1.0, b - a)))})
    return slots


def _depth_session():
    if _DEPTH['tried']:
        return _DEPTH['sess']
    _DEPTH['tried'] = True
    try:
        import onnxruntime as ort
        import requests
        path = os.path.join(os.environ.get('RUNNER_TEMP') or '/tmp', 'depth_midas_small.onnx')
        if not (os.path.exists(path) and os.path.getsize(path) > 10_000_000):
            for u in DEPTH_URLS:
                r = requests.get(u, timeout=(20, 300), allow_redirects=True)
                if r.status_code == 200 and len(r.content) > 10_000_000:
                    open(path, 'wb').write(r.content)
                    break
        if os.path.exists(path) and os.path.getsize(path) > 10_000_000:
            _DEPTH['sess'] = ort.InferenceSession(path, providers=['CPUExecutionProvider'])
            print('depth model loaded')
    except Exception as e:
        print('depth model not used:', str(e)[:100])
    return _DEPTH['sess']


def estimate_depth(rgb):
    """0 = far ... 1 = near. A real depth model when it can be loaded, else a guess: lower and central parts are nearer."""
    h, w = rgb.shape[:2]
    d = None
    sess = _depth_session()
    if sess is not None:
        try:
            x = cv2.resize(rgb.astype(np.float32) / 255.0, (256, 256), interpolation=cv2.INTER_AREA)
            x = (x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
            x = np.ascontiguousarray(x.transpose(2, 0, 1)[None].astype(np.float32))
            out = sess.run(None, {sess.get_inputs()[0].name: x})[0]
            d = cv2.resize(np.squeeze(out).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
        except Exception as e:
            print('depth estimate failed:', str(e)[:100])
            d = None
    if d is None:
        yy = np.linspace(0, 1, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)
        xx = np.linspace(-1, 1, w, dtype=np.float32)[None, :] * np.ones((h, 1), np.float32)
        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
        detail = cv2.GaussianBlur(np.abs(g - cv2.GaussianBlur(g, (0, 0), 6)), (0, 0), max(h, w) / 25.0)
        detail = detail / (detail.max() + 1e-6)
        d = 0.35 * yy + 0.35 * detail + 0.30 * np.exp(-(xx ** 2) / 0.35 - ((yy - 0.55) ** 2) / 0.25)
    lo, hi = np.percentile(d, [2, 98])
    d = np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1).astype(np.float32)
    d = cv2.GaussianBlur(d, (0, 0), max(h, w) / 160.0)
    return np.clip(d, 0, 1).astype(np.float32)


class Parallax:
    """One picture + its depth. frame(p, kind): the camera moves while near parts move more than far parts, so the picture feels 3D."""
    AMP = 46.0

    def __init__(self, big):
        self.big = np.ascontiguousarray(big)
        bh, bw = big.shape[:2]
        self.bh, self.bw = bh, bw
        self.D = cv2.resize(estimate_depth(big), (bw, bh)) if cv2 is not None else None
        self.ox, self.oy = (bw - W) // 2, (bh - H) // 2
        gx, gy = np.meshgrid(np.arange(W, dtype=np.float32) + self.ox, np.arange(H, dtype=np.float32) + self.oy)
        self.gx, self.gy = gx, gy
        self.Dw = self.D[self.oy:self.oy + H, self.ox:self.ox + W].astype(np.float32)

    def frame(self, p, kind='push'):
        p = min(1.0, max(0.0, p))
        e = p * p * (3 - 2 * p)
        zoom, tx, ty = 0.0, 0.0, 0.0
        if kind == 'push':
            zoom = 0.16 * e
        elif kind == 'pull':
            zoom = 0.16 * (1 - e)
        elif kind == 'truck_r':
            zoom, tx = 0.05 + 0.04 * e, (e - 0.5) * 2
        elif kind == 'truck_l':
            zoom, tx = 0.05 + 0.04 * e, -(e - 0.5) * 2
        elif kind == 'push_rise':
            zoom, ty = 0.12 * e, (e - 0.5) * 1.2
        else:                                   # truck_r_pull
            zoom, tx = 0.14 * (1 - e), (e - 0.5) * 1.6
        k = 0.30 + 1.4 * self.Dw
        sc = 1.0 / (1.0 + zoom * k)
        cx, cy = self.bw / 2.0, self.bh / 2.0
        mx = cx + (self.gx - cx) * sc + tx * (self.Dw - 0.35) * self.AMP
        my = cy + (self.gy - cy) * sc + ty * (self.Dw - 0.35) * self.AMP
        return cv2.remap(self.big, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)



def section_gradient(k, top, bottom):
    shift = ((k * 37) % 90) - 45
    t2 = tuple(int(min(255, max(0, v + shift))) for v in top)
    b2 = tuple(int(min(255, max(0, v - shift // 2))) for v in bottom)
    return make_background(t2, b2, seed=11 + k)[350:350 + H, 120:120 + W].copy()


# ---------------------------------------------------------------- the video
def render_video(job, lines, times, audio_path, out_path, mode='lyrics', pictures=None, log=print, slots=None):
    """mode 'lyrics': full-screen lyrics on a moving colour background, the sung line is yellow.
    mode 'pictures': one picture per section (Ken Burns) and 3 caption lines at the bottom, the sung line is yellow.
    pictures: {section index: image path or None}"""
    dur = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', audio_path]).decode().strip())
    nframes = int(dur * FPS) + 1
    pages = make_pages(lines, 10 if mode == 'lyrics' else 1)
    if mode == 'pictures':
        pages = [[ln['i']] for ln in lines]      # captions follow line by line
    page_of = {}
    for pi, ids in enumerate(pages):
        for i in ids:
            page_of[i] = pi
    # when each page is on screen: from the end of the page before until the start of the next page
    pstart, pend = [], []
    for pi, ids in enumerate(pages):
        s = 0.0 if pi == 0 else times[pages[pi - 1][-1]]['end']
        s = min(s, times[ids[0]]['start'])
        pstart.append(s)
    for pi in range(len(pages)):
        pend.append(pstart[pi + 1] if pi + 1 < len(pages) else dur + 1)
    top, bottom = palette_for(job)
    layers = Layers(job, lines, pages, mode)
    bg = make_background(top, bottom) if mode == 'lyrics' else None
    # section picture timing
    sec_ids = sorted({ln['sec'] for ln in lines})
    sec_time = {}
    for s in sec_ids:
        mem = [ln['i'] for ln in lines if ln['sec'] == s]
        sec_time[s] = (times[mem[0]]['start'], times[mem[-1]]['end'])
    pic_arr = {}
    if mode == 'pictures' and slots and cv2 is None:           # no OpenCV: one picture per section, as before
        pm = {}
        for sl in slots:
            pm.setdefault(sl['sec'], (pictures or {}).get(sl['k']))
        pictures = pm
    slot_info = bool(mode == 'pictures' and slots and cv2 is not None)
    if mode == 'pictures' and not slot_info:
        for s in sec_ids:
            pth = (pictures or {}).get(s)
            try:
                pic_arr[s] = fit_picture(pth) if pth else None
            except Exception:
                pic_arr[s] = None
        grads = {s: section_gradient(s, top, bottom) for s in sec_ids if pic_arr.get(s) is None}
        big_grads = {s: np.pad(g, ((140, 140), (80, 80), (0, 0)), mode='edge') for s, g in grads.items()}
        for s, g in big_grads.items():
            pic_arr[s] = g
    par_cache = {}

    def par_for(k):
        if k not in par_cache:
            pth = (pictures or {}).get(k)
            big = None
            if pth:
                try:
                    big = fit_picture(pth)
                except Exception:
                    big = None
            if big is None:                                   # no picture for this slot: use the nearest earlier one, else a colour wash
                for kk in range(k - 1, -1, -1):
                    if kk in par_cache and par_cache[kk] is not None:
                        par_cache[k] = par_cache[kk]
                        return par_cache[k]
                g = section_gradient(slots[k]['sec'], top, bottom)
                big = np.pad(g, ((140, 140), (80, 80), (0, 0)), mode='edge')
            par_cache[k] = Parallax(big)
            for old_k in [x for x in par_cache if x < k - 2]:
                par_cache.pop(old_k, None)
        return par_cache[k]

    def slot_frame(t):
        n = len(slots)
        k = n - 1
        for j, sl in enumerate(slots):
            if t < sl['t1']:
                k = j
                break
        sl = slots[k]
        p = (t - sl['t0']) / max(0.1, sl['t1'] - sl['t0'])
        fr = par_for(k).frame(p, CAMERAS[k % len(CAMERAS)])
        if k + 1 < n and sl['t1'] - t < 0.6:                  # soft dissolve into the next picture
            q = 1.0 - (sl['t1'] - t) / 0.6
            nx = par_for(k + 1).frame(0.0, CAMERAS[(k + 1) % len(CAMERAS)])
            fr = (fr.astype(np.uint16) * int((1 - q) * 256) + nx.astype(np.uint16) * int(q * 256) >> 8).astype(np.uint8)
        return fr

    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
           '-i', audio_path, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
           '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    bar = np.array((255, 70, 110), np.uint8)
    cw, chh = (bg.shape[1] - W, bg.shape[0] - H) if bg is not None else (0, 0)
    starts = [t['start'] for t in times]
    try:
        for f in range(nframes):
            t = f / float(FPS)
            # which line is being sung?
            active = None
            for i in range(len(lines) - 1, -1, -1):
                if starts[i] <= t:
                    gap = (starts[i + 1] - times[i]['end']) if i + 1 < len(lines) else 99
                    active = None if t > times[i]['end'] + (0.9 if gap > 4 else 99) else i
                    break
            pi = 0
            for k in range(len(pages)):
                if pstart[k] <= t < pend[k]:
                    pi = k
                    break
            else:
                pi = len(pages) - 1
            if active is not None and page_of[active] > pi:
                pi = page_of[active]
            if mode == 'lyrics':
                ox = int((math.sin(t * 0.11) + 1) / 2 * cw)
                oy = int((math.sin(t * 0.07 + 1.3) + 1) / 2 * chh)
                frame = bg[oy:oy + H, ox:ox + W].copy()
                page_active = active if (active is not None and active in pages[pi]) else None
                prem, inv = layers.layer(pi, page_active)
            else:
                if slot_info:
                    frame = slot_frame(t)
                    prem, inv = layers.layer(pi, active)
                else:
                    sec = lines[active]['sec'] if active is not None else lines[pages[pi][0]]['sec']
                    s0, s1 = sec_time[sec]
                    p = min(1.0, max(0.0, (t - s0) / max(1.0, s1 - s0)))
                    frame = kenburns(pic_arr[sec], p, sec % 2 == 1)
                    # cross-fade to the next section's picture near its start
                    nxt = sec + 1
                    if nxt in sec_time and sec_time[nxt][0] - t < 0.7 and sec_time[nxt][0] - t > -0.0 and pic_arr.get(nxt) is not None:
                        q = 1.0 - (sec_time[nxt][0] - t) / 0.7
                        other = kenburns(pic_arr[nxt], 0.0, nxt % 2 == 1)
                        frame = (frame.astype(np.uint16) * int((1 - q) * 256) + other.astype(np.uint16) * int(q * 256) >> 8).astype(np.uint8)
                    prem, inv = layers.layer(pi, active)
            # text layer on top
            fade = min(1.0, max(0.0, (t - pstart[pi]) / 0.30)) if pi > 0 and mode == 'lyrics' else 1.0
            if fade >= 0.999:
                frame = ((frame.astype(np.uint16) * inv >> 8) + prem).clip(0, 255).astype(np.uint8)
            else:
                faded_prem = (prem.astype(np.float32) * fade).astype(np.uint8)
                faded_inv = (255 - ((255 - inv.astype(np.float32)) * fade)).astype(np.uint8)
                frame = ((frame.astype(np.uint16) * faded_inv >> 8) + faded_prem).clip(0, 255).astype(np.uint8)
            # thin progress line along the bottom
            bw = int(W * t / max(0.1, dur))
            frame[H - 10:H, :bw] = bar
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        proc.wait()
    except BrokenPipeError:
        proc.wait()
    if proc.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) < 20000:
        raise RuntimeError('ffmpeg could not make the video (exit %s)' % proc.returncode)
    return {'seconds': round(dur, 1), 'frames': nframes, 'pages': len(pages)}
