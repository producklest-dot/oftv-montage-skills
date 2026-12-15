#!/usr/bin/env python3
"""Measure shake of ONE clip and stabilise it if it is fixable -> stab/T###.json + T###.trf (rule r8 / r9).

  stab.py --project P --target C014 [--crop-max 6] [--force]
  stab.py --project P --target F70:2-9 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test

1. shake.py metric on the clip range (640 px, <=30 fps): shake_pct (RMS high-pass residual, % width), jitter_pct, rot_deg,
   crop_need_pct.
2. decision (thresholds measured on Sakura, see SKILL.md "Tested on"):
     shake_pct < 0.15 or jitter_pct < 0.04             -> "none"   (tripod / steady hand / smooth sway: never touch, no crop)
     crop_need_pct <= 1.5 * crop_max (12 %)            -> "stab"   (vidstab, crop limited to crop_max = 8 %)
     else                                               -> "replace" (r9: the cutter swaps the shot; we do not crop 20%)
3. stab: vidstabdetect on a 960 px copy of the normalised range (ASCII trf), local motions scaled x(out_w/960) so the
   trf is valid for the full-res (4K) transform; full-res detect ran at 0.6 fps on 4K60 (F21) - unusable. Transform:
     vidstabtransform=input=<trf>:smoothing=<1 s of frames>:optzoom=0:zoom=<crop_pct>:maxshift=<margin px>:maxangle=0.02
                      :crop=black:interpol=bicubic,unsharp=5:5:0.3
   crop_pct = min(crop_max, max(1.5, crop_need_pct)); maxshift = the border that zoom hides, so no black edges.
   iPhone .MOV files carry NO gyro samples (checked with exiftool -ee on Sakura: only DetectedFace*, LivePhotoInfo,
   VideoOrientation timed metadata), so method is always vidstab; method "gyro" is reserved for action cams.
4. a 640 px render of the stabilised range is measured again -> residual (shake_pct after), so T###.json carries
   before/after. Rule r8: graphics anchored in this clip must be re-checked by c_spatial -> "recheck":["c_spatial"].
The assembler must apply the transform to EXACTLY the trimmed range [raw s, raw e] (frame 0 of the trf = frame at s)."""
import argparse, os, subprocess, sys, time, json
sys.path.insert(0, os.path.dirname(__file__))
import ebc, shake

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--target", required=True)
ap.add_argument("--out"); ap.add_argument("--crop-max", type=float, default=8.0); ap.add_argument("--force", action="store_true")
ap.add_argument("--no-hw", action="store_true")
a = ap.parse_args()
T = ebc.Target(a.project, a.target, out=a.out)
tid = T.fid("T")
ia, nf = T.norm(not a.no_hw)
t0 = time.time()
before = shake.measure(T.path, T.s, T.e, pre_args=ia, norm=nf)
t_meas = time.time() - t0
if (before.get("shake_pct", 0) < 0.15 or before.get("jitter_pct", 0) < 0.04) and not a.force: decision = "none"   # F31: jitter 0.021, stab made it worse (0.021->0.055)
elif before.get("crop_need_pct", 99) <= 1.5 * a.crop_max or a.force: decision = "stab"
else: decision = "replace"
J = {"clip": T.clip or T.key, "f": T.f, "raw": [round(T.s, 3), round(T.e, 3)], "method": "vidstab", "decision": decision,
     "before": before, "crop_pct": 0.0, "residual": before.get("shake_pct"), "trf": None, "filter": "", "recheck": [],
     "gyro": "none in iPhone MOV (exiftool -ee: no motion samples)", "timing_s": {"measure": round(t_meas, 1)}}
if decision == "stab":
    trf = T.rel("stab", tid + ".trf")
    crop = round(min(a.crop_max, max(1.5, before["crop_need_pct"])), 2)
    w = T.info["w"] if T.src.get("rotation", 0) in (0, 180, -180) else T.info["h"]
    margin = int(w * crop / 200)
    fps = T.fps; sm = int(round(fps * 1.0))   # 1 s: F21 test 0.5 s -> shake 1.67, 1 s -> 1.33
    # detect on a 960 px copy (48 fps vs 0.6 fps at 4K, measured on F21) and scale the ASCII local motions to output pixels
    k = w / 960.0
    small_trf = trf + ".960.txt"
    det = ",".join(x for x in [nf, "scale=960:-2", "vidstabdetect=shakiness=6:accuracy=9:stepsize=4:mincontrast=0.2:fileformat=1:result='%s'" % small_trf] if x)
    t1 = time.time()
    r = subprocess.run(ebc.FF + ia + ["-ss", "%.3f" % T.s, "-i", T.path, "-t", "%.3f" % (T.e - T.s), "-vf", det, "-an", "-f", "null", "-"],
                       capture_output=True, text=True)
    if r.returncode: raise SystemExit("vidstabdetect failed: " + r.stderr[-400:])
    import re as _re
    def _scale(m):
        v = m.group(1).split(); v[:5] = [str(int(round(int(x) * k))) for x in v[:5]]; return "(LM " + " ".join(v) + ")"
    open(trf, "w").write(_re.sub(r"\(LM ([^)]*)\)", _scale, open(small_trf).read()))
    J["timing_s"]["detect_960"] = round(time.time() - t1, 1)
    tf = "vidstabtransform=input='%s':smoothing=%d:optzoom=0:zoom=%.2f:maxshift=%d:maxangle=0.02:crop=black:interpol=bicubic,unsharp=5:5:0.3" % (trf, sm, crop, margin)
    # residual: render the stabilised range at 640 px (hw decode) and measure it with the same metric
    chk = T.rel("stab", tid + "_check640.mp4")
    t2 = time.time()
    r = subprocess.run(ebc.FF + ia + ["-ss", "%.3f" % T.s, "-i", T.path, "-t", "%.3f" % (T.e - T.s),
                                      "-vf", ",".join(x for x in [nf, tf, "scale=640:-2"] if x), "-an", "-c:v", "h264_videotoolbox", "-b:v", "4M", "-y", chk],
                       capture_output=True, text=True)
    if r.returncode: raise SystemExit("vidstabtransform failed: " + r.stderr[-400:])
    J["timing_s"]["transform_check"] = round(time.time() - t2, 1)
    after = shake.measure(chk)
    if after.get("jitter_pct", 9) >= before.get("jitter_pct", 0) and after.get("shake_pct", 9) >= before.get("shake_pct", 0):
        J.update({"decision": "none", "note": "stabilised render was not steadier - kept original", "after_try": after}); after = None
    if after is not None: J.update({"crop_pct": crop, "residual": after.get("shake_pct"), "after": after, "trf": os.path.relpath(trf, T.outdir),
              "filter": tf, "recheck": ["c_spatial"], "check_render": os.path.relpath(chk, T.outdir)})
out = ebc.save_json(T.rel("stab", tid + ".json"), J, "stab/1")
print(json.dumps({"out": out, "decision": decision, "before": before, "after": J.get("after"), "crop_pct": J["crop_pct"], "timing_s": J["timing_s"]}))
