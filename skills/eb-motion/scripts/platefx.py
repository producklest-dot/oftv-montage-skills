"""platefx - everything that makes a rendered graphic belong to ITS plate (round 2, critic c_fresh "stuck on top").

Default layer for every graphic over a live plate (spec `plate_match: false` turns it off; full-screen inserts skip it):
  1. placement: optional static homography graphic-rect -> quad in the shot (`pos.quad`, "written on the facade")
  2. tracking: per-frame homography from eb-vfx surface.py (point / plane track of the plate) so the graphic sticks to the
     handheld shot (critic measured 24-51 px/s camera motion under every untracked test graphic)
  3. camera move for full-screen pieces (`camera: {push, tilt}`) - map push / tilt
  4. plate match: softness (eb-vfx composite.match_blur_sigma on the plate around the graphic), colour cast + black floor
     (plate's neutral a/b cast 40 %, p1 floor lift), grain (eb-vfx composite.noise_sigma of the plate, fresh per frame),
     light wrap (blurred plate colour bleeding into the graphic's edge band)
  5. person matte cut for behind_model (g = gfx_alpha * (1 - matte), eb-vfx interface), front layers composited after.
All numbers measured once per graphic and written to render.json -> plate_fit.
"""
import json, os, subprocess, sys
import numpy as np, cv2

SURFACE = os.path.expanduser("~/.claude/skills/eb-vfx/scripts/surface.py")


def _vfx_composite():
    """eb-vfx composite.py loaded under its own name with ITS common module (both skills have a common.py)."""
    import importlib.util
    d = os.path.expanduser("~/.claude/skills/eb-vfx/scripts")
    mine = sys.modules.get("common")
    try:
        sp = importlib.util.spec_from_file_location("ebvfx_common", os.path.join(d, "common.py")); vc = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(vc); sys.modules["common"] = vc
        sp = importlib.util.spec_from_file_location("ebvfx_composite", os.path.join(d, "composite.py")); co = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(co)
    finally:
        if mine is not None: sys.modules["common"] = mine
    return co


def decode_span(proxy, s0, dur, fps, size=(480, 270)):
    w, h = size
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-ss", "%.3f" % s0, "-i", proxy, "-t", "%.3f" % dur,
           "-vf", "fps=%d,scale=%d:%d:flags=area" % (fps, w, h), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    b = subprocess.run(cmd, capture_output=True).stdout
    n = len(b) // (w * h * 3)
    return [np.frombuffer(b[i * w * h * 3:(i + 1) * w * h * 3], np.uint8).reshape(h, w, 3) for i in range(n)]


def run_track(clip, s0, dur, mode, pt_or_quad, out_json, matte_dir=None, radius=140, model=None):
    """eb-vfx surface.py (reference-anchored KLT, round 3) on `clip` (the RAW plate when it exists: native fps + 4K detail;
    else the 1080p proxy). pt_or_quad / radius in DESIGN px (1920x1080) -> converted to clip px here. Returns
    {"H": [3x3 clip px, ref -> frame], "fps", "size"} + quality."""
    if not os.path.exists(out_json):
        try:
            import json as _j
            pr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width", "-of", "csv=p=0", clip],
                                capture_output=True, text=True).stdout.strip().split("\n")[0]
            cw = float(pr)
        except Exception:
            cw = 1920.0
        f = cw / 1920.0
        cmd = [sys.executable, SURFACE, clip, "--range", "%.3f" % s0, "%.3f" % (s0 + dur), "--out", out_json, "--mode", mode]
        if mode == "point": cmd += ["--point", "%.1f,%.1f" % (pt_or_quad[0] * f, pt_or_quad[1] * f), "--radius", str(radius * f)]
        else: cmd += ["--quad", ",".join("%.1f" % (v * f) for v in pt_or_quad)]
        if model: cmd += ["--model", model]
        if matte_dir and os.path.isdir(os.path.join(matte_dir, "alpha")): cmd += ["--matte", matte_dir]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode or not os.path.exists(out_json): return None, {"error": (r.stderr or "")[-300:]}
    d = json.load(open(out_json))
    Hs = [np.array(f["H"], np.float64) if f.get("H") is not None else None for f in d["frames"]]
    return {"H": Hs, "fps": d["fps"], "size": d["size"], "t0": d["range"][0]}, d.get("quality", {})


def hue_safe_cast(cast_ab, pack_hexes, max_deg=6.0):
    """Scale the plate's a/b cast so that no saturated pack colour (LCh chroma >= 12) turns by more than max_deg hue
    (critic tolerance 8 deg, decision 2026-11-22: plate match may move luminance / grain / blur freely, hue of pack colours
    at most ~8 deg). Returns (cast, scale)."""
    cast = np.asarray(cast_ab, np.float64)
    if not np.any(np.abs(cast) > 0.05): return cast, 1.0
    worst = 0.0
    for hx in pack_hexes:
        h = hx.lstrip("#"); rgb = np.float32([[[int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)]]]) / 255.0
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[0, 0].astype(np.float64)
        C0 = np.hypot(lab[1], lab[2])
        if C0 < 12: continue
        for sc in (1.0,):
            a2, b2 = lab[1] + cast[0] * sc, lab[2] + cast[1] * sc
            d = abs((np.degrees(np.arctan2(b2, a2) - np.arctan2(lab[2], lab[1])) + 180) % 360 - 180)
            worst = max(worst, d)
    if worst <= max_deg: return cast, 1.0
    k = max_deg / worst
    return cast * k, k


def alpha_bbox(a, thr=0.002, step=8):
    """bbox (x0, y0, x1, y1) of alpha > thr from a strided view (64x fewer pixels than np.nonzero on 4K), padded by one
    stride so no edge pixel is lost. None when empty."""
    sm = a[::step, ::step] > thr
    if not sm.any():
        if not (a > thr).any(): return None
        ys, xs = np.nonzero(a > thr); return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    ys = np.nonzero(sm.any(1))[0]; xs = np.nonzero(sm.any(0))[0]
    H, W = a.shape
    return (max(0, (xs[0] - 1) * step), max(0, (ys[0] - 1) * step), min(W, (xs[-1] + 2) * step), min(H, (ys[-1] + 2) * step))


class PlateFX:
    def __init__(self, W, H, fps, dur, proxy=None, s0=0.0, matte_files=None, track=None, quad_H=None, camera=None,
                 match=True, rect=None, log=print, pack_hexes=()):
        self.W, self.H, self.fps, self.dur = W, H, fps, dur
        self.k = W / 1920.0
        self.matte = matte_files; self.track = track; self.quad_H = quad_H; self.camera = camera
        self.match = match and proxy is not None
        self.fit = {}
        self.small = decode_span(proxy, s0, dur, fps) if (proxy and self.match) else []
        if self.match and self.small:
            CO = _vfx_composite()
            mid = self.small[len(self.small) // 2]
            big = decode_span(proxy, s0 + dur / 2, 1.0 / fps, fps, (1920, 1080))
            big = big[0] if big else cv2.resize(mid, (1920, 1080))
            x0, y0, x1, y1 = [int(v) for v in (rect or [0, 0, 1920, 1080])]
            patch = big[max(0, y0):max(y0 + 8, y1), max(0, x0):max(x0 + 8, x1)]
            g = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
            flat = np.zeros((64, 64, 4), np.uint8); flat[16:48, 16:48] = 255
            self.blur_1080 = float(CO.match_blur_sigma(g, flat))             # softness of the plate around the graphic, px @1080
            ns = CO.noise_sigma(patch); self.grain_1080 = float(np.mean(ns))  # 8-bit units @1080
            lab = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
            chroma = np.hypot(lab[:, 1] - 128, lab[:, 2] - 128)
            neu = lab[chroma < np.percentile(chroma, 40)]
            self.cast = (neu[:, 1:].mean(0) - 128.0) * 0.4                   # 40 % of the plate's neutral colour cast
            self.cast, cast_k = hue_safe_cast(self.cast, pack_hexes)          # pack hue may move <= 6 deg (critic allows 8)
            # black floor from the WHOLE frame (round 3: the zone patch of a white wall gave floor 0.2 -> dark ink turned grey),
            # capped at 0.10 so a re-inked dark line keeps its contrast
            self.floor = np.minimum(np.percentile(big.reshape(-1, 3), 1, axis=0).astype(np.float32) / 255.0, 0.10)
            self.fit = {"blur_px_1080": round(self.blur_1080, 2), "grain_sigma_1080": round(self.grain_1080, 2),
                        "cast_ab": [round(float(v), 2) for v in self.cast], "black_floor": [round(float(v), 3) for v in self.floor],
                        "light_wrap": 0.22, "cast_scaled_for_hue": round(float(cast_k), 3)}

    # ---- geometry
    def _H_at(self, i):
        Ht = np.eye(3)
        if self.quad_H is not None: Ht = self.quad_H @ Ht
        if self.track:
            Hp = self._track_H(i)
            if Hp is not None:
                kc = self.W / float(self.track["size"][0])                    # clip px -> output px
                S = np.diag([kc, kc, 1.0]); Si = np.diag([1 / kc, 1 / kc, 1.0])
                Ht = (S @ Hp @ Si) @ Ht
        if self.camera:
            p = i / max(1, self.fps * self.dur - 1)
            p = p * p * (3 - 2 * p)                                          # smoothstep: slow push, no jerk
            s = 1 + self.camera.get("push", 0.0) * p; tilt = np.radians(self.camera.get("tilt", 0.0) * p)
            cx, cy = self.W / 2, self.H / 2; f = 1.6 * self.W
            P = np.array([[1, 0, 0], [0, np.cos(tilt), 0], [0, np.sin(tilt) / f, 1]])   # pitch about the centre line
            T = np.array([[s, 0, cx - s * cx], [0, s, cy - s * cy], [0, 0, 1]])
            C0 = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1]]); C1 = np.linalg.inv(C0)
            Ht = T @ C1 @ P @ C0 @ Ht
        return None if np.allclose(Ht, np.eye(3)) else Ht

    def _track_H(self, i):
        """track H at output frame i, LINEARLY INTERPOLATED between track frames (round 2 took the nearest 30 fps proxy
        frame -> the graphic stepped every other 60 fps frame = the 1.5 px 'hold tremble')."""
        Hs = self.track["H"]; tf = self.track["fps"]
        x = i / self.fps * tf; j0 = int(np.floor(x)); fr = x - j0
        j0 = max(0, min(len(Hs) - 1, j0)); j1 = min(len(Hs) - 1, j0 + 1)
        a, b = Hs[j0], Hs[j1]
        if a is None: return b
        if b is None or fr < 1e-6: return a
        a = a / a[2, 2]; b = b / b[2, 2]
        return a * (1 - fr) + b * fr

    def _warp(self, prem, Hm):
        if Hm is None or prem is None: return prem
        bb = alpha_bbox(prem[..., 3])
        if bb is None: return prem
        x0, y0, x1, y1 = bb
        c = cv2.perspectiveTransform(np.float32([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]]), Hm)[0]
        X0, Y0 = int(max(0, np.floor(c[:, 0].min()) - 2)), int(max(0, np.floor(c[:, 1].min()) - 2))
        X1, Y1 = int(min(self.W, np.ceil(c[:, 0].max()) + 2)), int(min(self.H, np.ceil(c[:, 1].max()) + 2))
        out = np.zeros_like(prem)
        if X1 <= X0 or Y1 <= Y0: return out
        T = np.array([[1, 0, -X0], [0, 1, -Y0], [0, 0, 1]], np.float64) @ Hm @ np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1]], np.float64)
        out[Y0:Y1, X0:X1] = cv2.warpPerspective(np.ascontiguousarray(prem[y0:y1, x0:x1]), T, (X1 - X0, Y1 - Y0), flags=cv2.INTER_LINEAR)
        return out

    # ---- look
    def _match(self, prem, i):
        if not self.match or not self.small: return prem
        bb = alpha_bbox(prem[..., 3])
        if bb is None: return prem
        pad = int(12 * self.k)
        x0, x1 = max(0, bb[0] - pad), min(self.W, bb[2] + pad); y0, y1 = max(0, bb[1] - pad), min(self.H, bb[3] + pad)
        reg = prem[y0:y1, x0:x1].copy()
        if self.blur_1080 > 0.45:
            reg = cv2.GaussianBlur(reg, (0, 0), self.blur_1080 * self.k * 0.85)
        ra = reg[..., 3:4]
        rgb = np.divide(reg[..., :3], ra, out=np.zeros_like(reg[..., :3]), where=ra > 1e-4)
        # colour cast + black floor (in sRGB-ish space; small, so linear approximations are fine)
        if np.any(np.abs(self.cast) > 0.3):
            lab = cv2.cvtColor(np.clip(rgb, 0, 1).astype(np.float32), cv2.COLOR_RGB2LAB)
            lab[..., 1:] += self.cast            # float LAB a/b use the same units as 8-bit a/b - 128
            rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
        rgb = self.floor + rgb * (1 - self.floor)
        # light wrap: plate colour (heavily blurred) bleeds into the edge band of the graphic
        sm = self.small[min(i, len(self.small) - 1)]
        pl = cv2.resize(cv2.GaussianBlur(sm, (0, 0), 6), (self.W, self.H), interpolation=cv2.INTER_LINEAR)[y0:y1, x0:x1].astype(np.float32) / 255.0
        ai = ra[..., 0]
        inner = cv2.GaussianBlur(ai, (0, 0), 6 * self.k)
        band = np.clip(ai - inner, 0, 1)[..., None] * 2.0
        rgb = rgb * (1 - band * 0.22) + pl * band * 0.22
        # grain: luma-weighted gaussian noise, new every frame (seeded -> deterministic re-renders)
        if self.grain_1080 > 0.4:
            rng = np.random.default_rng(1000 + i)
            h, w = rgb.shape[:2]
            n = rng.normal(0, self.grain_1080 / 255.0, (max(1, int(h / self.k)), max(1, int(w / self.k)), 1)).astype(np.float32)
            n = cv2.resize(n, (w, h), interpolation=cv2.INTER_LINEAR)[..., None] if n.shape[0] > 1 else n
            rgb = rgb + n * 1.1
        reg[..., :3] = np.clip(rgb, 0, 1) * ra
        prem[y0:y1, x0:x1] = reg
        return prem

    def __call__(self, i, behind, front=None):
        Hm = self._H_at(i)
        b = self._match(self._warp(behind, Hm), i)
        if self.matte:
            bb = alpha_bbox(b[..., 3])
            if bb is not None:                       # resize only the matte crop under the graphic (not a full 4K matte per frame)
                m = cv2.imread(self.matte[min(i, len(self.matte) - 1)], cv2.IMREAD_GRAYSCALE)
                mh, mw = m.shape; fx_, fy_ = mw / float(self.W), mh / float(self.H)
                X0, Y0, X1, Y1 = bb
                mx0, my0 = int(np.floor(X0 * fx_)), int(np.floor(Y0 * fy_)); mx1, my1 = int(np.ceil(X1 * fx_)) + 1, int(np.ceil(Y1 * fy_)) + 1
                mx1, my1 = min(mw, mx1), min(mh, my1)
                crop = m[my0:my1, mx0:mx1].astype(np.float32) / 255.0
                # map output px (X0..X1) onto the crop with sub-pixel accuracy (same sampling as a full bilinear resize)
                M = np.float32([[fx_, 0, (X0 + 0.5) * fx_ - 0.5 - mx0], [0, fy_, (Y0 + 0.5) * fy_ - 0.5 - my0]])
                mm = cv2.warpAffine(crop, M, (X1 - X0, Y1 - Y0), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
                b[Y0:Y1, X0:X1] *= (1 - mm)[..., None]
        if front is not None:
            f = self._match(self._warp(front, Hm), i)
            bb = alpha_bbox(f[..., 3])
            if bb is not None:
                X0, Y0, X1, Y1 = bb; fr = f[Y0:Y1, X0:X1]
                b[Y0:Y1, X0:X1] = fr + b[Y0:Y1, X0:X1] * (1 - fr[..., 3:4])
        return b

    full = True    # gfxkit: call with (i, behind, front)
