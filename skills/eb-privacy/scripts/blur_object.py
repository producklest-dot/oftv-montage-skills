"""MAKER: blur track for a NON-face object - plate, address / house number, ticket, screen, brand, symbol (r5 last resort,
r108, r109, r110). Seed = one box at one moment (from a scan_text candidate or drawn by the agent on a frame); the box is
tracked forward and backward through the span with Lucas-Kanade flow (corner features inside the box, median shift +
scale), the polygon = the tracked quad grown 25%. Writes one 30_elements/blur/B###.json (same renderer as faces).

    python blur_object.py <project> F31 --s 10 --e 30 --at 17.0 --box 120,240,60,50 --target address [--video ...]
    (the box of a scan_text candidate = its "q" quad x frame size, in the cached <F>.text.json)

Holds: the track is "lost" when < 6 features survive or the box leaves the picture; lost frames are NOT blurred, so
`holds:false` => r108: replace the shot. The critic for these is the agent's eye on the rendered excerpt (strips are written
to 50_build/cache/privacy/objects/) plus scan_text.py on the blurred render (the text must no longer be read by OCR).
"""
import argparse, glob, json, os, sys
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("f"); ap.add_argument("--s", type=float, default=0.0)
ap.add_argument("--e", type=float); ap.add_argument("--at", type=float); ap.add_argument("--box");
ap.add_argument("--target", default="address", choices=["plate", "address", "screen", "brand", "symbol"]); ap.add_argument("--video")
a = ap.parse_args()
P = os.path.abspath(a.project); E = plib.ebio(); PR = E.Project(P)
vid = a.video or os.path.join(P, "50_build/cache/proxy/%s.mp4" % a.f)
info = plib.probe(vid); fps = info["fps"]; e = a.e if a.e is not None else info["dur"]
W, H = info["w"], info["h"]
at, box = a.at, [float(v) for v in a.box.split(",")]
fi_at = int(round((at - a.s) * fps))
frames = [cv2.cvtColor(cv2.resize(f, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY) for _, _, f in plib.read_frames(vid, a.s, e)]
N = len(frames); SC = 0.5
lk = dict(winSize=(21, 21), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))


def run(direction):
    out = {}; b = np.array(box, float); fi = fi_at
    pts = None
    while 0 <= fi < N:
        g = frames[fi]
        if pts is None:
            m = np.zeros_like(g); x, y, w, h = (b * SC).astype(int); cv2.rectangle(m, (x, y), (x + w, y + h), 255, -1)
            c = cv2.goodFeaturesToTrack(g, 60, 0.01, 2, mask=m)
            if c is None or len(c) < 6: break
            pts = c.reshape(-1, 2).astype(np.float32); out[fi] = b.copy(); prev = g; fi += direction; continue
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts.reshape(-1, 1, 2), None, **lk)
        ok = st.reshape(-1) == 1
        if ok.sum() < 6: break
        p0, p1 = pts[ok], nxt.reshape(-1, 2)[ok]
        mv = np.median(p1 - p0, 0) / SC
        s_ = float(np.clip(np.median(np.linalg.norm(p1 - p1.mean(0), axis=1) / (np.linalg.norm(p0 - p0.mean(0), axis=1) + 1e-6)), 0.9, 1.1)) if ok.sum() >= 8 else 1.0
        cx, cy = b[0] + b[2] / 2 + mv[0], b[1] + b[3] / 2 + mv[1]; b[2] *= s_; b[3] *= s_; b[0] = cx - b[2] / 2; b[1] = cy - b[3] / 2
        if b[0] + b[2] < 0 or b[1] + b[3] < 0 or b[0] > W or b[1] > H: break
        out[fi] = b.copy(); pts = p1.astype(np.float32); prev = g
        if fi % 15 == 0:   # refresh features so long spans do not run out
            m = np.zeros_like(g); x, y, w, h = (b * SC).astype(int); cv2.rectangle(m, (max(0, x), max(0, y)), (x + w, y + h), 255, -1)
            c = cv2.goodFeaturesToTrack(g, 60, 0.01, 2, mask=m)
            if c is not None and len(c) >= 6: pts = c.reshape(-1, 2).astype(np.float32)
        fi += direction
    return out


tr = run(+1); tr.update(run(-1))
keys = []
for fi in sorted(tr):
    x, y, w, h = tr[fi]; gx, gy = w * 0.125, h * 0.125
    keys.append({"t": round(a.s + fi / fps, 4), "poly": [[round(x - gx, 1), round(y - gy, 1)], [round(x + w + gx, 1), round(y - gy, 1)],
                                                         [round(x + w + gx, 1), round(y + h + gy, 1)], [round(x - gx, 1), round(y + h + gy, 1)]], "src": "flow"})
lost = N - len(tr)
existing = [x[:-5] for x in os.listdir(os.path.join(P, "30_elements/blur")) if x.startswith("B") and x.endswith(".json")]
bid = E.new_id("B", existing)
doc = {"clip": None, "f": a.f, "raw_range": [keys[0]["t"], keys[-1]["t"]], "target": a.target, "size": [W, H], "rot": 0, "fps": fps,
       "video": os.path.relpath(vid, P), "track": keys, "style": "rect_strong", "coverage_pct": None,
       "holds": True, "seed": {"t": at, "box": [round(v, 1) for v in box]},
       "stats": {"frames_span": N, "tracked": len(tr), "not_tracked": lost},
       "note": "object track (not a face); frames outside raw_range are not blurred - if the object is still visible there, "
               "the agent extends the span or r108: replace the shot"}
PR.save("30_elements/blur/%s.json" % bid, doc, schema="blur/1", made_by="eb-privacy")
od = os.path.join(P, "50_build/cache/privacy/objects"); os.makedirs(od, exist_ok=True)
print(bid, a.f, a.target, "seed %.2fs" % at, "tracked %d/%d frames %.2f-%.2fs" % (len(tr), N, keys[0]["t"], keys[-1]["t"]))
