#!/usr/bin/env python3
"""Choose THIS video's look from its profile + style pack and bake it into ONE 3D LUT (2026-11-22, e2e fix "look invisible").

  look_style.py --project P [--force] [--strength 1.0] [--print]
  look_style.py --project P --out <scratch> ...          (test mode: writes <out>/look/...)

Reads  10_analysis/profile.json dial d_look (words: saturated / desaturated / muted / warm / cold / teal / high-key / contrast /
       moody / film), 10_analysis/style_pack.json (palette.main/accent/shadow, palette_source.tint_hue, world, genre).
Writes 30_elements/look/look_preset.json (ONE per video, k_look_6) + look/look_grade.cube (33^3, bt709-gamma RGB in/out).
       look.py puts `lut3d=file=look_grade.cube` into every clip's graph (fast: ffmpeg lut3d, no Python per frame).

What the grade does (all in CIE Lab on the LUT grid; numbers = the "style" chosen below):
  tone      filmic S-curve on L (contrast c) with a soft shoulder: whites roll off to L 97.5 (k_ref_38: no blown whites)
            and a toe that keeps blacks at 0 (no milky lift unless the style says high-key/lift).
  colour    vibrance v: low-chroma colours gain more than already-saturated ones (no neon), C' = C*(1+v*(1-C/70))
  split     shadows pulled toward hue hs by ts Lab units, highlights toward hue hh by th units (teal/orange-lite or
            warm/warm by style). Tint weights are ZERO at black and near white (no coloured blacks/whites).
  PROTECT   skin: Lab hue 25-75 (centre 48) with chroma > 8 gets at most 25 % of vibrance and tint (r26/r67: skin stays
            the reference skin; c_skin and c_look k_look_vis re-measure it after the look).
            shadows (bug C027 2026-11-22: shadow chroma noise 0.29 -> 0.41): vibrance fades to 0 below L 22 and
            the shadow tint fades out below L 8, so chroma noise in dark flat areas is NOT amplified - only offset.
The corridor the critic enforces (c_look k_look_vis): low-pass mean dE00 graded->look 2.0..6.0 (visible, not heavy).
"""
import argparse, hashlib, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
import ebc

ap = argparse.ArgumentParser(); ap.add_argument("--project", required=True); ap.add_argument("--out")
ap.add_argument("--force", action="store_true", help="rebuild the preset even if one exists (changes EVERY clip's look)")
ap.add_argument("--strength", type=float, default=1.0, help="scale of the whole style (critic says too weak/heavy -> 1.3 / 0.7)")
ap.add_argument("--print", action="store_true")
a = ap.parse_args()
P = ebc.ebio.Project(a.project)
OUT = os.path.abspath(a.out) if a.out else P.path("30_elements")
LD = os.path.join(OUT, "look"); os.makedirs(LD, exist_ok=True)
PP = os.path.join(LD, "look_preset.json"); CUBE = os.path.join(LD, "look_grade.cube")


def hexlab(h):
    import colour
    h = h.lstrip("#"); rgb = np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)]) / 255.0
    return colour.XYZ_to_Lab(colour.sRGB_to_XYZ(rgb))


def lab_hue(lab): return float(np.degrees(np.arctan2(lab[2], lab[1])) % 360)


def choose_style():
    """Style per video: d_look words decide the family, the style pack's palette decides the hues."""
    prof = P.load("10_analysis/profile.json", default={}); dials = prof.get("dials", prof)
    dl = str((dials.get("d_look") or {}).get("value", "")).lower()
    sp = P.load("10_analysis/style_pack.json", default={})
    pal = sp.get("palette", {}); src = sp.get("palette_source", {})
    warm_h = float(src.get("tint_hue") or (lab_hue(hexlab(pal["main"])) if pal.get("main") else 60.0))
    acc_h = lab_hue(hexlab(pal["accent"])) if pal.get("accent") else 220.0
    st = {"family": "clean", "contrast": 0.16, "vibrance": 0.12, "shadow_hue": 215.0, "shadow_tint": 2.5,
          "high_hue": warm_h, "high_tint": 2.5, "lift": 0.0, "shoulder": 97.5, "why": []}
    if any(w in dl for w in ("saturated", "vivid", "punchy", "travel")) and "desaturated" not in dl:
        st.update(family="travel_warm", vibrance=0.32, contrast=0.13, shadow_tint=3.5, high_tint=3.0); st["why"].append("d_look says saturated/travel -> vibrance 0.32, contrast 0.13, split 3.5/3.0")
    if any(w in dl for w in ("desaturated", "muted", "faded")):
        st.update(family="muted", vibrance=-0.18, contrast=0.12, lift=2.5); st["why"].append("d_look muted -> vibrance -0.18, lifted blacks")
    if "teal" in dl: st.update(shadow_hue=200.0, shadow_tint=4.0); st["why"].append("d_look teal -> teal shadows")
    if any(w in dl for w in ("warm", "golden")): st["high_tint"] = 3.5; st["why"].append("d_look warm -> warmer highlights")
    if any(w in dl for w in ("cold", "cool")): st.update(high_hue=230.0, high_tint=2.0); st["why"].append("d_look cool -> cool highlights")
    if any(w in dl for w in ("high-key", "high key", "bright", "light")): st.update(lift=2.0, contrast=max(0.08, st["contrast"] - 0.06), shoulder=97.0); st["why"].append("high-key")
    if any(w in dl for w in ("moody", "film", "cinematic")): st.update(contrast=st["contrast"] + 0.05, shadow_tint=st["shadow_tint"] + 1.0); st["why"].append("moody/film")
    # shadow hue from the style pack accent when it is a cool colour (teal..violet), else the classic complementary teal
    if 170 <= acc_h <= 320:
        st["shadow_hue"] = round(0.5 * st["shadow_hue"] + 0.5 * acc_h, 1); st["why"].append("shadow hue pulled toward style accent %s (Lab h %.0f)" % (pal.get("accent"), acc_h))
    st["why"].append("highlight hue = style pack tint_hue %.1f" % warm_h)
    for k in ("contrast", "vibrance", "shadow_tint", "high_tint", "lift"): st[k] = round(st[k] * a.strength, 3)
    st["source"] = {"d_look": dl[:200], "style_pack": sp.get("name"), "world": sp.get("world"), "genre": sp.get("genre"), "strength": a.strength}
    return st


def smooth(x, e0, e1):
    t = np.clip((x - e0) / (e1 - e0), 0, 1); return t * t * (3 - 2 * t)


def grade_lab(Lab, st):
    import colour  # noqa
    L, A, B = Lab[..., 0], Lab[..., 1], Lab[..., 2]
    C = np.hypot(A, B); H = np.degrees(np.arctan2(B, A)) % 360
    # skin protection weight (0..1)
    dh = np.minimum(np.abs(H - 48.0), 360 - np.abs(H - 48.0))
    skin = np.exp(-(dh / 20.0) ** 2) * smooth(C, 6, 12) * smooth(L, 20, 35) * (1 - smooth(L, 88, 96))
    prot = 1 - 0.92 * skin   # round 2: skin dE00 graded->look must stay <= 4.5 (was 0.75)
    # tone: S-curve around L 45 + shoulder + optional lift
    x = L / 100.0; c = st["contrast"]
    s = x + c * np.sin(np.pi * x) * (x - 0.45) * 2.0 * np.where(x < 0.45, smooth(x, 0.0, 0.25), 1.0)   # S around 0.45; toe softened (hair detail)
    sh = st["shoulder"] / 100.0; k = 0.80; q = (1 - sh) / (1 - k) ** 2   # quadratic shoulder: slope 1 at k, 1.0 -> sh, monotonic
    s = np.where(s > k, s - (s - k) ** 2 * q, s)
    s = np.clip(s, 0, 1)
    s = x + (s - x) * (1 - 0.85 * skin)                            # skin keeps most of its lightness (dE00 to graded small)
    Ln = s * 100.0 * (1 - st["lift"] / 100.0) + st["lift"] * (1 - s) ** 3
    # chroma: vibrance, faded out in shadows (protect shadows) and on skin
    shadow_keep = smooth(Ln, 12, 22)
    v = st["vibrance"] * prot * shadow_keep * np.clip(1 - C / 70.0, 0, 1)
    Cn = C * (1 + v)
    # keep chroma proportional to the tone change in the deep shadows (darker -> not more saturated)
    Cn = np.where(Ln < L, Cn * np.clip((Ln + 1) / (L + 1), 0.6, 1.0), Cn)
    An, Bn = Cn * np.cos(np.radians(H)), Cn * np.sin(np.radians(H))
    ws = smooth(Ln, 3, 12) * (1 - smooth(Ln, 30, 58))              # zero at black: no coloured blacks
    wh = smooth(Ln, 55, 82) * (1 - smooth(Ln, 94, 99.5))           # zero at white: no coloured whites
    for w, hue, amt in ((ws, st["shadow_hue"], st["shadow_tint"]), (wh, st["high_hue"], st["high_tint"])):
        An = An + amt * w * prot * np.cos(np.radians(hue)); Bn = Bn + amt * w * prot * np.sin(np.radians(hue))
    return np.stack([Ln, An, Bn], -1)


def bake(st, n=33):
    import colour
    g = np.linspace(0, 1, n)
    R, G_, B = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([R, G_, B], -1).reshape(-1, 3)
    lab = colour.XYZ_to_Lab(colour.sRGB_to_XYZ(rgb))
    out = np.clip(colour.XYZ_to_sRGB(colour.Lab_to_XYZ(grade_lab(lab, st))), 0, 1)
    with open(CUBE + ".tmp", "w") as f:
        f.write("TITLE \"eb-colorist %s\"\nLUT_3D_SIZE %d\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n" % (st["family"], n))
        o = out.reshape(n, n, n, 3)
        for b in range(n):            # .cube order: R fastest, then G, then B
            for gg in range(n):
                for r in range(n): f.write("%.6f %.6f %.6f\n" % tuple(o[r, gg, b]))
    os.replace(CUBE + ".tmp", CUBE)
    return hashlib.sha1(open(CUBE, "rb").read()).hexdigest()[:10]


if os.path.exists(PP) and not a.force:
    pr = json.load(open(PP))
    if pr.get("grade"):
        print("preset exists (%s, family %s) - use --force to rebuild (changes every clip)" % (PP, pr["grade"]["family"])); sys.exit(0)
st = choose_style()
old = json.load(open(PP)) if os.path.exists(PP) else {}
h = bake(st)
PR = {"name": "oftv_%s_v2" % st["family"], "grade": st, "grade_cube": os.path.relpath(CUBE, OUT), "grade_cube_sha": h,
      # kept from v1 (camera look on top of the grade): retouch / face light / sharpen / film
      "sharpen": "cas=strength=0.25:planes=1",        # luma only: sharpening chroma amplified shadow chroma noise (C027)
      "chroma_denoise": "hqdn3d=0:2.5:0:4",           # chroma-only light denoise: phone chroma blotches out, luma texture kept
      "vignette": "vignette=angle=PI/9", "grain": 3, "face_light_gain": 0.0,   # round 2: 0.05 face light alone moved skin dE00 ~2 (gate 4.5) "retouch_strength": 0.3, "bg_blur_sigma": 6,
      "retouch_scale": 0.5,                            # bilateral at half size, merged back at full size (4K speed)
      "denoise": {"light": "hqdn3d=1.5:1.2:3:3", "medium": "hqdn3d=3:2.5:5:5"},
      "replaces": old.get("name")}
ebc.save_json(PP, PR, "look_preset/2")
print(json.dumps({"preset": PP, "cube": CUBE, "sha": h, "style": st}, indent=1 if a.print else None, ensure_ascii=False))
