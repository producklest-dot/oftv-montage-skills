#!/usr/bin/env python3
"""Fit ONE clip's colour to the reference skin -> color/K###.json + K###.cube (+ ffmpeg filter string for the assembler).

  color_fit.py --project P --target C014 [--ref 30_elements/color/reference.json] [--mode auto|global|skin_only]
  color_fit.py --project P --target F45:2-12 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test

How (wraps oftv-color, does not rewrite it):
 * 5 frames across the clip range, input-normalised (HLG -> SDR via VideoToolbox), measured with oftv-color's skin
   definition (YuNet face gate + YCrCb skin mask at 640 px).
 * mode global (day / golden / indoor): oftv-color/color_match.py (Reinhard on skin pixels pooled over the 5 frames,
   --hue-band 40 60, --wb neutral-cast pull, strength 0.8) -> 33^3 cube. One cube per clip = no flicker.
 * mode skin_only (night / neon, rule r26 "match only skin, keep the scene's mood"): same skin transfer but baked as a
   colour QUALIFIER - the correction is weighted by how close an input colour is to this clip's skin colour
   (Gaussian in Lab, sigma_ab 14, sigma_L 35) + 15% global. Neon walls / sky keep their colour, skin moves to reference.
 * auto: shots.json daypart night -> skin_only; otherwise measured: frame luma < 0.22 or >12% of pixels strongly
   coloured (chroma > 40) away from skin hues -> skin_only; else global.
 * No face in any frame -> identity (lut null), salvage "no_skin": colour of B-roll is judged by c_even (luma/cast at cuts).
 * After the fit the cube is APPLIED to the same frames and re-measured (numbers below are measured, not predicted).
 * salvage: ok | stylise (skin dE00 after > 6 or hue outside 35..70: rule r68 - stylise the scene, if c_skin still says no
   the cutter covers it) - thresholds are oftv-color's gates (skin jump dE00 <= 6, skin hue 35..70).
Params in the json (wb, exposure, contrast, sat, skin_hue) DESCRIBE the fitted cube (measured skin/neutral shifts); the cube
is what is applied. Filter for the assembler: input_args + vf (normalisation, then lut3d) - apply to the trimmed clip."""
import argparse, os, re, subprocess, sys, json
import numpy as np, cv2, colour
sys.path.insert(0, os.path.dirname(__file__))
import ebc

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--target", required=True)
ap.add_argument("--ref"); ap.add_argument("--out"); ap.add_argument("--mode", default="auto", choices=["auto", "global", "skin_only"])
ap.add_argument("--strength", type=float, default=None, help="default 0.8 global (oftv-color), 1.0 skin_only (Sakura try2: F53 dE 6.45->4.39, F50 4.22->3.05)"); ap.add_argument("--n", type=int, default=5)
a = ap.parse_args()

T = ebc.Target(a.project, a.target, out=a.out)
ref_json = a.ref or os.path.join(T.outdir, "color", "reference.json")
if not os.path.exists(ref_json):
    ref_json = T.P.path("30_elements/color/reference.json")
R = json.load(open(ref_json)); ref_dir = os.path.dirname(os.path.dirname(os.path.abspath(ref_json)))
ref_img = os.path.join(ref_dir, R["ref_frame"]); ref_lab = R["skin"]["lab"]
kid = T.fid("K")
fdir = T.rel("color", "frames/%s_0.png" % kid); fdir = os.path.dirname(fdir)
frames, paths = [], []
for i, t in enumerate(T.sample_times(a.n)):
    im = T.frame(t, width=1920); p = os.path.join(fdir, "%s_%d.png" % (kid, i)); cv2.imwrite(p, im); frames.append(im); paths.append(p)

before = [ebc.skin_stats(f) for f in frames]; fst = [ebc.frame_stats(f) for f in frames]
has_skin = [b for b in before if b]


def measure_mood(fr):
    s = ebc.small(fr); L = ebc.lab(s); C = np.hypot(L[..., 1], L[..., 2]); h = np.degrees(np.arctan2(L[..., 2], L[..., 1])) % 360
    strong = (C > 40) & ~((h > 20) & (h < 90))
    return float(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY).mean() / 255), float(strong.mean())


mode = a.mode; why = "forced"
if mode == "auto":
    dp = T.daypart()
    lum, neon = np.mean([measure_mood(f)[0] for f in frames]), np.mean([measure_mood(f)[1] for f in frames])
    sun = ebc.sun_elevation(T.path)
    if dp == "night": mode, why = "skin_only", "shots.json daypart night"
    elif sun is not None and sun < -4: mode, why = "skin_only", "sun %.1f deg at capture (metadata time+GPS) = night" % sun
    elif lum < 0.22 or neon > 0.12: mode, why = "skin_only", "measured luma %.2f, neon share %.2f" % (lum, neon)
    else: mode, why = "global", "measured luma %.2f, neon share %.2f, sun %s deg (daypart %s)" % (lum, neon, sun, dp)

if a.strength is None: a.strength = 1.0 if mode == "skin_only" else 0.8
cube = T.rel("color", kid + ".cube")
log = ""
if not has_skin:
    mode, why, cube = "none", "no dominant face in %d frames" % a.n, None
elif mode == "global":
    r = subprocess.run([ebc.PY, os.path.join(ebc.OFTV_COLOR, "color_match.py"), "--src-frame", *paths, "--ref-frame", ref_img,
                        "-o", cube, "--strength", str(a.strength), "--hue-band", "40", "60", "--wb"], capture_output=True, text=True)
    log = (r.stdout + r.stderr).strip()
    if r.returncode != 0: raise SystemExit("color_match failed: " + log[-500:])
else:
    # skin qualifier bake (r26). Same statistics as color_match (skin pixels pooled over frames).
    px = np.concatenate([ebc.skin_pixels(f)[0] for f in frames if ebc.skin_pixels(f)[0] is not None])
    _, Lr = ebc.skin_pixels(cv2.imread(ref_img)); rp = ebc.skin_pixels(cv2.imread(ref_img))[0]
    mu_s, sd_s = px.mean(0), px.std(0) + 1e-3; mu_r, sd_r = rp.mean(0).copy(), rp.std(0) + 1e-3
    h = float(np.degrees(np.arctan2(mu_r[2], mu_r[1])) % 360)
    if not 40 <= h <= 60:
        t_ = np.radians(40 if h < 40 or h > 230 else 60); Cr = float(np.hypot(mu_r[1], mu_r[2])); mu_r[1], mu_r[2] = Cr * np.cos(t_), Cr * np.sin(t_)
    sc = np.clip(sd_r / sd_s, 0.7, 1.4); sc[0] = np.clip(sc[0], 0.85, 1.2)
    N = 33; g = np.linspace(0, 1, N); Rg, Gg, Bg = np.meshgrid(g, g, g, indexing="ij"); rgb = np.stack([Rg, Gg, Bg], -1)
    Lt = colour.XYZ_to_Lab(colour.sRGB_to_XYZ(rgb))
    d = (Lt - mu_s) * sc + mu_r - Lt
    dist = ((Lt[..., 1] - mu_s[1]) ** 2 + (Lt[..., 2] - mu_s[2]) ** 2) / (2 * 14.0 ** 2) + (Lt[..., 0] - mu_s[0]) ** 2 / (2 * 35.0 ** 2)
    w = (np.exp(-dist) * 0.85 + 0.15)[..., None] * a.strength
    out = np.clip(colour.XYZ_to_sRGB(colour.Lab_to_XYZ(Lt + w * d)), 0, 1)
    colour.write_LUT(colour.LUT3D(table=out, size=N), cube)
    log = "skin_only qualifier: src skin %s -> ref %s" % (mu_s.round(1).tolist(), mu_r.round(1).tolist())

after_frames = [ebc.apply_cube(f, cube) if cube else f for f in frames]
after = [ebc.skin_stats(f) for f in after_frames]; ast = [ebc.frame_stats(f) for f in after_frames]


def mean_lab(st): v = [s["lab"] for s in st if s]; return np.mean(v, 0) if v else None


mb, ma = mean_lab(before), mean_lab(after)
de_b = [ebc.dE00(s["lab"], ref_lab) for s in before if s]; de_a = [ebc.dE00(s["lab"], ref_lab) for s in after if s]
hue = lambda v: float(np.degrees(np.arctan2(v[2], v[1])) % 360)
casts_b = [f["cast_ab"] for f in fst if "cast_ab" in f]; casts_a = [f["cast_ab"] for f in ast if "cast_ab" in f]
params = {"wb": [round(float(x), 2) for x in (np.mean(casts_a, 0) - np.mean(casts_b, 0))] if casts_a and casts_b else [0.0, 0.0],
          "exposure": round(float(ma[0] - mb[0]), 2) if mb is not None else 0.0,
          "contrast": None, "sat": round(float(np.hypot(ma[1], ma[2]) / max(1e-3, np.hypot(mb[1], mb[2])) - 1), 3) if mb is not None else 0.0,
          "skin_hue": round(hue(ma), 1) if ma is not None else None, "lut": os.path.relpath(cube, T.outdir) if cube else None,
          "strength": a.strength}
m = re.search(r"skin dE00 before ([\d.]+) -> after ([\d.]+)", log)
lum_b = np.mean([f["luma"] for f in fst]); lum_a = np.mean([f["luma"] for f in ast])
gstd = lambda fs: float(np.mean([cv2.cvtColor(ebc.small(f), cv2.COLOR_BGR2GRAY).std() for f in fs]))
params["contrast"] = round(gstd(after_frames) / max(1e-3, gstd(frames)) - 1, 3)
de_a_mean = round(float(np.mean(de_a)), 2) if de_a else None
salvage = "no_skin" if not has_skin else ("ok" if de_a_mean is not None and de_a_mean <= 6 and ma is not None and 35 <= hue(ma) <= 70 else "stylise")
ia, nf = T.norm(True)
vf = ",".join(x for x in [nf, "lut3d=file='%s':interp=tetrahedral" % cube if cube else ""] if x)
K = {"clip": T.clip or T.key, "f": T.f, "raw": [round(T.s, 3), round(T.e, 3)], "ref_frame": os.path.relpath(ref_img, T.outdir),
     "mode": mode, "mode_why": why, "params": params,
     "filter": {"input_args": ia, "vf": vf, "sw_vf": ",".join(x for x in [T.norm(False)[1], vf.split(",")[-1] if cube else ""] if x),
                "order": "normalise -> (stab) -> lut3d -> (look)"},
     "input": T.norm_desc(),
     "measured": {"skin_dE00": de_a_mean, "skin_dE00_before": round(float(np.mean(de_b)), 2) if de_b else None,
                  "skin_dE00_per_frame": de_a, "skin_hue": params["skin_hue"], "skin_hue_before": round(hue(mb), 1) if mb is not None else None,
                  "luma": round(float(lum_a), 4), "luma_before": round(float(lum_b), 4),
                  "cast_ab": [round(float(x), 2) for x in np.mean(casts_a, 0)] if casts_a else None,
                  "clip_hi_pct": round(float(np.mean([f["clip_hi_pct"] for f in ast])), 2),
                  "face_frames": "%d/%d" % (len(has_skin), len(frames)), "color_match_log": log[-400:]},
     "salvage": salvage, "frames": [os.path.relpath(p, T.outdir) for p in paths]}
out = ebc.save_json(T.rel("color", kid + ".json"), K, "color/1")
print(json.dumps({"out": out, "mode": mode, "why": why, "skin_dE00": [K["measured"]["skin_dE00_before"], de_a_mean],
                  "hue": [K["measured"]["skin_hue_before"], params["skin_hue"]], "luma": [round(lum_b, 3), round(lum_a, 3)],
                  "cast": K["measured"]["cast_ab"], "salvage": salvage}))
