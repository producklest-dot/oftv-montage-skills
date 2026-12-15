#!/usr/bin/env python3
"""Camera look + minimal retouch for ONE clip -> look/L###.json (+ face-light mask png, optional matte) and a filter string.

  look.py --project P --target C014 [--preset look_preset.json] [--retouch auto|off|on] [--bg-blur off|auto] [--strength 0.3]
  look.py --project P --target F86:5-15 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test

ONE preset per video (k_look_6 "the look is the same in every clip"): <out>/look/look_preset.json, written on first use,
afterwards only READ. Per clip only measured things adapt: denoise strength (shadow noise), face-light position, retouch on/off.

Chain (all ffmpeg-native, runs at 4K; order matters, applied AFTER the colour lut3d):
  1 denoise      hqdn3d by measured shadow noise sigma (8-bit units at 1920 px): <1.2 off · <2.5 light · else medium
  2 retouch      skin smoothing ONLY inside a skin mask: chromakey (similarity 0.035 = UV distance ~0.05, tested F86) on the clip's own measured skin colour (per frame, follows
                 her) x static face/body region (union of YuNet faces over 5 frames, generous) -> blurred mask ->
                 maskedmerge(original, bilateral-smoothed, mask * strength). strength 0.3 default = pores stay (texture
                 metric in c_look). Under-eye / stray hair / figure are NOT automated (see SKILL.md).
  3 tone         gentle S-curve with highlight roll-off (whites to 0.975, no hard clip) - same for every clip
  4 face light   +~5% exposure in a soft ellipse around her face (static per clip, from the face positions), maskedmerge
  5 bg blur      only with --bg-blur auto AND a matte (matte.py) whose edge check passed (r53: dirty hair edge -> no blur)
  6 sharpen      cas (contrast adaptive) 0.25 - low halo
  7 film         vignette (PI/7, subtle) + temporal luma grain 3 (4K) - the preset's "film character"
"""
import argparse, os, sys, json, hashlib
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(__file__))
import ebc

DEFAULT_PRESET = {"name": "oftv_camera_v1",
                  "curve": "0/0 0.06/0.045 0.25/0.235 0.5/0.505 0.75/0.77 0.9/0.895 1/0.975",
                  "sharpen": "cas=strength=0.25", "vignette": "vignette=angle=PI/7", "grain": 3,
                  "face_light_gain": 0.05, "retouch_strength": 0.3, "bg_blur_sigma": 6,
                  "denoise": {"light": "hqdn3d=1.5:1.2:3:3", "medium": "hqdn3d=3:2.5:5:5"}}

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--target", required=True)
ap.add_argument("--out"); ap.add_argument("--preset"); ap.add_argument("--retouch", default="auto", choices=["auto", "on", "off"])
ap.add_argument("--bg-blur", default="off", choices=["off", "auto"]); ap.add_argument("--strength", type=float)
a = ap.parse_args()
T = ebc.Target(a.project, a.target, out=a.out)
lid = T.fid("L")
pp = a.preset or T.rel("look", "look_preset.json")
# v2 (2026-11-22): the preset = THIS video's grade chosen from profile d_look + style pack, baked into look/look_grade.cube by
# look_style.py. A missing or v1 preset (no "grade") is (re)built here once - every clip of the video then shares it (k_look_6).
if not os.path.exists(pp) or not json.load(open(pp)).get("grade"):
    import subprocess
    cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "look_style.py"), "--project", a.project, "--force"]
    if a.out: cmd += ["--out", a.out]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
PR = json.load(open(pp))
for k_, v_ in DEFAULT_PRESET.items(): PR.setdefault(k_, v_)
phash = hashlib.sha1(json.dumps({k: v for k, v in PR.items() if k not in ("schema", "made_by", "saved")}, sort_keys=True).encode()).hexdigest()[:10]
grade_cube = os.path.join(T.outdir, PR["grade_cube"]) if PR.get("grade_cube") else None

# colour first (look sits on top of the grade): reuse the clip's K json cube when present
kj = T.rel("color", T.fid("K") + ".json")
K = json.load(open(kj)) if os.path.exists(kj) else None
cube = os.path.join(T.outdir, K["params"]["lut"]) if K and K["params"].get("lut") else None
times = T.sample_times(5)
frames = [T.frame(t, width=1920) for t in times]
graded = [ebc.apply_cube(f, cube) if cube else f for f in frames]


def shadow_noise(bgr):
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hf = g - cv2.GaussianBlur(g, (0, 0), 1.5)
    grad = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    m = (g < 80) & (grad < np.percentile(grad, 40))
    if m.sum() < 5000: m = grad < np.percentile(grad, 30)
    return float(1.4826 * np.median(np.abs(hf[m])))


noise = float(np.median([shadow_noise(f) for f in graded]))
den = None if noise < 1.2 else ("light" if noise < 2.5 else "medium")

# face boxes (YuNet at 640 px) -> face union for retouch region + light centre
boxes = []
for f in graded:
    s = ebc.small(f); h0, w0 = s.shape[:2]
    d = cv2.FaceDetectorYN.create(ebc.face_region.__globals__["_YN"], "", (w0, h0), 0.8); _, fc = d.detect(s)
    if fc is not None:
        fc = fc[(fc[:, 2] * fc[:, 3]) >= 0.008 * w0 * h0]
        for x, y, w, h in fc[:, :4]: boxes.append([x / w0, y / h0, w / w0, h / h0])
boxes = np.array(boxes)
OW, OH = (T.info["w"], T.info["h"]) if T.src.get("rotation", 0) in (0, 180, -180) else (T.info["h"], T.info["w"])
light_png = region_png = None
if len(boxes):
    cx, cy = np.median(boxes[:, 0] + boxes[:, 2] / 2), np.median(boxes[:, 1] + boxes[:, 3] / 2); fw, fh = np.median(boxes[:, 2]), np.median(boxes[:, 3])
    mw, mh = 960, int(960 * OH / OW)
    m = np.zeros((mh, mw), np.float32)
    cv2.ellipse(m, (int(cx * mw), int((cy + fh * 0.15) * mh)), (int(fw * mw * 1.4), int(fh * mh * 1.7)), 0, 0, 360, 1.0, -1)
    m = cv2.GaussianBlur(m, (0, 0), fw * mw * 0.6)
    light_png = T.rel("look", lid + "_light.png"); cv2.imwrite(light_png, (m / max(m.max(), 1e-6) * 255).astype(np.uint8))
    r = np.zeros((mh, mw), np.float32)
    x0, x1 = boxes[:, 0].min() - boxes[:, 2].max() * 0.6, (boxes[:, 0] + boxes[:, 2]).max() + boxes[:, 2].max() * 0.6
    y0, y1 = boxes[:, 1].min() - boxes[:, 3].max() * 0.4, (boxes[:, 1] + boxes[:, 3]).max() + boxes[:, 3].max() * 1.6   # face + neck/chest
    cv2.rectangle(r, (int(max(0, x0) * mw), int(max(0, y0) * mh)), (int(min(1, x1) * mw), int(min(1, y1) * mh)), 1.0, -1)
    r = cv2.GaussianBlur(r, (0, 0), 25)
    region_png = T.rel("look", lid + "_region.png"); cv2.imwrite(region_png, (r * 255).astype(np.uint8))

# skin key colour for chromakey = this clip's measured skin AFTER grading (Lab -> sRGB hex)
skin_hex = None
st = [ebc.skin_stats(f) for f in graded]; st = [s for s in st if s]
if st:
    import colour
    rgb = np.clip(colour.XYZ_to_sRGB(colour.Lab_to_XYZ(np.mean([s["lab"] for s in st], 0))), 0, 1)
    skin_hex = "0x%02X%02X%02X" % tuple(int(round(c * 255)) for c in rgb)
retouch = (a.retouch == "on") or (a.retouch == "auto" and skin_hex is not None and region_png is not None)
strength = a.strength if a.strength is not None else PR["retouch_strength"]

matte = os.path.join(T.outdir, "look", lid + "_matte.mp4"); mjson = os.path.join(T.outdir, "look", lid + "_matte.json")
bg_ok = a.bg_blur == "auto" and os.path.exists(matte) and os.path.exists(mjson) and json.load(open(mjson)).get("edge_ok")

# ---- filter graph (one input [0] -> one output); masks are scaled to the clip size by ffmpeg
FMT = "yuv420p10le"
g = []; cur = "[in]"
if den: g.append("%s%s[d]" % (cur, PR["denoise"][den])); cur = "[d]"
if PR.get("chroma_denoise"): g.append("%s%s[cd]" % (cur, PR["chroma_denoise"])); cur = "[cd]"      # chroma only: phone blotches
if retouch:
    rsc = float(PR.get("retouch_scale") or 1.0)
    g.append("%ssplit=3[r0][r1][r2]" % cur)
    if rsc < 1.0:   # bilateral at half size then back up: 4K speed; the result is merged through a soft mask at 0.3 anyway
        g.append("[r1]scale=%d:%d,bilateral=sigmaS=%g:sigmaR=0.08,scale=%d:%d,format=%s[rs]" % (int(OW * rsc) // 2 * 2, int(OH * rsc) // 2 * 2, max(2, 8 * rsc), OW, OH, FMT))
    else:
        g.append("[r1]bilateral=sigmaS=8:sigmaR=0.08,format=%s[rs]" % FMT)
    g.append("[r2]format=yuv420p,scale=960:-2,chromakey=color=%s:similarity=0.035:blend=0.03,format=yuva420p,alphaextract,format=gray,negate,lutyuv=y='clip((val-70)*1.8,0,255)'[ka]" % skin_hex)
    g.append("movie='%s',format=gray,loop=-1:size=1[rg]" % region_png)
    g.append("[ka][rg]scale2ref=w=iw:h=ih[ka2][rg2]")
    g.append("[ka2][rg2]blend=all_mode=multiply:shortest=1,gblur=sigma=3,lutyuv=y=val*%.3f,scale=%d:%d,format=%s[rm]" % (strength, OW, OH, FMT))
    g.append("[r0]format=%s[ro]" % FMT)
    g.append("[ro][rs][rm]maskedmerge[rt]"); cur = "[rt]"
if grade_cube:   # the video's grade (tone + vibrance + split tone, skin and shadows protected) - one lut3d, fast
    g.append("%slut3d=file='%s':interp=tetrahedral,format=%s[tn]" % (cur, grade_cube, FMT)); cur = "[tn]"
else:
    g.append("%scurves=master='%s'[tn]" % (cur, PR["curve"])); cur = "[tn]"
if light_png:
    gain = PR["face_light_gain"]
    g.append("%sformat=%s,split[l0][l1]" % (cur, FMT))
    g.append("[l1]curves=master='0/0 0.5/%.3f 1/1'[lb]" % (0.5 + gain))
    g.append("movie='%s',format=gray,scale=%d:%d,format=%s,loop=-1:size=1[lm]" % (light_png, OW, OH, FMT))
    g.append("[l0][lb][lm]maskedmerge[lt]"); cur = "[lt]"
if bg_ok:
    g.append("%sformat=%s,split[b0][b1]" % (cur, FMT))
    g.append("[b1]gblur=sigma=%d[bb]" % PR["bg_blur_sigma"])
    g.append("movie='%s',format=gray,scale=%d:%d,format=%s[bm]" % (matte, OW, OH, FMT))
    g.append("[bb][b0][bm]maskedmerge[bt]"); cur = "[bt]"
sharp = PR["sharpen"] if "planes" in PR["sharpen"] else PR["sharpen"] + ":planes=1"     # luma only (C027 chroma noise)
g.append("%s%s,%s,noise=c0s=%d:c0f=t,format=%s[out]" % (cur, sharp, PR["vignette"], PR["grain"], FMT))
graph = ";".join(g)

L = {"clip": T.clip or T.key, "f": T.f, "raw": [round(T.s, 3), round(T.e, 3)], "preset": os.path.relpath(pp, T.outdir), "preset_hash": phash,
     "retouch": ["skin"] if retouch else [], "retouch_not_automated": ["under_eye", "shine", "stray_hair", "figure"],
     "bg_blur": bool(bg_ok), "strength": strength if retouch else 0.0,
     "mask": os.path.relpath(matte, T.outdir) if bg_ok else None,
     "denoise": den, "noise_sigma": round(noise, 2), "skin_key": skin_hex,
     "face_light": os.path.relpath(light_png, T.outdir) if light_png else None,
     "retouch_region": os.path.relpath(region_png, T.outdir) if region_png else None,
     "filter_complex": graph, "filter_io": "graph input [in] = clip AFTER normalise/stab/lut3d; output [out]",
     "faces_found": int(len(boxes)), "grade_cube": PR.get("grade_cube"), "grade_cube_sha": PR.get("grade_cube_sha"),
     "grade_family": (PR.get("grade") or {}).get("family")}
out = ebc.save_json(T.rel("look", lid + ".json"), L, "look/1")
print(json.dumps({"out": out, "denoise": den, "noise": round(noise, 2), "retouch": retouch, "skin_key": skin_hex, "faces": len(boxes), "bg_blur": bool(bg_ok)}))
