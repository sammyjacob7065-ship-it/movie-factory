#!/usr/bin/env python3
"""
SONG LIBRARY for the marble-music channel. Only songs that are free to use (old folk songs, carols, classical themes).
Each song is written as bars: "C4:1 D4:.5 ..." (note name : beats, r = rest), bars split with "|". Beat = one quarter note.
A bar that does not add up to the meter is reported by check(). The first bar may be a short pick-up bar.

    python songs.py check            # validates every song (bar lengths, range, length in seconds)
    python songs.py list
    python songs.py make <id> out.json [seed]     # a ready song.json for marble.py (random look, speed, hook)
"""
import json, random, sys

LIB = {
 'twinkle': dict(title='Twinkle Twinkle Little Star', meter=4, bpm=96, notes="""
   C4:1 C4:1 G4:1 G4:1 | A4:1 A4:1 G4:2 | F4:1 F4:1 E4:1 E4:1 | D4:1 D4:1 C4:2 |
   G4:1 G4:1 F4:1 F4:1 | E4:1 E4:1 D4:2 | G4:1 G4:1 F4:1 F4:1 | E4:1 E4:1 D4:2 |
   C4:1 C4:1 G4:1 G4:1 | A4:1 A4:1 G4:2 | F4:1 F4:1 E4:1 E4:1 | D4:1 D4:1 C4:2"""),
 'mary': dict(title='Mary Had a Little Lamb', meter=4, bpm=104, notes="""
   E4:1 D4:1 C4:1 D4:1 | E4:1 E4:1 E4:2 | D4:1 D4:1 D4:2 | E4:1 G4:1 G4:2 |
   E4:1 D4:1 C4:1 D4:1 | E4:1 E4:1 E4:1 E4:1 | D4:1 D4:1 E4:1 D4:1 | C4:4"""),
 'ode': dict(title='Ode to Joy', meter=4, bpm=100, notes="""
   E4:1 E4:1 F4:1 G4:1 | G4:1 F4:1 E4:1 D4:1 | C4:1 C4:1 D4:1 E4:1 | E4:1.5 D4:.5 D4:2 |
   E4:1 E4:1 F4:1 G4:1 | G4:1 F4:1 E4:1 D4:1 | C4:1 C4:1 D4:1 E4:1 | D4:1.5 C4:.5 C4:2 |
   D4:1 D4:1 E4:1 C4:1 | D4:1 E4:.5 F4:.5 E4:1 C4:1 | D4:1 E4:.5 F4:.5 E4:1 D4:1 | C4:1 D4:1 G3:2 |
   E4:1 E4:1 F4:1 G4:1 | G4:1 F4:1 E4:1 D4:1 | C4:1 C4:1 D4:1 E4:1 | D4:1.5 C4:.5 C4:2"""),
 'jingle': dict(title='Jingle Bells', meter=4, bpm=112, notes="""
   E4:1 E4:1 E4:2 | E4:1 E4:1 E4:2 | E4:1 G4:1 C4:1.5 D4:.5 | E4:4 |
   F4:1 F4:1 F4:1.5 F4:.5 | F4:1 E4:1 E4:1 E4:.5 E4:.5 | E4:1 D4:1 D4:1 E4:1 | D4:2 G4:2 |
   E4:1 E4:1 E4:2 | E4:1 E4:1 E4:2 | E4:1 G4:1 C4:1.5 D4:.5 | E4:4 |
   F4:1 F4:1 F4:1.5 F4:.5 | F4:1 E4:1 E4:1 E4:.5 E4:.5 | G4:1 G4:1 F4:1 D4:1 | C4:4"""),
 'birthday': dict(title='Happy Birthday', meter=3, bpm=108, pickup=1, notes="""
   G4:.75 G4:.25 | A4:1 G4:1 C5:1 | B4:2 G4:.75 G4:.25 | A4:1 G4:1 D5:1 | C5:2 G4:.75 G4:.25 |
   G5:1 E5:1 C5:1 | B4:1 A4:1 F5:.75 F5:.25 | E5:1 C5:1 D5:1 | C5:3"""),
 'frere': dict(title='Frere Jacques', meter=4, bpm=110, notes="""
   C4:1 D4:1 E4:1 C4:1 | C4:1 D4:1 E4:1 C4:1 | E4:1 F4:1 G4:2 | E4:1 F4:1 G4:2 |
   G4:.5 A4:.5 G4:.5 F4:.5 E4:1 C4:1 | G4:.5 A4:.5 G4:.5 F4:.5 E4:1 C4:1 | C4:1 G3:1 C4:2 | C4:1 G3:1 C4:2"""),
 'london': dict(title='London Bridge Is Falling Down', meter=4, bpm=108, notes="""
   G4:1.5 A4:.5 G4:1 F4:1 | E4:1 F4:1 G4:2 | D4:1 E4:1 F4:2 | E4:1 F4:1 G4:2 |
   G4:1.5 A4:.5 G4:1 F4:1 | E4:1 F4:1 G4:2 | D4:2 G4:2 | E4:2 C4:2"""),
 'macdonald': dict(title='Old MacDonald Had a Farm', meter=4, bpm=108, notes="""
   C4:1 C4:1 C4:1 G3:1 | A3:1 A3:1 G3:2 | E4:1 E4:1 D4:1 D4:1 | C4:4"""),
 'hotcross': dict(title='Hot Cross Buns', meter=4, bpm=112, notes="""
   E4:1 D4:1 C4:2 | E4:1 D4:1 C4:2 | C4:.5 C4:.5 C4:.5 C4:.5 D4:.5 D4:.5 D4:.5 D4:.5 | E4:1 D4:1 C4:2"""),
 'yankee': dict(title='Yankee Doodle', meter=4, bpm=116, notes="""
   C4:1 C4:1 D4:1 E4:1 | C4:1 E4:1 D4:1 G3:1 | C4:1 C4:1 D4:1 E4:1 | C4:2 B3:2 |
   C4:1 C4:1 D4:1 E4:1 | F4:1 E4:1 D4:1 C4:1 | B3:1 G3:1 A3:1 B3:1 | C4:2 C4:2"""),
 'auclair': dict(title='Au Clair de la Lune', meter=4, bpm=104, notes="""
   C4:1 C4:1 C4:1 D4:1 | E4:2 D4:2 | C4:1 E4:1 D4:1 D4:1 | C4:4"""),
 'silent': dict(title='Silent Night', meter=3, bpm=84, notes="""
   G4:1.5 A4:.5 G4:1 | E4:3 | G4:1.5 A4:.5 G4:1 | E4:3 | D5:2 D5:1 | B4:3 | C5:2 C5:1 | G4:3 |
   A4:2 A4:1 | C5:1.5 B4:.5 A4:1 | G4:1.5 A4:.5 G4:1 | E4:3 | A4:2 A4:1 | C5:1.5 B4:.5 A4:1 | G4:1.5 A4:.5 G4:1 | E4:3 |
   D5:2 D5:1 | F5:1.5 D5:.5 B4:1 | C5:3 | E5:3 | C5:1 G4:1 E4:1 | G4:1.5 F4:.5 D4:1 | C4:3"""),
 'grace': dict(title='Amazing Grace', meter=3, bpm=88, pickup=1, notes="""
   D4:1 | G4:2 B4:.5 G4:.5 | B4:2 A4:1 | G4:2 E4:1 | D4:2 D4:1 | G4:2 B4:.5 G4:.5 | B4:2 A4:1 | D5:3 |
   D5:2 B4:1 | D5:2 B4:.5 G4:.5 | B4:2 A4:1 | G4:2 E4:1 | D4:2 D4:1 | G4:2 B4:.5 G4:.5 | B4:2 A4:1 | G4:3"""),
 'greensleeves': dict(title='Greensleeves', meter=3, bpm=92, pickup=1, notes="""
   E4:1 | G4:2 A4:1 | B4:1.5 C5:.5 B4:1 | A4:2 F#4:1 | D4:1.5 E4:.5 F#4:1 | G4:2 E4:1 | E4:1.5 D#4:.5 E4:1 | F#4:2 D#4:1 | B3:3"""),
 'furelise': dict(title='Fur Elise', meter=3, bpm=124, pickup=1, notes="""
   E5:.5 D#5:.5 | E5:.5 D#5:.5 E5:.5 B4:.5 D5:.5 C5:.5 | A4:1 r:.5 C4:.5 E4:.5 A4:.5 | B4:1 r:.5 E4:.5 G#4:.5 B4:.5 | C5:1 r:.5 E4:.5 E5:.5 D#5:.5 |
   E5:.5 D#5:.5 E5:.5 B4:.5 D5:.5 C5:.5 | A4:1 r:.5 C4:.5 E4:.5 A4:.5 | B4:1 r:.5 E4:.5 C5:.5 B4:.5 | A4:3"""),
 'canon': dict(title='Canon in D', meter=4, bpm=76, notes="""
   F#5:2 E5:2 | D5:2 C#5:2 | B4:2 A4:2 | B4:2 C#5:2 | D5:2 C#5:2 | B4:2 A4:2 | G4:2 F#4:2 | G4:2 E4:2"""),
 'wewish': dict(title='We Wish You a Merry Christmas', meter=3, bpm=112, pickup=1, notes="""
   G3:1 | C4:1 C4:.5 D4:.5 C4:.5 B3:.5 | A3:1 A3:1 A3:1 | D4:1 D4:.5 E4:.5 D4:.5 C4:.5 | B3:1 G3:1 G3:1 |
   E4:1 E4:.5 F4:.5 E4:.5 D4:.5 | C4:1 A3:1 G3:.5 G3:.5 | A3:1 D4:1 B3:1 | C4:3"""),
 'deckhalls': dict(title='Deck the Halls', meter=4, bpm=112, notes="""
   G4:1.5 F4:.5 E4:1 D4:1 | C4:1 D4:1 E4:1 C4:1 | D4:.5 E4:.5 F4:.5 D4:.5 E4:1.5 D4:.5 | C4:1 B3:1 C4:2"""),
 'turkish': dict(title='Turkish March', meter=2, bpm=150, notes="""
   B4:.5 A4:.5 G#4:.5 A4:.5 | C5:2 | D5:.5 C5:.5 B4:.5 C5:.5 | E5:2 | F5:.5 E5:.5 D#5:.5 E5:.5 | B5:.5 A5:.5 G#5:.5 A5:.5 | B5:.5 A5:.5 G#5:.5 A5:.5 | C6:2"""),
 'tetris': dict(title='Tetris Theme (Korobeiniki)', meter=4, bpm=150, notes="""
   E5:1 B4:.5 C5:.5 D5:1 C5:.5 B4:.5 | A4:1 A4:.5 C5:.5 E5:1 D5:.5 C5:.5 | B4:1.5 C5:.5 D5:1 E5:1 | C5:1 A4:1 A4:2 |
   D5:1.5 F5:.5 A5:1 G5:.5 F5:.5 | E5:1.5 C5:.5 E5:1 D5:.5 C5:.5 | B4:1 B4:.5 C5:.5 D5:1 E5:1 | C5:1 A4:1 A4:2"""),
 'nokia': dict(title='The Old Phone Ringtone (Gran Vals)', meter=3, bpm=132, notes="""
   E5:.5 D5:.5 F#4:1 G#4:1 | C#5:.5 B4:.5 D4:1 E4:1 | B4:.5 A4:.5 C#4:1 E4:1 | A4:3"""),
 'beethoven5': dict(title='Beethovens 5th Symphony', meter=4, bpm=112, notes="""
   r:.5 G4:.5 G4:.5 G4:.5 Eb4:2 | r:.5 F4:.5 F4:.5 F4:.5 D4:2"""),
 'joy': dict(title='Joy to the World', meter=4, bpm=104, notes="""
   C5:1 B4:.75 A4:.25 G4:1.5 F4:.5 | E4:1 D4:1 C4:2"""),
 'susanna': dict(title='Oh Susanna', meter=4, bpm=120, pickup=1, notes="""
   C4:.5 D4:.5 | E4:1 G4:1 G4:1.5 A4:.5 | G4:1 E4:1 C4:1 D4:1 | E4:1 E4:.5 D4:.5 C4:2 |
   E4:1 G4:1 G4:1.5 A4:.5 | G4:1 E4:1 C4:1 D4:1 | E4:1 E4:.5 D4:.5 D4:1 C4:1"""),
 'auldlangsyne': dict(title='Auld Lang Syne', meter=4, bpm=108, pickup=1, notes="""
   G3:1 | C4:1.5 C4:.5 C4:1 E4:1 | D4:1.5 C4:.5 D4:1 E4:1 | C4:1.5 C4:.5 E4:1 G4:1 | A4:3 A4:1 |
   G4:1.5 E4:.5 E4:1 C4:1 | D4:1.5 C4:.5 D4:1 E4:1 | C4:1.5 A3:.5 A3:1 G3:1 | C4:3 A4:1 |
   G4:1.5 E4:.5 E4:1 C4:1 | D4:1.5 C4:.5 D4:1 A4:1 | G4:1.5 E4:.5 E4:1 G4:1 | A4:3 A4:1 |
   G4:1.5 E4:.5 E4:1 C4:1 | D4:1.5 C4:.5 D4:1 E4:.5 D4:.5 | C4:1.5 A3:.5 A3:1 G3:1 | C4:4"""),
 'carolbells': dict(title='Carol of the Bells', meter=3, bpm=118, ramp=[1.0, 1.12, 1.26, 1.42], notes="""
   Bb4:1 A4:.5 Bb4:.5 G4:1 | Bb4:1 A4:.5 Bb4:.5 G4:1 | Bb4:1 A4:.5 Bb4:.5 G4:1 | Bb4:1 A4:.5 Bb4:.5 G4:1"""),
}

NAMES = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}


def midi(n):
    if n.lower() == 'r': return None
    a = 0; i = 1
    while i < len(n) and n[i] in '#b': a += 1 if n[i] == '#' else -1; i += 1
    return 12 * (int(n[i:]) + 1) + NAMES[n[0].upper()] + a


def parse(song):
    bars = [b.split() for b in ' '.join(song['notes'].split()).split('|') if b.strip()]
    return [[(t.split(':')[0], float(t.split(':')[1])) for t in b] for b in bars]


def check():
    ok = True
    for sid, s in LIB.items():
        bars = parse(s); meter = s['meter']; probs = []
        for i, b in enumerate(bars):
            tot = sum(d for _, d in b)
            if i == 0 and s.get('pickup') and abs(tot - s['pickup']) < 0.02: continue
            if abs(tot - meter) > 0.02: probs.append(f'bar {i + 1} = {tot:g} beats (meter {meter})')
        ms = [midi(n) for b in bars for n, _ in b if midi(n) is not None]
        beats = sum(d for b in bars for _, d in b); secs = beats * 60 / s['bpm']
        print(f"{'OK ' if not probs else 'BAD'} {sid:13s} {s['title'][:30]:30s} {len(ms):3d} notes  range {min(ms)}-{max(ms)}  {secs:5.1f} s/pass  {'; '.join(probs)}")
        ok &= not probs
    return ok


HOOKS = [('GUESS THE SONG', 'before the ball finishes'), ('CAN YOU NAME IT?', 'listen to the ball'), ('NAME THIS SONG', 'in 5 seconds'),
         ('ONLY 1 IN 10 GUESS IT', 'can you?'), ('WHAT SONG IS THIS?', 'the ball knows'), ('THIS ONE IS EASY', 'or is it?')]
CTAS = ['Comment the next song', 'Tell me what to play next', 'Which song should the ball play next?', 'Drop your song request below']
THEMES = [200, 330, 150, 20, 260, 95, 175, 300]            # base colour (hue) of the pads and background


def make(sid, seed=None):
    rnd = random.Random(seed if seed is not None else random.randrange(10 ** 9)); s = LIB[sid]
    bars = parse(s); flat = [(n, d) for b in bars for n, d in b]
    beats = sum(d for _, d in flat); bpm = s['bpm'] * rnd.choice([0.9, 1.0, 1.0, 1.1])
    one = beats * 60 / bpm
    passes = max(1, min(4, round(26 / one)))
    while passes * one > 40 and passes > 1: passes -= 1
    # a song longer than 40 s is cut at a bar line
    if one > 40:
        keep = []; t = 0
        for b in bars:
            bd = sum(d for _, d in b) * 60 / bpm
            if t + bd > 38: break
            keep += b; t += bd
        flat = keep
    shift = rnd.choice([0, 0, 0, 2, -2, 3]) if sid not in ('furelise', 'turkish') else 0          # a different key now and then
    notes = []
    for n, d in flat:
        if n.lower() == 'r' or shift == 0: notes.append([n, d]); continue
        m = midi(n) + shift; octv = m // 12 - 1; names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
        notes.append([f'{names[m % 12]}{octv}', d])
    hook = rnd.choice(HOOKS)
    return {'id': sid, 'title': s['title'], 'ramp': s.get('ramp'), 'bpm': round(bpm, 1), 'hue': rnd.choice(THEMES), 'passes': passes, 'hook': hook[0], 'hook2': hook[1],
            'cta': rnd.choice(CTAS), 'notes': notes, 'lead_in': 1.3, 'outro': 3.6}


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or a[0] == 'check': sys.exit(0 if check() else 1)
    if a[0] == 'list': print('\n'.join(f'{k}: {v["title"]}' for k, v in LIB.items()))
    if a[0] == 'make': json.dump(make(a[1], int(a[3]) if len(a) > 3 else None), open(a[2], 'w'), indent=1)
