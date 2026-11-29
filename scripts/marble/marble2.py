#!/usr/bin/env python3
"""
MARBLE MUSIC v2: a ball lands on pads / keys, every landing plays the next note of a song exactly on the beat.
All picture and sound is made by code. Every video can look different:

  layout   fall | snake | stairs | keys              (the way the ball travels)
  skin     neon | drum | glass | wood                (the pads; keys layout always uses piano keys)
  backdrop deep | space | sunset | ocean | city | paper
  ball     glass | gold | color

    python marble2.py song.json out.mp4 [--res 1.0] [--sheet sheet.jpg]

song.json = {"title", "bpm", "passes", "notes": [["C4", 1], ...], "hook", "hook2", "cta", "hue",
             "style": {"layout","skin","backdrop","ball"},
             "voice": {"intro": "intro.wav", "outro": "outro.wav"}}      # voice optional (44.1 kHz mono wav)
"""
import json, math, os, subprocess, sys, wave
import numpy as np
import cv2
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ad_render import get_font

FPS = 30
SR = 44100
NOTE_IDX = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}
LAYOUTS = ['fall', 'snake', 'stairs', 'keys']
SKINS = ['neon', 'drum', 'glass', 'wood']
BACKDROPS = ['deep', 'space', 'sunset', 'ocean', 'city', 'paper']
BALLS = ['glass', 'gold', 'color']


def midi(n):
    n = n.strip()
    if n.upper() == 'R': return None
    base = NOTE_IDX[n[0].upper()]; i = 1; acc = 0
    while i < len(n) and n[i] in '#b': acc += 1 if n[i] == '#' else -1; i += 1
    return 12 * (int(n[i:]) + 1) + base + acc


def hsv(h, s=0.75, v=1.0):
    c = cv2.cvtColor(np.uint8([[[int((h % 360) / 2), int(min(1, max(0, s)) * 255), int(min(1, max(0, v)) * 255)]]]), cv2.COLOR_HSV2BGR)[0, 0]
    return int(c[0]), int(c[1]), int(c[2])


def mixc(c, k): return tuple(int(min(255, max(0, v * k))) for v in c)
def lerpc(a, b, m): return tuple(int(a[i] * (1 - m) + b[i] * m) for i in range(3))
def smooth(x): x = min(1, max(0, x)); return x * x * (3 - 2 * x)


# ----------------------------------------------------------------------------- sound
def bell(freq, dur=2.2):
    t = np.arange(int(SR * dur)) / SR
    parts = [(1.0, 1.0, 1.15), (2.0, 0.42, 0.7), (3.0, 0.20, 0.45), (4.07, 0.10, 0.30), (5.43, 0.05, 0.2)]
    y = np.zeros_like(t)
    for r, a, tau in parts:
        if freq * r < 9000: y += a * np.sin(2 * np.pi * freq * r * t) * np.exp(-t / tau)
    return y * np.minimum(1, t / 0.003)


def tick(dur=0.06):
    n = int(SR * dur); x = np.diff(np.random.RandomState(3).randn(n), prepend=0)
    return x * np.exp(-np.arange(n) / (SR * 0.008)) * 0.05


def reverb(x, wet=0.28, rt=1.3):
    n = int(SR * rt); ir = np.random.RandomState(7).randn(n) * np.exp(-np.arange(n) / (SR * rt / 4.5)); ir[0] = 0
    N = 1 << (len(x) + n - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, N) * np.fft.rfft(ir, N), N)[:len(x)]
    y *= np.abs(x).max() / (np.abs(y).max() + 1e-9)
    return x * (1 - wet * 0.5) + y * wet


def read_wav(path):
    w = wave.open(path, 'rb'); n = w.getnframes(); ch = w.getnchannels(); raw = w.readframes(n); sr = w.getframerate(); w.close()
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    if ch > 1: x = x.reshape(-1, ch).mean(1)
    if sr != SR: x = np.interp(np.arange(int(len(x) * SR / sr)) / SR * sr, np.arange(len(x)), x)
    return x


def make_audio(hits, total, path, voices):
    n = int(SR * total); mix = np.zeros(n + SR * 3)
    for t, m, vel in hits:
        s = int(t * SR); f = 440 * 2 ** ((m - 69) / 12)
        b = bell(f) * vel; mix[s:s + len(b)] += b
        k = tick(); mix[s:s + len(k)] += k * vel
    mix = mix[:n]; mix = reverb(mix)
    duck = np.ones(n)
    for t, x in voices:                                           # the music steps back while the voice talks
        a = int(t * SR); b = min(n, a + len(x)); duck[a:b] = 0.42
    ker = np.ones(int(SR * 0.12)) / int(SR * 0.12); duck = np.convolve(duck, ker, 'same')
    mix *= duck
    mix *= 0.80 / (np.abs(mix).max() + 1e-9)
    for t, x in voices:
        a = int(t * SR); b = min(n, a + len(x)); x = x[:b - a]; mix[a:b] += x / (np.abs(x).max() + 1e-9) * 0.95
    fade = int(SR * 0.4); mix[-fade:] *= np.linspace(1, 0, fade)
    mix *= 0.95 / max(0.95, np.abs(mix).max())
    w = wave.open(path, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((np.clip(mix, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()


# ----------------------------------------------------------------------------- the song -> events (where and when the ball lands)
def tri(u): u = u % 2; return u if u <= 1 else 2 - u


def plan(song, W, H, layout, lead_in):
    spb = 60.0 / float(song.get('bpm', 90)); passes = int(song.get('passes', 1))
    seq = []
    for _ in range(passes): seq += song['notes']
    t = lead_in; events = []
    for name, beats in seq:
        m = midi(name); d = float(beats) * spb
        if m is not None: events.append({'t': t, 'm': m, 'dur': d})
        t += d
    n = len(events); lo = min(e['m'] for e in events); hi = max(e['m'] for e in events); span = max(1, hi - lo)
    hue0 = float(song.get('hue', 200)); D = 0.148 * H
    keys = None
    if layout == 'keys':
        uniq = sorted(set(e['m'] for e in events)); nk = len(uniq)
        kw = min(0.16 * W, 0.92 * W / nk); x0 = W / 2 - kw * nk / 2
        keys = {m: {'x': x0 + kw * (i + 0.5), 'm': m, 'hits': [], 'hue': (hue0 + (m % 12) * 22) % 360} for i, m in enumerate(uniq)}
        for i, e in enumerate(events):
            k = keys[e['m']]; e['x'] = k['x']; e['y'] = 0.60 * H; e['hue'] = k['hue']; e['tilt'] = 0.0; k['hits'].append(e['t'])
        return events, D, spb, keys, kw
    alt = 1
    for i, e in enumerate(events):
        if layout == 'fall':
            x = (0.5 + ((e['m'] - lo) / span - 0.5) * 0.52) * W
            if i and abs(x - events[i - 1]['x']) < 0.045 * W: alt = -alt; x += alt * 0.075 * W
        elif layout == 'snake':
            x = 0.5 * W + 0.30 * W * math.sin(2 * math.pi * i / 9.0)
        else:                                                      # stairs: left to right, then back
            x = (0.2 + 0.6 * tri(i / 6.0)) * W
        e['x'] = float(np.clip(x, 0.18 * W, 0.82 * W)); e['y'] = 0.34 * H + i * D
        e['hue'] = (hue0 + (e['m'] % 12) * 22 + (i // 12) * 6) % 360
    for i, e in enumerate(events):
        nx = events[i + 1] if i + 1 < n else None
        e['tilt'] = 0.0 if nx is None else float(np.clip((nx['x'] - e['x']) / (0.35 * W), -1, 1)) * 13.0
    return events, D, spb, None, 0


# ----------------------------------------------------------------------------- backdrops
def grad(W, H, top, bot):
    k = (np.arange(H, dtype=np.float32) / H)[:, None, None]
    return np.array(top, np.float32)[None, None, :] * (1 - k) + np.array(bot, np.float32)[None, None, :] * k + np.zeros((H, W, 3), np.float32)


def rgba_layer(W, TH): return np.zeros((TH, W, 4), np.uint8)


def over(frame, layer, add=False):
    a = layer[..., 3:4].astype(np.float32) / 255; rgb = layer[..., :3].astype(np.float32)
    if add: frame += rgb * a
    else: frame[:] = frame * (1 - a) + rgb * a


class Backdrop:
    def __init__(self, kind, W, H, hue, seed=1):
        self.kind, self.W, self.H, self.hue = kind, W, H, hue; self.TH = 2 * H; self.light = (kind == 'paper')
        rng = np.random.RandomState(seed); res = W / 720.0
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        self.vig = (1 - 0.5 * np.clip(np.sqrt(((xx - W / 2) / (W * 0.85)) ** 2 + ((yy - H / 2) / (H * 0.78)) ** 2), 0, 1.3) ** 2.2)[..., None]
        self.layers = []                                            # (RGBA tall layer, parallax, additive, drift per second)
        circ = lambda L, x, y, r, c, a=255, fill=-1, th=1: cv2.circle(L, (int(x), int(y)), int(max(1, r)), c + (a,), fill, cv2.LINE_AA)
        if kind == 'deep':
            self.base = grad(W, H, hsv(hue + 15, 0.55, 0.20), hsv(hue - 25, 0.60, 0.07))
            for par, cnt, rr in ((0.12, 26, (8, 24)), (0.32, 22, (3, 11))):
                L = rgba_layer(W, self.TH)
                for _ in range(cnt): circ(L, rng.rand() * W, rng.rand() * self.TH, rng.randint(*rr) * res, hsv(hue + rng.rand() * 90, 0.4, 0.6), 150)
                L = cv2.GaussianBlur(L, (0, 0), 2.4 * res); self.layers.append((L, par, True, 0))
        elif kind == 'space':
            self.base = grad(W, H, hsv(hue + 250, 0.60, 0.10), hsv(hue + 300, 0.55, 0.04))
            nb = np.zeros((H, W, 3), np.float32)
            for _ in range(5): cv2.circle(nb, (int(rng.rand() * W), int(rng.rand() * H)), int((0.18 + rng.rand() * 0.3) * W), hsv(hue + rng.rand() * 120, 0.7, 0.5), -1, cv2.LINE_AA)
            self.base += cv2.GaussianBlur(nb, (0, 0), 0.12 * W) * 0.55
            px, py, pr = int(0.76 * W), int(0.24 * H), int(0.20 * W)           # a planet with a ring
            yy2, xx2 = np.mgrid[0:H, 0:W].astype(np.float32); d = np.sqrt((xx2 - px) ** 2 + (yy2 - py) ** 2) / pr
            sh = np.clip(1 - d, 0, 1) ** 0.5 * np.clip(0.35 + 0.65 * ((xx2 - px) * -0.6 + (yy2 - py) * -0.5) / pr * 0.5 + 0.4, 0, 1.2)
            col = np.array(hsv(hue + 40, 0.5, 0.9), np.float32); m = (d < 1)[..., None]
            self.base = np.where(m, col[None, None, :] * sh[..., None] * 0.9, self.base)
            cv2.ellipse(self.base, (px, py), (int(pr * 1.65), int(pr * 0.42)), -18, 200, 340, hsv(hue + 40, 0.3, 0.9), max(1, int(3 * res)), cv2.LINE_AA)
            for par, cnt, mx in ((0.05, 90, 2), (0.16, 50, 3)):
                L = rgba_layer(W, self.TH)
                for _ in range(cnt): circ(L, rng.rand() * W, rng.rand() * self.TH, rng.uniform(0.7, mx) * res, (255, 245, 235), int(rng.uniform(120, 255)))
                self.layers.append((L, par, True, 0))
        elif kind == 'sunset':
            top, mid, bot = hsv(hue + 245, 0.65, 0.22), hsv(hue + 330, 0.65, 0.65), hsv(hue + 20, 0.75, 1.0)
            k = (np.arange(H, dtype=np.float32) / H)[:, None, None]
            self.base = np.where(k < 0.55, np.array(top, np.float32) * (1 - k / 0.55) + np.array(mid, np.float32) * (k / 0.55), np.array(mid, np.float32) * (1 - (k - 0.55) / 0.45) + np.array(bot, np.float32) * ((k - 0.55) / 0.45)) + np.zeros((H, W, 3), np.float32)
            sun = np.zeros((H, W, 3), np.float32); cv2.circle(sun, (W // 2, int(0.62 * H)), int(0.17 * W), (210, 240, 255), -1, cv2.LINE_AA)
            self.base += cv2.GaussianBlur(sun, (0, 0), 0.05 * W) * 0.55 + cv2.GaussianBlur(sun, (0, 0), 0.22 * W) * 0.16
            for par, cnt, a in ((0.10, 9, 90), (0.26, 7, 150)):
                L = rgba_layer(W, self.TH)
                for _ in range(cnt):
                    cv2.ellipse(L, (int(rng.rand() * W), int(rng.rand() * self.TH)), (int((0.2 + rng.rand() * 0.3) * W), int((0.02 + rng.rand() * 0.03) * H)), 0, 0, 360, hsv(hue + 300, 0.55, 0.45) + (a,), -1, cv2.LINE_AA)
                self.layers.append((cv2.GaussianBlur(L, (0, 0), 0.012 * W), par, False, 0))
        elif kind == 'ocean':
            self.base = grad(W, H, hsv(hue + 5, 0.55, 0.62), hsv(hue + 5, 0.75, 0.10))
            rays = np.zeros((H, W, 3), np.float32)
            for _ in range(6):
                x0 = rng.rand() * W * 1.2 - 0.1 * W; w0 = (0.03 + rng.rand() * 0.05) * W
                cv2.fillPoly(rays, [np.array([[x0, 0], [x0 + w0, 0], [x0 + w0 - 0.35 * W, H], [x0 - 0.35 * W, H]], np.int32)], hsv(hue + 20, 0.3, 0.9), cv2.LINE_AA)
            self.rays = cv2.GaussianBlur(rays, (0, 0), 0.02 * W) * 0.22
            for par, cnt, rr, up in ((0.14, 30, (3, 10), 40), (0.30, 22, (2, 7), 90)):
                L = rgba_layer(W, self.TH)
                for _ in range(cnt):
                    x, y, r_ = rng.rand() * W, rng.rand() * self.TH, rng.randint(*rr) * res
                    circ(L, x, y, r_, hsv(hue + 10, 0.2, 1.0), 140, 1); circ(L, x - r_ * 0.3, y - r_ * 0.3, r_ * 0.22, (255, 255, 255), 220)
                self.layers.append((L, par, True, up))
        elif kind == 'city':
            self.base = grad(W, H, hsv(hue + 230, 0.7, 0.14), hsv(hue + 310, 0.65, 0.45))
            sk = rgba_layer(W, H); x = 0
            while x < W:
                bw = int((0.06 + rng.rand() * 0.09) * W); bh = int((0.10 + rng.rand() * 0.34) * H)
                cv2.rectangle(sk, (x, H - bh), (x + bw, H), (10, 8, 12, 255), -1)
                for wy in range(H - bh + 14, H - 10, int(22 * res) or 8):
                    for wx in range(x + 8, x + bw - 8, int(18 * res) or 8):
                        if rng.rand() < 0.38: cv2.rectangle(sk, (wx, wy), (wx + int(7 * res), wy + int(10 * res)), hsv(rng.choice([45, 30, 190]), 0.5, 1.0) + (255,), -1)
                x += bw + int(rng.rand() * 0.012 * W)
            self.sky = sk
            L = rgba_layer(W, self.TH)
            for _ in range(70): circ(L, rng.rand() * W, rng.rand() * self.TH, rng.uniform(0.7, 2) * res, (255, 250, 240), int(rng.uniform(90, 230)))
            self.layers.append((L, 0.05, True, 0))
        else:                                                      # paper: a light, soft, colourful look
            self.base = grad(W, H, hsv(hue + 20, 0.10, 0.99), hsv(hue + 20, 0.22, 0.90))
            for par, cnt, rr, a in ((0.08, 10, (60, 150), 70), (0.22, 24, (6, 16), 200)):
                L = rgba_layer(W, self.TH)
                for _ in range(cnt):
                    c = hsv(hue + rng.rand() * 160, 0.35, 1.0)
                    if rr[0] > 30: circ(L, rng.rand() * W, rng.rand() * self.TH, rng.randint(*rr) * res, c, a)
                    else: cv2.rectangle(L, (int(rng.rand() * W), int(rng.rand() * self.TH)), (int(rng.rand() * W), int(rng.rand() * self.TH)), (0, 0, 0, 0), -1)
                self.layers.append((cv2.GaussianBlur(L, (0, 0), 4 * res) if rr[0] > 30 else L, par, False, 0))
        self.base = self.base * (self.vig if not self.light else (0.93 + 0.07 * self.vig))

    def frame(self, cam, t):
        H, W = self.H, self.W; f = self.base.copy()
        if self.kind == 'ocean':
            f += self.rays * (0.75 + 0.25 * math.sin(t * 0.9))
        for L, par, add, up in self.layers:
            off = int(cam * par - t * up) % self.TH
            idx = (np.arange(H) + off) % self.TH
            over(f, L[idx], add)
        if self.kind == 'city':
            over(f, self.sky, False)
        return f


# ----------------------------------------------------------------------------- pads (skins)
def capsule(img, c1, c2, r, col, lt=cv2.LINE_AA):
    cv2.line(img, c1, c2, col, int(2 * r), lt); cv2.circle(img, c1, int(r), col, -1, lt); cv2.circle(img, c2, int(r), col, -1, lt)


def rot(pts, ang, c):
    a = math.radians(ang); ca, sa = math.cos(a), math.sin(a)
    return np.array([[c[0] + (x - c[0]) * ca - (y - c[1]) * sa, c[1] + (x - c[0]) * sa + (y - c[1]) * ca] for x, y in pts], np.float32)


def pad_poly(cx, cy, L, th, ang):
    return rot([(cx - L / 2, cy - th / 2), (cx + L / 2, cy - th / 2), (cx + L / 2, cy + th / 2), (cx - L / 2, cy + th / 2)], ang, (cx, cy))


def draw_pad(base, glow, e, sy, age, W, H, th, L, res, skin, light, gscale):
    col = hsv(e['hue'], 0.80 if not light else 0.70, 1.0 if not light else 0.92)
    lit = 0.10 if age < 0 else 0.40 + 0.60 * math.exp(-age / 0.55)
    if light: lit = 0.55 if age < 0 else 0.75 + 0.25 * math.exp(-age / 0.55)
    sink = th * 0.45 * math.sin(math.pi * age / 0.14) if 0 <= age < 0.14 else 0.0
    cx, cy, ang = e['x'], sy + sink, e['tilt']
    if light:                                                       # a soft drop shadow so pads sit on the paper
        sh = pad_poly(cx + 6 * res, cy + th * 1.4, L, th * 0.9, ang)
        ov = base.copy(); cv2.fillPoly(ov, [sh.astype(np.int32)], (170, 160, 165), cv2.LINE_AA); cv2.addWeighted(ov, 0.35, base, 0.65, 0, base)
    if skin == 'neon':
        side = pad_poly(cx, cy + th * 0.55, L, th * 0.9, ang); top = pad_poly(cx, cy, L, th, ang)
        cv2.fillPoly(base, [side.astype(np.int32)], mixc(col, 0.16 + 0.22 * lit), cv2.LINE_AA)
        cv2.fillPoly(base, [top.astype(np.int32)], mixc(col, 0.30 + 0.75 * lit), cv2.LINE_AA)
        hl = pad_poly(cx, cy - th * 0.30, L * 0.94, th * 0.22, ang)
        cv2.fillPoly(base, [hl.astype(np.int32)], mixc((255, 255, 255), 0.25 + 0.65 * lit), cv2.LINE_AA)
        gp = top
    elif skin == 'drum':
        rx, ry = int(L * 0.40), int(th * 1.25); h = int(th * 1.7)
        body = mixc(col, 0.20 + 0.30 * lit)
        cv2.rectangle(base, (int(cx - rx), int(cy)), (int(cx + rx), int(cy + h)), body, -1, cv2.LINE_AA)
        cv2.ellipse(base, (int(cx), int(cy + h)), (rx, ry), 0, 0, 180, body, -1, cv2.LINE_AA)
        cv2.ellipse(base, (int(cx), int(cy)), (rx, ry), 0, 0, 360, mixc(col, 0.35 + 0.8 * lit), -1, cv2.LINE_AA)
        cv2.ellipse(base, (int(cx), int(cy)), (int(rx * 0.82), int(ry * 0.78)), 0, 0, 360, mixc(col, 0.55 + 0.7 * lit), -1, cv2.LINE_AA)
        cv2.ellipse(base, (int(cx), int(cy)), (rx, ry), 0, 0, 360, mixc((255, 255, 255), 0.45 + 0.5 * lit), max(1, int(2 * res)), cv2.LINE_AA)
        gp = pad_poly(cx, cy, L * 0.8, th * 1.4, 0)
    elif skin == 'glass':
        r = th * 0.95; a1 = (int(cx - L * 0.34), int(cy)); a2 = (int(cx + L * 0.34), int(cy))
        a1, a2 = [tuple(int(v) for v in p) for p in rot([a1, a2], ang, (cx, cy))]
        capsule(base, (a1[0], a1[1] + int(th * 0.35)), (a2[0], a2[1] + int(th * 0.35)), r, mixc(col, 0.14 + 0.2 * lit))
        capsule(base, a1, a2, r, mixc(col, 0.28 + 0.8 * lit))
        capsule(base, (a1[0], a1[1] - int(r * 0.30)), (a2[0], a2[1] - int(r * 0.30)), r * 0.45, mixc((255, 255, 255), 0.18 + 0.55 * lit))
        gp = pad_poly(cx, cy, L * 0.85, th * 1.5, ang)
    else:                                                           # wood: a xylophone bar, brown, with a coloured cap that lights up when hit
        woodc = (52, 96, 158); hitm = max(0.0, (lit - 0.4) / 0.6)
        side = pad_poly(cx, cy + th * 0.6, L, th * 1.0, ang); top = pad_poly(cx, cy, L, th * 1.15, ang)
        cv2.fillPoly(base, [side.astype(np.int32)], mixc(woodc, 0.42), cv2.LINE_AA)
        cv2.fillPoly(base, [top.astype(np.int32)], lerpc(woodc, col, 0.10 + 0.55 * hitm), cv2.LINE_AA)
        cap = pad_poly(cx, cy - th * 0.36, L * 0.92, th * 0.30, ang); cv2.fillPoly(base, [cap.astype(np.int32)], mixc(col, 0.45 + 0.55 * lit), cv2.LINE_AA)
        hl = pad_poly(cx, cy - th * 0.42, L * 0.88, th * 0.10, ang); cv2.fillPoly(base, [hl.astype(np.int32)], mixc((220, 235, 250), 0.35 + 0.5 * hitm), cv2.LINE_AA)
        for sx in (-0.38, 0.38):
            p = rot([(cx + sx * L, cy + th * 0.1)], ang, (cx, cy))[0]; cv2.circle(base, (int(p[0]), int(p[1])), max(2, int(th * 0.22)), (28, 38, 52), -1, cv2.LINE_AA)
        gp = top; gscale = gscale * 0.45
    if not light: cv2.fillPoly(glow, [(gp / 4).astype(np.int32)], mixc(col, (0.28 + 1.5 * lit) * gscale), cv2.LINE_AA)
    return col


def draw_key(base, glow, key, age, kw, KH, top_y, W, H, res, light):
    col = hsv(key['hue'], 0.8, 1.0)
    m = 0.0 if age < 0 else 0.15 + 0.85 * math.exp(-age / 0.5)
    press = 5 * res * math.sin(math.pi * age / 0.14) if 0 <= age < 0.14 else 0
    x0, x1 = int(key['x'] - kw / 2 + 2), int(key['x'] + kw / 2 - 2); y0 = int(top_y + press)
    white = (236, 236, 240) if not light else (250, 250, 252)
    cv2.rectangle(base, (x0, y0), (x1, int(top_y + KH)), lerpc(white, col, min(1, m * 0.9)), -1, cv2.LINE_AA)
    cv2.rectangle(base, (x0, y0), (x1, y0 + int(7 * res)), lerpc((255, 255, 255), col, m * 0.5), -1, cv2.LINE_AA)
    cv2.rectangle(base, (x0, int(top_y + KH - 12 * res)), (x1, int(top_y + KH)), mixc(lerpc(white, col, m), 0.7), -1, cv2.LINE_AA)
    cv2.rectangle(base, (x0, y0), (x1, int(top_y + KH)), (40, 36, 40), max(1, int(2 * res)), cv2.LINE_AA)
    if not light and m > 0: cv2.rectangle(glow, (x0 // 4, y0 // 4), (x1 // 4, (y0 + int(40 * res)) // 4), mixc(col, 1.4 * m), -1, cv2.LINE_AA)


# ----------------------------------------------------------------------------- ball
_BC = {}


def ball_sprite(r, hue, kind):
    key = (r, int(hue // 10), kind)
    if key in _BC: return _BC[key]
    s = 2 * r + 4; yy, xx = np.mgrid[0:s, 0:s].astype(np.float32); cx = cy = s / 2
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r; a = np.clip((1.0 - d) * r * 0.9, 0, 1)
    nz = np.sqrt(np.clip(1 - d ** 2, 0, 1))
    hl = np.exp(-(((xx - (cx - 0.38 * r)) / (0.28 * r)) ** 2 + ((yy - (cy - 0.42 * r)) / (0.20 * r)) ** 2))
    rim = np.clip(d, 0, 1) ** 4; tint = np.array(hsv(hue, 0.55, 1.0), np.float32)
    bounce = np.exp(-(((xx - (cx + 0.3 * r)) / (0.5 * r)) ** 2 + ((yy - (cy + 0.55 * r)) / (0.18 * r)) ** 2))[..., None]
    if kind == 'gold':
        base = np.array([50, 160, 225], np.float32); dark = np.array([15, 60, 110], np.float32)
        col = dark[None, None, :] * (1 - nz[..., None]) + base[None, None, :] * (0.55 + 0.6 * nz[..., None]) + hl[..., None] * 230 + bounce * np.array([80, 140, 200], np.float32)
    elif kind == 'color':
        base = np.array(hsv(hue, 0.85, 0.95), np.float32)
        col = base[None, None, :] * (0.45 + 0.65 * nz[..., None]) * (1 - rim[..., None] * 0.35) + hl[..., None] * 220 + bounce * 40
    else:
        core = np.array([235, 235, 240], np.float32); diff = np.clip(nz * 0.55, 0, 1)
        col = core[None, None, :] * (0.55 + 0.45 * diff[..., None]) * (1 - rim[..., None] * 0.55) + tint[None, None, :] * rim[..., None] * 0.9 + hl[..., None] * 200 + bounce * tint[None, None, :] * 0.6
    spr = np.dstack([np.clip(col, 0, 255), a * 255]).astype(np.uint8); _BC[key] = spr; return spr


def blit(dst, spr, cx, cy, sx=1.0, sy=1.0):
    h, w = spr.shape[:2]; nw, nh = max(2, int(w * sx)), max(2, int(h * sy))
    s = cv2.resize(spr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    x0, y0 = int(cx - nw / 2), int(cy - nh / 2); H, W = dst.shape[:2]
    xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + nw), min(H, y0 + nh)
    if xa >= xb or ya >= yb: return
    sub = s[ya - y0:yb - y0, xa - x0:xb - x0]; al = sub[..., 3:4].astype(np.float32) / 255
    roi = dst[ya:yb, xa:xb].astype(np.float32); dst[ya:yb, xa:xb] = (roi * (1 - al) + sub[..., :3] * al).astype(np.uint8)


def text_layer(W, H, lines, y_center, color=(255, 255, 255), shadow=(0, 0, 0, 120)):
    im = Image.new('RGBA', (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    fs = [get_font('bold' if w == 'b' else 'semibold', sz) for _, sz, w in lines]
    hs = [int(f.size * 1.18) for f in fs]; y = y_center - sum(hs) / 2
    for (t, sz, w), f, h in zip(lines, fs, hs):
        # shrink a line that is too wide
        tw = sum(d.textlength(ch, font=f) for ch in t) + (len(t) - 1) * 0.06 * f.size
        if tw > 0.92 * W: f = get_font('bold' if w == 'b' else 'semibold', int(f.size * 0.92 * W / tw)); tw = sum(d.textlength(ch, font=f) for ch in t) + (len(t) - 1) * 0.06 * f.size
        x = (W - tw) / 2
        for ch in t:
            d.text((x + 2, y + 3), ch, font=f, fill=shadow); d.text((x, y), ch, font=f, fill=color + (255,)); x += d.textlength(ch, font=f) + 0.06 * f.size
        y += h
    return np.array(im)


def put_layer(dst, layer, alpha):
    if alpha <= 0.003: return
    al = layer[..., 3:4].astype(np.float32) / 255 * alpha
    dst[:] = (dst.astype(np.float32) * (1 - al) + layer[..., :3][..., ::-1].astype(np.float32) * al).astype(np.uint8)


# ----------------------------------------------------------------------------- render
def render(song, out, res=1.0, sheet=None):
    st = dict(layout='fall', skin='neon', backdrop='deep', ball='glass'); st.update(song.get('style') or {})
    layout, skin, bd_kind, ball_kind = st['layout'], st['skin'], st['backdrop'], st['ball']
    W, H = int(720 * res) // 2 * 2, int(1280 * res) // 2 * 2
    voice = song.get('voice') or {}
    v_in = read_wav(voice['intro']) if voice.get('intro') else None
    v_out = read_wav(voice['outro']) if voice.get('outro') else None
    lead_in = max(float(song.get('lead_in', 1.3)), (len(v_in) / SR + 0.55) if v_in is not None else 0)
    events, D, spb, keys, kw = plan(song, W, H, layout, lead_in); n = len(events)
    t_last = events[-1]['t']
    if v_out is not None:
        t_out = t_last + 0.75; total = t_out + len(v_out) / SR + 1.1
    else:
        t_out = t_last + 0.5; total = t_last + float(song.get('outro', 3.6))
    frames = int(total * FPS)
    r = int(0.052 * W); th = 0.021 * H; L = 0.26 * W; KH = 0.30 * H; top_key = 0.60 * H
    first = events[0]; fall_t = first['t']
    if layout == 'keys':
        for i, e in enumerate(events):
            e['cy'] = top_key - r
        for i, e in enumerate(events[:-1]):
            nx = events[i + 1]; T = nx['t'] - e['t']; dx = abs(nx['x'] - e['x'])
            e['T'] = T; e['h'] = float(np.clip(0.06 * H + 0.28 * H * dx / W, 0.06 * H, 0.30 * H))
    else:
        for e in events: e['cy'] = e['y'] - th / 2 - r
        for i, e in enumerate(events[:-1]):
            T = events[i + 1]['t'] - e['t']; dy = events[i + 1]['cy'] - e['cy']; a = 3.0 * dy / T
            e['T'], e['a'], e['g'] = T, a, 2.0 * (dy + a * T) / (T * T)
    times = np.array([e['t'] for e in events])

    def ball_at(t):
        if t < first['t']:
            u = t / fall_t; return first['x'], (first['cy'] - 0.55 * H) + (0.55 * H) * (u * u), None
        i = int(max(0, np.searchsorted(times, t, side='right') - 1)); e = events[i]; s = t - e['t']
        if i + 1 < n:
            x = e['x'] + (events[i + 1]['x'] - e['x']) * (s / e['T'])
            if layout == 'keys': u = s / e['T']; y = e['cy'] - 4 * e['h'] * u * (1 - u)
            else: y = e['cy'] - e['a'] * s + 0.5 * e['g'] * s * s
            return x, y, i
        h0 = 0.45 * D if layout != 'keys' else 0.10 * H; k = int(s / 0.5); ph = (s - 0.5 * k) / 0.5
        return e['x'], (e['cy'] - h0 * (0.45 ** k) * 4 * ph * (1 - ph) if s < 2.5 else e['cy']), i

    voices = []
    if v_in is not None: voices.append((0.20, v_in))
    if v_out is not None: voices.append((t_out, v_out))
    wav = os.path.splitext(out)[0] + '.wav'; make_audio([(e['t'], e['m'], 0.9) for e in events], total, wav, voices)
    hue0 = float(song.get('hue', 200)); bd = Backdrop(bd_kind, W, H, hue0, seed=int(song.get('seed', 5)))
    light = bd.light; ink = (30, 26, 34) if light else (255, 255, 255); shadow = (255, 255, 255, 140) if light else (0, 0, 0, 120)
    hook_l = text_layer(W, H, [(song.get('hook', 'GUESS THE SONG'), int(0.082 * W), 'b'), (song.get('hook2', ''), int(0.040 * W), 's')], int(0.115 * H), ink, shadow)
    end_l = text_layer(W, H, [(song['title'].upper(), int(0.062 * W), 'b'), (song.get('cta', ''), int(0.038 * W), 's')], int(0.12 * H), ink, shadow)
    gscale = 0.0 if light else 1.0
    ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-', '-i', wav,
                           '-c:v', 'libx264', '-crf', '18', '-preset', 'medium', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-shortest', '-movflags', '+faststart', out], stdin=subprocess.PIPE)
    trail = []; cam_y = None; shots = {}; sheet_t = [0.5, 2.5, 6.0, 10.0, 14.0, 18.0, 22.0, total - 1.2]
    gw, gh = W // 4, H // 4
    for fi in range(frames):
        t = fi / FPS; bx, by, bi = ball_at(t)
        if layout == 'keys': cam = 0.0
        else:
            target = by - 0.30 * H; cam_y = target if cam_y is None else cam_y + (target - cam_y) * 0.14; cam = cam_y
        base = np.clip(bd.frame(cam if layout != 'keys' else t * 60, t), 0, 255).astype(np.uint8)
        glow = np.zeros((gh, gw, 3), np.uint8)
        if layout == 'keys':
            for k in keys.values():
                prev = [h for h in k['hits'] if h <= t]; age = (t - prev[-1]) if prev else -1
                draw_key(base, glow, k, age, kw, KH, top_key, W, H, res, light)
        else:
            for i, e in enumerate(events):
                sy = e['y'] - cam
                if sy < -80 or sy > H + 80: continue
                draw_pad(base, glow, e, sy, t - e['t'], W, H, th, L, res, skin, light, gscale)
        # landing ripples + sparks
        for i in range(max(0, (bi or 0) - 2), min(n, (bi or 0) + 3)):
            e = events[i]; age = t - e['t']
            if 0 <= age < 0.9:
                u = age / 0.9; col = hsv(e['hue'], 0.8, 1.0); cx = int(e['x']); cy = int((e['y'] - cam) if layout != 'keys' else top_key)
                ring = hsv(e['hue'], 0.8, 0.55) if light else mixc(col, 0.9 * (1 - u))
                cv2.ellipse(base, (cx, cy), (int(L * (0.28 + 0.62 * u)), int(L * (0.07 + 0.16 * u))), 0, 0, 360, ring, max(1, int(3 * res)), cv2.LINE_AA)
                rs = np.random.RandomState(i)
                for _ in range(9):
                    an = rs.rand() * math.pi * 2; sp = (0.10 + rs.rand() * 0.20) * W; rr_ = sp * (1 - math.exp(-age * 4)) / 4
                    px = cx + math.cos(an) * rr_ * 1.4; py = cy - abs(math.sin(an)) * rr_ * 1.6 + 0.4 * W * age * age * 0.5
                    cv2.circle(base, (int(px), int(py)), max(1, int(3 * res)), (hsv(e['hue'], 0.8, 0.7) if light else mixc(col, 1.0 * (1 - u))), -1, cv2.LINE_AA)
        # ball + trail
        sball = by - cam; hue_b = events[bi]['hue'] if bi is not None else events[0]['hue']
        trail.append((bx, by, hue_b)); trail = trail[-14:]
        if not light:
            for j, (tx, ty, th_) in enumerate(trail[:-1]):
                u = (j + 1) / len(trail)
                cv2.circle(glow, (int(tx / 4), int((ty - cam) / 4)), max(1, int(r * 0.9 * u / 4)), mixc(hsv(th_, 0.8, 1.0), 0.9 * u), -1, cv2.LINE_AA)
            cv2.circle(glow, (int(bx / 4), int(sball / 4)), int(r * 1.35 / 4), mixc(hsv(hue_b, 0.7, 1.0), 0.5), -1, cv2.LINE_AA)
        else:
            for j, (tx, ty, th_) in enumerate(trail[:-1]):
                u = (j + 1) / len(trail); cv2.circle(base, (int(tx), int(ty - cam)), max(1, int(r * 0.5 * u)), hsv(th_, 0.5, 0.95), -1, cv2.LINE_AA)
            sh_ = base.copy(); cv2.ellipse(sh_, (int(bx + 8 * res), int(sball + r * 1.1)), (int(r * 0.9), int(r * 0.28)), 0, 0, 360, (140, 130, 140), -1, cv2.LINE_AA); cv2.addWeighted(sh_, 0.3, base, 0.7, 0, base)
        if not light:
            g = cv2.resize(cv2.GaussianBlur(glow, (0, 0), 3.2 * res), (W, H), interpolation=cv2.INTER_LINEAR)
            g2 = cv2.resize(cv2.GaussianBlur(glow, (0, 0), 9 * res), (W, H), interpolation=cv2.INTER_LINEAR)
            base = cv2.add(base, cv2.add(g, (g2 * 0.9).astype(np.uint8)))
            base = cv2.add(base, cv2.GaussianBlur(cv2.subtract(base, 215), (0, 0), 6 * res))
        sq = 1.0
        if bi is not None and 0 <= t - events[bi]['t'] < 0.10: sq = 1 + 0.22 * math.sin(math.pi * (t - events[bi]['t']) / 0.10)
        blit(base, ball_sprite(r, hue_b, ball_kind), bx, sball, sq, 1.0 / sq)
        put_layer(base, hook_l, smooth((t - 0.15) / 0.5) * (1 - smooth((t - (lead_in + 1.2)) / 0.6)))
        put_layer(base, end_l, smooth((t - (t_out - 0.2)) / 0.7))
        ff.stdin.write(base.tobytes())
        for s_ in sheet_t:
            if abs(t - s_) < 0.5 / FPS: shots[s_] = cv2.resize(base, (W // 3, H // 3))
    ff.stdin.close(); ff.wait(); os.remove(wav)
    if sheet and shots:
        ims = [shots[k] for k in sorted(shots)][:8]
        while len(ims) < 8: ims.append(np.zeros_like(ims[0]))
        cv2.imwrite(sheet, np.vstack([np.hstack(ims[:4]), np.hstack(ims[4:])]))
    return {'seconds': round(total, 1), 'pads': n, 'size': (W, H), 'style': st}


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) < 2: sys.exit(__doc__)
    res = float(a[a.index('--res') + 1]) if '--res' in a else 1.0
    sheet = a[a.index('--sheet') + 1] if '--sheet' in a else None
    print(render(json.load(open(a[0])), a[1], res, sheet))
