#!/usr/bin/env python3
"""Render a clip excerpt through the colorist chain (what the assembler will do) + before/after stills. For tests, boards
and the critics; the FINAL is rendered by the assembler in one pass from the same filter strings.

  render.py --project P --target C014 [--dur 5] [--at 0.3] [--scale 1] [--still-only]
  render.py --project P --target F86:5-15 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test

Writes <out>/renders/<key>_{before,graded,look}.mp4  (before = normalised only; graded = +stab +lut3d; look = +look graph)
       <out>/renders/<key>_board.jpg  (before | graded | look, plus a 200% face crop row)  and prints encode fps per variant.
Encoder: hevc_videotoolbox main10, 4K kept when the source is 4K (DUCK: 4K out if shot in 4K), bt709 SDR tags."""
import argparse, os, sys, json, subprocess, time
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(__file__))
import ebc

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--target", required=True)
ap.add_argument("--out"); ap.add_argument("--dur", type=float, default=5.0); ap.add_argument("--at", type=float, default=0.3)
ap.add_argument("--variants", default="before,graded,look", help="subset, or board (rebuild board only)"); a = ap.parse_args()
T = ebc.Target(a.project, a.target, out=a.out)
def J(sub, pre):
    p = T.rel(sub, T.fid(pre) + ".json"); return json.load(open(p)) if os.path.exists(p) else None
K, S, L = J("color", "K"), J("stab", "T"), J("look", "L")
ia, nf = T.norm(True)
st = T.s + max(0.0, (T.e - T.s - a.dur) * a.at); du = min(a.dur, T.e - T.s)
stab_f = S["filter"] if S and S.get("decision") == "stab" else ""
lut_f = K["filter"]["vf"].split(",")[-1] if K and K["params"].get("lut") else ""
# stab trf frame 0 = clip start: when the excerpt starts later, vidstab needs the same start -> render from clip start, trim after
pre_trim = stab_f != "" and st > T.s
rd = os.path.dirname(T.rel("renders", "x")); key = T.key if not T.clip else T.clip
res = {}
for v in [x for x in a.variants.split(",") if x in ("before", "graded", "look")]:   # --variants board = only rebuild the board
    chain = [nf]
    if v in ("graded", "look"): chain += [stab_f, lut_f]
    lin = ",".join(x for x in chain if x)
    if pre_trim and v != "before":
        lin = ",".join(x for x in [lin, "trim=start=%.3f:duration=%.3f,setpts=PTS-STARTPTS" % (st - T.s, du)] if x)
        ss, tt = T.s, (st - T.s) + du
    else:
        ss, tt = st, du
    if v == "look" and L:
        fc = "[0:v]%s[in];%s" % (lin or "null", L["filter_complex"]); mp = ["-filter_complex", fc, "-map", "[out]"]
    else:
        mp = ["-vf", ",".join(x for x in [lin, "format=yuv420p10le"] if x)]
    out = os.path.join(rd, "%s_%s.mp4" % (key, v))
    cmd = ebc.FF + ia + ["-ss", "%.3f" % ss, "-t", "%.3f" % tt, "-i", T.path] + mp + ["-t", "%.3f" % du, "-frames:v", str(int(round(du * T.fps))),   # output capped: the look graph has looping still-image masks that otherwise run past the clip end (F53: 339 frames for 300)
        
        "-an", "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "50M", "-tag:v", "hvc1",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-y", out]
    t0 = time.time(); r = subprocess.run(cmd, capture_output=True, text=True); dt = time.time() - t0
    if r.returncode: print(v, "FAILED", r.stderr[-800:]); continue
    n = int(round(du * T.fps)); res[v] = {"file": out, "sec": round(dt, 1), "fps": round(n / dt, 1)}
    print(v, "%.1fs for %d frames = %.1f fps" % (dt, n, n / dt))

# board: middle frame of each variant, picked by frame INDEX (-ss on the grainy look file landed on a different frame) + 200% crop around the face (variants rendered earlier are reused)
for v in ("before", "graded", "look"):
    f_ = os.path.join(rd, "%s_%s.mp4" % (key, v))
    if v not in res and os.path.exists(f_): res[v] = {"file": f_, "sec": None, "fps": None, "reused": True}
tiles, crops = [], []
for v in [x for x in ("before", "graded", "look") if x in res]:
    p = subprocess.run(ebc.FF + ["-i", res[v]["file"], "-frames:v", "1", "-vf", "select=eq(n\\,%d),format=bgr24" % int(du * T.fps / 2), "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
    im = cv2.imdecode(np.frombuffer(p.stdout, np.uint8), 1)
    if im is None: continue
    cv2.imwrite(os.path.join(rd, "%s_%s.png" % (key, v)), im)
    s = ebc.small(im); h0, w0 = s.shape[:2]
    d = cv2.FaceDetectorYN.create(ebc.face_region.__globals__["_YN"], "", (w0, h0), 0.8); _, fc = d.detect(s)
    sc = im.shape[1] / w0
    if fc is not None and len(fc):
        x, y, w, h = (fc[np.argmax(fc[:, 2] * fc[:, 3]), :4] * sc).astype(int)
        cw = int(w * 1.0); y0, x0 = max(0, y), max(0, x)
        crop = im[y0:y0 + h, x0:x0 + cw]
        crops.append(cv2.resize(crop, (480, int(480 * crop.shape[0] / max(1, crop.shape[1]))), interpolation=cv2.INTER_NEAREST) if crop.size else None)
    t = cv2.resize(im, (960, int(960 * im.shape[0] / im.shape[1]))); cv2.putText(t, "%s %s" % (key, v), (12, 36), 0, 1.1, (0, 255, 255), 2); tiles.append(t)
if tiles:
    hmax = max(t.shape[0] for t in tiles); tiles = [cv2.copyMakeBorder(t, 0, hmax - t.shape[0], 0, 0, cv2.BORDER_CONSTANT) for t in tiles]
    board = np.hstack(tiles)
    crops = [c for c in crops if c is not None]
    if crops and len(crops) == len(tiles):
        ch = max(c.shape[0] for c in crops); row = np.hstack([cv2.copyMakeBorder(c, 0, ch - c.shape[0], 0, 960 - c.shape[1], cv2.BORDER_CONSTANT) for c in crops])
        board = np.vstack([board, row])
    cv2.imwrite(os.path.join(rd, "%s_board.jpg" % key), board, [cv2.IMWRITE_JPEG_QUALITY, 88])
ebc.save_json(os.path.join(rd, "%s_render.json" % key), {"target": key, "excerpt_raw": [round(st, 3), round(st + du, 3)], "variants": res,
              "size": [T.info["w"], T.info["h"]], "hdr_in": T.hdr}, "colorist_render/1")
print(json.dumps(res))
