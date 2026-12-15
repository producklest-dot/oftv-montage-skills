#!/usr/bin/env python3
"""Subject matte for ONE clip (optional background softening) + the hair-edge check of rule r53 / k_look_0.

  matte.py --project P --target C014 [--width 1280]
  matte.py --project P --target F86:5-15 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test

Model: RobustVideoMatting mobilenetv3 (local weights ~/Apps/_resources/models/rvm/rvm_mobilenetv3.pth, recurrent = temporally
stable), torch MPS, frames at --width (default 1280; the alpha is upscaled by ffmpeg in look.py), downsample_ratio 0.375.
Writes look/L###_matte.mp4 (grey alpha, h264 crf 12) + L###_matte.json with the edge check:
  edge_flicker  mean |alpha_t - alpha_t-1| inside the soft-edge band (0.05 < alpha < 0.95, dilated 6 px) on frames where
                the person barely moves (mask area change < 1%) - a clean matte is stable there; boiling hair edge is not.
  edge_band_pct share of frame in the soft band (very large = undecided matte, hair against busy background)
  edge_ok       edge_flicker <= 0.06 and edge_band_pct <= 6   (first values; measured on Sakura, see SKILL.md)
Plus look/L###_matte_check.jpg: 3 frames, blurred-background composite, 200% crop around the head - an AGENT MUST LOOK at it
(manual part of k_look_0): halo, cut hair, background leaking around hair = no blur in this clip."""
import argparse, os, sys, json, subprocess, time
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(__file__))
import ebc

RVM = "/Volumes/CLAUDE/2_Apps/_resources/models/rvm"
ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--target", required=True)
ap.add_argument("--out"); ap.add_argument("--width", type=int, default=1280); a = ap.parse_args()
T = ebc.Target(a.project, a.target, out=a.out); lid = T.fid("L")
sys.path.insert(0, RVM + "/RobustVideoMatting-master")
import torch
from model import MattingNetwork
dev = "mps" if torch.backends.mps.is_available() else "cpu"
net = MattingNetwork("mobilenetv3").eval().to(dev); net.load_state_dict(torch.load(RVM + "/rvm_mobilenetv3.pth", map_location=dev))

ia, nf = T.norm(True)
W = a.width
OW, OH = (T.info["w"], T.info["h"]) if T.src.get("rotation", 0) in (0, 180, -180) else (T.info["h"], T.info["w"])
H = int(round(W * OH / OW / 2) * 2)
dec = subprocess.Popen(ebc.FF + ia + ["-ss", "%.3f" % T.s, "-i", T.path, "-t", "%.3f" % (T.e - T.s), "-vf",
                                      ",".join(x for x in [nf, "scale=%d:%d" % (W, H), "format=rgb24"] if x), "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
mp4 = T.rel("look", lid + "_matte.mp4")
enc = subprocess.Popen(ebc.FF + ["-f", "rawvideo", "-pix_fmt", "gray", "-s", "%dx%d" % (W, H), "-r", str(T.fps), "-i", "-",
                                 "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-y", mp4], stdin=subprocess.PIPE)
rec = [None] * 4; prev = None; flick = []; band = []; n = 0; keep = []; t0 = time.time()
fs = W * H * 3
with torch.no_grad():
    while True:
        b = dec.stdout.read(fs)
        if len(b) < fs: break
        rgb = np.frombuffer(b, np.uint8).reshape(H, W, 3)
        x = torch.from_numpy(rgb).to(dev).permute(2, 0, 1)[None].float() / 255
        fgr, pha, *rec = net(x, *rec, downsample_ratio=0.375)
        al = pha[0, 0].cpu().numpy()
        enc.stdin.write((al * 255).astype(np.uint8).tobytes())
        soft = (al > 0.05) & (al < 0.95); bd = cv2.dilate(soft.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
        band.append(soft.mean() * 100)
        if prev is not None and abs((al > 0.5).mean() - (prev > 0.5).mean()) < 0.01 and bd.sum() > 100:
            flick.append(float(np.abs(al - prev)[bd].mean()))
        if n in (int(T.fps), int(T.fps * (T.e - T.s) / 2), int(T.fps * (T.e - T.s)) - int(T.fps)): keep.append((rgb.copy(), al.copy()))
        prev = al; n += 1
enc.stdin.close(); enc.wait(); dt = time.time() - t0
ef = float(np.mean(flick)) if flick else None; bp = float(np.mean(band)) if band else None
ok = ef is not None and ef <= 0.06 and bp <= 6
# visual check sheet: composite with blurred background, 200% crop around the head
tiles = []
for rgb, al in keep:
    bgr = rgb[..., ::-1].astype(np.float32); bl = cv2.GaussianBlur(bgr, (0, 0), 8)
    comp = (bgr * al[..., None] + bl * (1 - al[..., None])).astype(np.uint8)
    ys, xs = np.where(al > 0.5)
    if len(ys):
        cy, cx = int(np.percentile(ys, 5)), int(np.median(xs)); ch, cw = H // 4, W // 4
        y0, x0 = max(0, cy - ch // 3), max(0, min(W - cw, cx - cw // 2))
        crop = cv2.resize(comp[y0:y0 + ch, x0:x0 + cw], (cw * 2, ch * 2), interpolation=cv2.INTER_NEAREST)
        tiles.append(np.hstack([cv2.resize(comp, (cw * 2, int(cw * 2 * H / W))), cv2.resize(crop, (cw * 2, int(cw * 2 * H / W)))]))
if tiles: cv2.imwrite(T.rel("look", lid + "_matte_check.jpg"), np.vstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 90])
J = {"clip": T.clip or T.key, "model": "rvm_mobilenetv3", "width": W, "frames": n, "fps_proc": round(n / max(dt, 1e-3), 1),
     "edge_flicker": round(ef, 4) if ef is not None else None, "edge_band_pct": round(bp, 2) if bp is not None else None,
     "edge_ok": bool(ok), "check_image": os.path.relpath(T.rel("look", lid + "_matte_check.jpg"), T.outdir),
     "manual": "agent looks at the check image at 200%: hair edge, halo, leaks; any doubt -> edge_ok false (r53)"}
ebc.save_json(T.rel("look", lid + "_matte.json"), J, "matte/1")
print(json.dumps(J))
