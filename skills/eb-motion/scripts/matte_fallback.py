#!/usr/bin/env python3
"""matte_fallback.py - person matte per frame with Apple Vision (VNGeneratePersonSegmentation, quality 2 = accurate) until
eb-vfx/scripts/matte.py exists. Separate process on purpose (pyobjc must not live in the forked render process).
  python matte_fallback.py VIDEO --start S --dur D --fps F --out DIR      -> DIR/000000.png ... (255 = person)"""
import argparse, os, subprocess, sys
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EDITOR
sys.path.insert(0, os.path.join(EDITOR, "tools"))   # shared ebvision (CONTRACTS v2)
import ebvision as vision

ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--start", type=float, default=0); ap.add_argument("--dur", type=float, required=True)
ap.add_argument("--fps", type=int, default=60); ap.add_argument("--out", required=True); a = ap.parse_args()
os.makedirs(a.out, exist_ok=True); n = int(round(a.dur * a.fps)); w, h = 1920, 1080
p = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-ss", "%.3f" % a.start, "-i", a.video, "-t", "%.3f" % a.dur,
                      "-vf", "fps=%d,scale=%d:%d" % (a.fps, w, h), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
i, prev = 0, None
while i < n:
    b = p.stdout.read(w * h * 3)
    if len(b) < w * h * 3: break
    m = vision.person_mask(np.frombuffer(b, np.uint8).reshape(h, w, 3), 2)
    if prev is not None: m = 0.75 * m + 0.25 * prev        # light temporal smoothing against edge chatter (r53)
    prev = m; cv2.imwrite(os.path.join(a.out, "%06d.png" % i), (np.clip(m, 0, 1) * 255).astype(np.uint8)); i += 1
p.stdout.close(); p.wait()
while 0 < i < n:
    cv2.imwrite(os.path.join(a.out, "%06d.png" % i), (np.clip(prev, 0, 1) * 255).astype(np.uint8)); i += 1
print(i)
