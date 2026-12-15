#!/usr/bin/env python3
"""Match a shot to a reference by SKIN (DUCK rule: match via skin tone) and bake a 33^3 .cube.
usage: color_match.py --src-frame shot.png [more.png ...] --ref-frame ref.png -o shot.cube [--strength 0.8]
                      [--hue-band 40 60] [--wb [--wb-max 6]]
Method: Lab mean/std transfer computed on skin pixels (Reinhard on skin), applied to an identity lattice -> .cube.
Apply with ffmpeg lut3d=file=shot.cube:interp=tetrahedral (no flicker: one LUT per shot). Prints skin dE00 before/after.
--src-frame takes several frames of ONE shot (light changes inside a long street take): their skin pixels are pooled.
--hue-band LO HI: when the reference's own skin hue (CIE LCh h) is outside the band, the target is rotated into it
  (keeps L and chroma) - a red reference no longer drags every shot out of the colour gate (35..70).
--wb: after the skin match, neutral pixels (low chroma, not skin) of the result with a cast beyond --wb-max are pulled
  back to it; the shift fades with chroma, so skin (C ~ 15-25) is barely touched."""
import argparse, numpy as np, cv2, colour, sys, os
sys.path.insert(0, os.path.dirname(__file__)); from color_check import skin_pixels, small, skin_mask, face_region
ap = argparse.ArgumentParser(); ap.add_argument("--src-frame", nargs="+"); ap.add_argument("--ref-frame"); ap.add_argument("-o")
ap.add_argument("--strength", type=float, default=0.8); ap.add_argument("--wb", action="store_true")
ap.add_argument("--wb-max", type=float, default=6.0); ap.add_argument("--hue-band", type=float, nargs=2)
a = ap.parse_args()


def skin_px(bgr):
    """face-skin Lab pixels on the colour-check width (color_check.skin_pixels): the same pixels the gate measures.
    No face -> None (never all skin-coloured pixels: walls / wood / sand read as 'skin' and dragged the hue)."""
    return skin_pixels(bgr)


srcs = [small(s) for s in (cv2.imread(p) for p in a.src_frame) if s is not None]; r = small(cv2.imread(a.ref_frame))
got = [skin_px(s) for s in srcs if s is not None]
pix = [p for p, _ in got if p is not None]
ref_px, Lr = skin_px(r)
if not pix or ref_px is None:
    print("no skin: whole-frame match")
    Ps = np.concatenate([L.reshape(-1, 3) for _, L in got]); Pr = Lr.reshape(-1, 3)
else:
    Ps = np.concatenate(pix); Pr = ref_px
mu_s, sd_s = Ps.mean(0), Ps.std(0) + 1e-3; mu_r, sd_r = Pr.mean(0).copy(), Pr.std(0) + 1e-3
hue = lambda v: float(np.degrees(np.arctan2(v[2], v[1])) % 360)
if a.hue_band:
    lo, hi = a.hue_band; h = hue(mu_r)
    if not lo <= h <= hi:
        t = np.radians(lo if (h < lo or h > 180 + (lo + hi) / 2) else hi); C = float(np.hypot(mu_r[1], mu_r[2]))
        mu_r[1], mu_r[2] = C * np.cos(t), C * np.sin(t)
        print(f"reference skin hue {h:.1f} outside {lo:g}..{hi:g}: target rotated to {np.degrees(t):.1f}")
sc = np.clip(sd_r / sd_s, 0.7, 1.4); sc[0] = np.clip(sc[0], 0.85, 1.2)


def xf(L):
    o = (L - mu_s) * sc + mu_r; return L + (o - L) * a.strength


wb = np.zeros(2)
if a.wb:
    T = np.concatenate([xf(L.reshape(-1, 3)) for _, L in got])
    C = np.hypot(T[:, 1], T[:, 2]); n = (C < 12) & (T[:, 0] > 20) & (T[:, 0] < 90)
    if n.mean() > 0.02:
        cast = T[n][:, 1:].mean(0); wb = -(cast - np.clip(cast, -a.wb_max, a.wb_max))
        if np.any(wb):
            print(f"neutral cast {cast.round(2).tolist()} -> shift {wb.round(2).tolist()}")


def full(L):
    o = xf(L)
    if np.any(wb):
        w = np.clip(1 - np.hypot(o[..., 1], o[..., 2]) / 25.0, 0, 1)[..., None]
        o[..., 1:] += w * wb
    return o


N = 33; g = np.linspace(0, 1, N); R, G, B = np.meshgrid(g, g, g, indexing="ij"); rgb = np.stack([R, G, B], -1)
Lt = full(colour.XYZ_to_Lab(colour.sRGB_to_XYZ(rgb)))
out = np.clip(colour.XYZ_to_sRGB(colour.Lab_to_XYZ(Lt)), 0, 1)
colour.write_LUT(colour.LUT3D(table=out, size=N), a.o)
before = colour.delta_E(mu_s, mu_r, method="CIE 2000")
# 'after' is MEASURED: the written cube applied to the same frames, the same skin pixels re-read (it was the Lab model's
# prediction before - it never saw sRGB clipping, the lattice, or what the cube really does to the frame)
lut = colour.read_LUT(a.o)
masks = []
for s_ in srcs:
    f_ = face_region(s_); m_ = skin_mask(s_) & f_ if f_ is not None else None
    masks.append(m_ if m_ is not None and m_.sum() > 300 else None)
app = []
for s_, m_ in zip(srcs, masks):
    if m_ is None and pix:
        continue
    o_ = np.clip(lut.apply(s_[..., ::-1].astype(np.float64) / 255.0), 0, 1)
    Lo = colour.XYZ_to_Lab(colour.sRGB_to_XYZ(o_))
    app.append(Lo[m_] if m_ is not None else Lo.reshape(-1, 3))
after_lab = np.concatenate(app).mean(0) if app else full(Ps).mean(0)
print(f"skin hue before {hue(mu_s):.1f} -> after {hue(after_lab):.1f}")
print(f"skin dE00 before {before:.2f} -> after {colour.delta_E(after_lab, mu_r, method='CIE 2000'):.2f}  lut={a.o}")
