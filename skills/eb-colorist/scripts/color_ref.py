#!/usr/bin/env python3
"""Pick or accept the reference skin frame (step 1 of the colorist: `eb stage colorist`).

  color_ref.py --project P --image duck_ref.png [--out DIR]          accept DUCK's frame (always preferred)
  color_ref.py --project P --target F86 --t 12.0 [--out DIR]         a frame of a raw file / clip
  color_ref.py --project P --auto C001 C002 ... | F84 F86 ... [--out DIR]
        auto: 3 frames per candidate, scored: skin hue near 47 (oftv-color gate 35..70, natural 40..55), neutral cast
        small, no clipping, big face; best frame wins. Show it to DUCK before grading everything (memory: color-match-by-skin).
Writes <out>/color/reference.jpg (+ reference.json with skin Lab/hue - the target every clip is matched to).
Default out = <project>/30_elements (project mode)."""
import argparse, os, sys, cv2
sys.path.insert(0, os.path.dirname(__file__))
import ebc

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--image")
ap.add_argument("--target"); ap.add_argument("--t", type=float); ap.add_argument("--auto", nargs="+")
ap.add_argument("--out"); a = ap.parse_args()
P = ebc.ebio.Project(a.project)
outdir = os.path.abspath(a.out) if a.out else P.path("30_elements")


def score(img):
    sk = ebc.skin_stats(img); fs = ebc.frame_stats(img)
    if not sk: return None, sk, fs
    cast = max(map(abs, fs.get("cast_ab", [0, 0])))
    s = abs(sk["hue"] - 47) + 2 * max(0, cast - 6) + 5 * fs["clip_hi_pct"] - min(sk["n"], 20000) / 2000.0
    return s, sk, fs


if a.image:
    img = cv2.imread(a.image); src = {"image": os.path.abspath(a.image)}
elif a.target:
    T = ebc.Target(a.project, a.target, out=outdir); img = T.frame(a.t if a.t is not None else (T.s + T.e) / 2)
    src = {"target": a.target, "t": a.t}
else:
    best = None
    for spec in a.auto:
        T = ebc.Target(a.project, spec, out=outdir)
        for t in T.sample_times(3):
            im = T.frame(t, width=1920); s, sk, fs = score(im)
            print(spec, round(t, 2), "score", s if s is None else round(s, 2), sk and sk["hue"], fs.get("cast_ab"))
            if s is not None and (best is None or s < best[0]): best = (s, im, {"target": spec, "t": round(t, 3)})
    if not best: raise SystemExit("no candidate frame has a dominant face")
    _, img, src = best

s, sk, fs = score(img)
if not sk: raise SystemExit("reference has no measurable face skin - choose another frame")
jpg = os.path.join(outdir, "color", "reference.jpg"); os.makedirs(os.path.dirname(jpg), exist_ok=True)
cv2.imwrite(jpg, img, [cv2.IMWRITE_JPEG_QUALITY, 95])
warn = []
if not 40 <= sk["hue"] <= 55: warn.append("skin hue %.1f outside natural 40..55: fits will rotate target into 40..60" % sk["hue"])
if max(map(abs, fs.get("cast_ab", [0, 0]))) > 8: warn.append("reference has a WB cast %s" % fs.get("cast_ab"))
ebc.save_json(os.path.join(outdir, "color", "reference.json"),
              {"ref_frame": "color/reference.jpg", "from": src, "skin": sk, "frame": fs, "warnings": warn}, "color_ref/1")
print("reference", jpg, "skin", sk, "frame", fs, "\n".join(warn))
