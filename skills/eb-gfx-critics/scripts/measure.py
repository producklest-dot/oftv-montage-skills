#!/usr/bin/env python3
"""measure.py - pixel measurements of every rendered graphic (the automatic half of c_motion / c_stylec / c_accent).

Per G##, decoding render.mov (straight alpha) at 960x540 for every frame:
  entry / exit (frames, hard pop, travel, max speed, motion blur ratio, jerk, overshoot), hold jitter (phase correlation),
  flicker (alpha-mass + luma residuals, single-frame dropouts), roll frames (counters), readable time;
at the hold-mid frame at 1920x1080: rendered colours (flat pixels, k-means in Lab vs the style pack), plates (alpha
coverage of each OCR text box), scrim (semi-transparent darkening), OCR lines over grey and over the real plate,
text contrast vs plate (WCAG ratio), OCR at 480p.
Writes <out>/40_checks/gfx_measure/G##.json (cached by render.json hash + this file's VERSION).

  python measure.py <project> | --renders DIR [--specs DIR] --style FILE --project P [--out DIR] [--only G01,G02] [--force]
"""
import argparse, json, os, sys, time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
sys.path.insert(0, os.path.expanduser("~/.claude/skills/eb-motion/scripts"))
import legibility as LG  # noqa: E402  ONE contrast definition shared with the maker (eb-motion readability guard)

VERSION = "m9"
AW, AH = 960, 540          # analysis size for per-frame curves (4K / 4)
TW, TH = 480, 270          # phase-correlation size
cv2.setNumThreads(2)


def to1080(px_at_aw):      # analysis px -> 1080p px
    return px_at_aw * 1920.0 / AW


def sharpness(a):
    """Edge sharpness of an alpha matte: sum|g|^2 / sum|g| (motion blur spreads edges -> lower)."""
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3); gy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    g = np.sqrt(gx * gx + gy * gy); s = g.sum()
    amp = float(np.percentile(a[a > 0.01], 99)) if (a > 0.01).sum() > 20 else 0.0
    return float((g * g).sum() / s) / amp if s > 1e-6 and amp > 0.05 else 0.0


def curves(g):
    pr = C.probe(g.mov)
    fps = pr["fps"] or g.render.get("fps") or 60
    win = np.outer(np.hanning(TH), np.hanning(TW)).astype(np.float32)
    rows, prev_t, thumbs = [], None, []
    for i, f in enumerate(C.frames(g.mov, AW, AH, "rgba")):
        a = f[..., 3].astype(np.float32) / 255.0
        m = float(a.mean())
        row = {"i": i, "mass": m, "area": float((a > 0.5).mean())}
        if m > 1e-5:
            ys, xs = np.nonzero(a > 0.1)
            if len(xs):
                w = a[ys, xs]; row["cx"] = float((xs * w).sum() / w.sum()); row["cy"] = float((ys * w).sum() / w.sum())
                row["bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
            row["sharp"] = sharpness(a)
            rgb = f[..., :3].astype(np.float32)
            lum = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2])
            row["luma"] = float((lum * a).sum() / max(1e-6, a.sum()))
        t = cv2.resize(a, (TW, TH), interpolation=cv2.INTER_AREA)
        if prev_t is not None and m > 1e-4 and prev_t.sum() > 1:
            (dx, dy), resp = cv2.phaseCorrelate(prev_t, t, win)
            row["dx"], row["dy"], row["resp"] = float(dx) * 1920 / TW, float(dy) * 1920 / TW, float(resp)
        row["diff"] = float(np.abs(t - prev_t).mean()) if prev_t is not None else 0.0
        prev_t = t; rows.append(row)
    return rows, fps


def analyse(rows, fps, g, style):
    n = len(rows); mass = np.array([r["mass"] for r in rows])
    out = {"frames": n, "fps": fps, "dur": round(n / fps, 3)}
    if n == 0 or mass.max() <= 1e-5:
        out["empty"] = True; return out
    mx = mass.max(); vis = np.nonzero(mass > 0.02 * mx)[0]
    fv, lv = int(vis[0]), int(vis[-1])
    T = g.render.get("timing") or {}
    h0, h1 = T.get("hold", [fv / fps, lv / fps])
    hi0, hi1 = max(fv, int(round(h0 * fps))), min(lv, int(round(h1 * fps)) - 1)
    if hi1 <= hi0: hi0, hi1 = fv + (lv - fv) // 3, fv + 2 * (lv - fv) // 3
    hold_mass = float(np.median(mass[hi0:hi1 + 1]))
    out.update(first_vis=fv, last_vis=lv, visible_s=round((lv - fv + 1) / fps, 3), hold_frames=[hi0, hi1], hold_mass=hold_mass)

    # ---- entry: first plateau of the alpha mass after the first visible frame
    rel = mass / max(hold_mass, 1e-6)
    in_end = fv
    for i in range(fv + 1, min(hi1, n - 3)):
        if rel[i] >= 0.25 and all(abs(rel[j + 1] - rel[j]) < 0.01 for j in range(i, i + 3)):
            in_end = i; break
    else:
        in_end = hi0
    first_plateau = rel[in_end] if in_end < n else 1.0
    pop = rel[fv] / max(first_plateau, 1e-6)
    sp = [np.hypot(rows[i].get("dx", 0), rows[i].get("dy", 0)) for i in range(fv + 1, in_end + 1)]
    resp = [rows[i].get("resp", 0) for i in range(fv + 1, in_end + 1)]
    cxs = [(rows[i].get("cx"), rows[i].get("cy")) for i in range(fv, in_end + 1) if rows[i].get("cx") is not None]
    travel = to1080(float(np.hypot(cxs[-1][0] - cxs[0][0], cxs[-1][1] - cxs[0][1]))) if len(cxs) >= 2 else 0.0
    b0, b1 = rows[fv].get("bbox"), rows[in_end].get("bbox")
    scale = 1.0
    if b0 and b1:
        d0 = np.hypot(b0[2] - b0[0], b0[3] - b0[1]); d1 = np.hypot(b1[2] - b1[0], b1[3] - b1[1]); scale = float(d0 / max(d1, 1))
    hold_sharp = float(np.median([rows[i].get("sharp", 0) for i in range(hi0, hi1 + 1)]))
    shutter = float((style.get("motion") or {}).get("shutter_deg", 180))
    blur = None
    fast = [(s, i) for s, i, r in zip(sp, range(fv + 1, in_end + 1), resp) if r >= 0.15 and s * shutter / 360 >= 3.0]
    if fast:
        s, i = max(fast)
        blur = {"frame": i, "speed_px_f": round(s, 1), "expected_blur_px": round(s * shutter / 360, 1),
                "sharp_ratio": round(rows[i].get("sharp", 0) / max(hold_sharp, 1e-6), 3)}
    # jerk: acceleration spikes and direction reversals of the main body during entry
    acc = np.diff(sp) if len(sp) > 2 else np.array([0.0])
    rev = 0
    vx = [rows[i].get("dx", 0) for i in range(fv + 1, in_end + 1)]
    vy = [rows[i].get("dy", 0) for i in range(fv + 1, in_end + 1)]
    main = np.array(vx) if np.abs(vx).sum() >= np.abs(vy).sum() else np.array(vy)
    big = main[np.abs(main) > 0.5]
    if len(big) > 1: rev = int((np.sign(big[1:]) != np.sign(big[:-1])).sum())
    out["entry"] = {"frames": int(in_end - fv + 1), "s": round((in_end - fv + 1) / fps, 3), "end_frame": int(in_end),
                    "pop_ratio": round(float(pop), 3), "travel_px": round(travel, 1), "scale_from": round(scale, 3),
                    "fade_frames": int(sum(1 for i in range(fv, in_end + 1) if 0.05 < rel[i] < 0.95 * first_plateau)),
                    "max_speed_px_f": round(max(sp) if sp else 0.0, 1), "reversals": rev,
                    "max_acc_jump": round(float(np.abs(acc).max()) if len(acc) else 0.0, 1),
                    "median_speed": round(float(np.median(sp)) if sp else 0.0, 1), "blur": blur, "hold_sharp": round(hold_sharp, 4)}
    # ---- exit
    out_start = lv
    for i in range(lv - 1, max(hi0, fv), -1):
        if rel[i] >= 0.9 and all(abs(rel[j] - rel[j - 1]) < 0.01 for j in range(i, max(i - 3, fv), -1)):
            out_start = i; break
    lastp = rel[lv] / max(rel[out_start], 1e-6)
    out["exit"] = {"frames": int(lv - out_start + 1), "s": round((lv - out_start + 1) / fps, 3), "start_frame": int(out_start),
                   "cut_ratio": round(float(lastp), 3), "ends_at_render_end": bool(lv >= n - 1 and rel[n - 1] > 0.5)}
    # ---- hold: jitter + flicker
    # steady frames only: a second element entering inside the hold (stacked card, reaction tag) is not a tremble
    steady = []
    for i in range(hi0 + 1, hi1 + 1):
        # no mass change within +-3 frames and no settle move (> 2 px/frame) within +-12 frames (a landing overshoot is not a tremble)
        if all(abs(mass[j] - mass[j - 1]) <= 0.004 * max(mass[j], 1e-6) for j in range(max(hi0 + 1, i - 3), min(hi1, i + 3) + 1)) and \
           all(np.hypot(rows[j].get("dx", 0), rows[j].get("dy", 0)) <= 2.0 for j in range(max(hi0 + 1, i - 12), min(hi1, i + 12) + 1)): steady.append(i)
    hs = [rows[i] for i in steady]
    rs = [r.get("resp", 0) for r in hs]
    jit = None
    if g.recipe in ("confetti-burst",):
        jit = {"resp_median": round(float(np.median(rs)) if rs else 0, 3), "na": "particles move by design (sway/drift) - agent looks"}
    elif len(hs) >= 9 and np.median(rs) >= 0.3:
        x = np.cumsum([r.get("dx", 0) for r in hs]); y = np.cumsum([r.get("dy", 0) for r in hs])
        jit_note = "%d steady of %d hold frames" % (len(hs), hi1 - hi0)
        if len(x) >= 9:
            k = 9; ker = np.ones(k) / k
            xs = np.convolve(np.pad(x, k // 2, mode="edge"), ker, "valid"); ys = np.convolve(np.pad(y, k // 2, mode="edge"), ker, "valid")
            dev = np.hypot(x - xs, y - ys)
            step = np.hypot(np.diff(x - xs), np.diff(y - ys))
            jit = {"resp_median": round(float(np.median(rs)), 3), "dev_max_px": round(float(dev.max()), 2),
                   "dev_p95_px": round(float(np.percentile(dev, 95)), 2), "step_max_px": round(float(step.max()), 2),
                   "drift_px_s": round(float(np.hypot(x[-1] - x[0], y[-1] - y[0]) / max(1e-6, len(x) / fps)), 1), "frames": jit_note}
    if jit is None:
        jit = {"resp_median": round(float(np.median(rs)) if rs else 0, 3), "na": "internal animation or < 9 steady hold frames (phase correlation < 0.3)"}
    out["hold_jitter"] = jit
    hm = np.array([r["mass"] for r in rows[hi0:hi1 + 1]]); hy = np.array([r.get("luma", 0) for r in rows[hi0:hi1 + 1]])
    fl = {"frames": len(hm)}
    if len(hm) >= 7:
        def resid(v):
            med = np.array([np.median(v[max(0, i - 3):i + 4]) for i in range(len(v))])
            return (v - med) / np.maximum(np.abs(med), 1e-6)
        rm, ry = resid(hm), resid(hy)
        alt = lambda r, thr: int(sum(1 for i in range(1, len(r) - 1) if abs(r[i]) > thr and r[i] * r[i - 1] < 0 and r[i] * r[i + 1] < 0))
        drop = [int(hi0 + i) for i in range(1, len(hm) - 1) if hm[i] < 0.8 * min(hm[i - 1], hm[i + 1]) or hm[i] > 1.25 * max(hm[i - 1], hm[i + 1])]
        fl.update(mass_alt_frames=alt(rm, 0.04), luma_alt_frames=alt(ry, 0.04), dropouts=drop[:20],
                  mass_resid_p99=round(float(np.percentile(np.abs(rm), 99)), 4), luma_resid_p99=round(float(np.percentile(np.abs(ry), 99)), 4))
    out["flicker"] = fl
    # ---- roll (counters): longest run of consecutive changing frames inside the life
    ch = [r["diff"] > 0.0015 for r in rows]
    best = run = 0; best_end = 0
    for i in range(fv + 1, lv + 1):
        run = run + 1 if ch[i] else 0
        if run > best: best, best_end = run, i
    out["change_run"] = {"frames": best, "end": best_end}
    cues = {c.get("type"): c.get("t") for c in g.render.get("sfx_cues", [])}
    if "mech_roll" in cues:
        a0 = int(cues["mech_roll"] * fps); a1 = int((cues.get("hit_soft", cues["mech_roll"] + 0.5)) * fps)
        seg = ch[a0:a1 + 1]
        out["roll"] = {"window": [a0, a1], "frames": len(seg), "changing": int(sum(seg))}
    # readable time = from end of entry to start of exit
    out["readable_s"] = round(max(0, out_start - in_end) / fps, 3)
    out["hold_mid_frame"] = int((hi0 + hi1) // 2)
    return out


# ---------------------------------------------------------------- hold-frame (1920x1080) checks
def flat_colours(rgba, pack):
    from sklearn.cluster import KMeans
    a = rgba[..., 3]; rgb = rgba[..., :3].astype(np.float32)
    sd = np.zeros(a.shape, np.float32)
    for c in range(3):
        m = cv2.blur(rgb[..., c], (5, 5)); m2 = cv2.blur(rgb[..., c] ** 2, (5, 5)); sd = np.maximum(sd, np.sqrt(np.maximum(0, m2 - m * m)))
    sel = (a > 242) & (sd < 6.0)
    npx = int(sel.sum())
    res = {"flat_px": npx, "clusters": [], "off_palette": []}
    if npx < 200: return res
    px = rgb[sel]
    if len(px) > 60000: px = px[np.random.default_rng(0).choice(len(px), 60000, replace=False)]
    lab = C.rgb2lab(px)
    k = min(6, max(1, len(np.unique((px // 8).astype(int), axis=0))))
    km = KMeans(n_clusters=k, n_init=3, random_state=0).fit(lab)
    names = {k_: v for k_, v in (pack.get("palette") or {}).items() if isinstance(v, str) and v.startswith("#")}
    plab = {k_: C.rgb2lab(C.hex2rgb(v)[None])[0] for k_, v in names.items()}
    for ci in range(k):
        w = float((km.labels_ == ci).mean())
        if w < 0.03: continue
        c = km.cluster_centers_[ci]
        des = {k_: float(C.de2000(c, v)) for k_, v in plab.items()}
        near = min(des, key=des.get) if des else None
        # decision 2026-11-22 (maker vs critic): plate matching may move luminance / grain / blur freely; the HUE of a pack
        # colour may move at most 8 deg. A cluster matches a pack colour when dE00 <= 10, or (both chromatic, LCh chroma >= 8)
        # hue within 8 deg and chroma within 45 %, or (both near-neutral, chroma < 8) any lightness.
        hue_ok = None
        cc = float(np.hypot(c[1], c[2])); ch = float(np.degrees(np.arctan2(c[2], c[1])) % 360)
        for k_, v in sorted(plab.items(), key=lambda kv: des[kv[0]]):
            vc = float(np.hypot(v[1], v[2])); vh = float(np.degrees(np.arctan2(v[2], v[1])) % 360)
            dh = abs((ch - vh + 180) % 360 - 180)
            if (cc >= 8 and vc >= 8 and dh <= 8 and abs(cc - vc) <= 0.45 * max(vc, cc)) or (cc < 8 and vc < 8):
                hue_ok = (k_, round(dh, 1)); break
        rgbc = cv2.cvtColor(np.array([[c]], np.float32), cv2.COLOR_Lab2RGB)[0, 0] * 255
        row = {"hex": "#%02x%02x%02x" % tuple(int(np.clip(v, 0, 255)) for v in rgbc), "w": round(w, 3), "nearest": near,
               "dE00": round(des.get(near, 99), 1) if near else None, "hue_match": hue_ok}
        res["clusters"].append(row)
        if (near is None or des[near] > 10) and hue_ok is None: res["off_palette"].append(row)
    # distinct = clusters not within dE 6 of each other
    cl = res["clusters"]; dist = []
    for r in cl:
        lab_r = C.rgb2lab(C.hex2rgb(r["hex"])[None])[0]
        if all(C.de2000(lab_r, C.rgb2lab(C.hex2rgb(d["hex"])[None])[0]) > 6 for d in dist): dist.append(r)
    res["distinct"] = len(dist)
    return res


def ocr(img_rgb, scale_to=None):
    sys.path.insert(0, C.EDITOR_TOOLS)
    import ebvision as vision   # shared Apple Vision helper (CONTRACTS v2)
    im = img_rgb
    if scale_to:
        im = cv2.resize(img_rgb, scale_to, interpolation=cv2.INTER_AREA)
        im = cv2.resize(im, (img_rgb.shape[1], img_rgb.shape[0]), interpolation=cv2.INTER_CUBIC)
    d = vision.detect(cv2.cvtColor(im, cv2.COLOR_RGB2BGR), ocr=True, faces=False, people=False, hands=False, salient=False)
    return [x for x in d.get("text", []) if x["c"] >= 0.3]


def wcag(l1, l2):
    def lin(c):
        c = c / 255.0; return np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    def L(rgb):
        r, g, b = lin(np.asarray(rgb, np.float64)); return 0.2126 * r + 0.7152 * g + 0.0722 * b
    a, b = L(l1), L(l2); hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def alpha_ocr_images(rgba):
    """The graphic's OWN layer for OCR (decision 2026-11-22: spelling is read from the rendered RGBA, never from the
    composite - plate signs are not graphics text). Two renders: over mid grey, and over the luminance opposite of the ink."""
    a = rgba[..., 3:4].astype(np.float32) / 255.0; rgb = rgba[..., :3].astype(np.float32)
    grey = (rgb * a + 128 * (1 - a)).astype(np.uint8)
    core = a[..., 0] > 0.85
    inkL = float((0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2])[core].mean()) if core.sum() > 50 else 128
    bgv = 0 if inkL > 128 else 255
    opp = (rgb * a + bgv * (1 - a)).astype(np.uint8)
    return grey, opp


def merge_lines(*lists):
    out = []
    for L in lists:
        for x in L:
            if not any(abs(x["b"][0] - y["b"][0]) < 12 and abs(x["b"][1] - y["b"][1]) < 12 for y in out): out.append(x)
    return out


def hold_checks(g, M, pack):
    fi = M["hold_mid_frame"]
    rgba = C.grab(g.mov, 0, 1920, 1080, fmt="rgba", tonemap=False, frame_index=fi)
    a = rgba[..., 3].astype(np.float32) / 255.0
    res = {"frame": fi, "t": round(fi / M["fps"], 3)}
    res["colours"] = flat_colours(rgba, pack)
    grey, opp = alpha_ocr_images(rgba)
    lines = merge_lines(ocr(grey), ocr(opp))
    res["ocr_grey"] = [{"t": x["t"], "c": x["c"], "b": x["b"]} for x in lines]          # graphic's own layer (spelling source)
    l480 = merge_lines(ocr(grey, (854, 480)), ocr(opp, (854, 480)))
    res["ocr_alpha_480"] = [{"t": x["t"], "c": x["c"], "b": x["b"]} for x in l480]
    plates = []
    for x in lines:
        x0, y0, x1, y1 = x["b"]; h = y1 - y0; w = x1 - x0
        X0, Y0, X1, Y1 = int(max(0, x0 - 0.05 * w)), int(max(0, y0 - 0.2 * h)), int(min(1920, x1 + 0.05 * w)), int(min(1080, y1 + 0.2 * h))
        box = a[Y0:Y1, X0:X1]
        if box.size == 0: continue
        cov = float((box > 0.6).mean())
        sub = rgba[Y0:Y1, X0:X1, :3].astype(np.float32); inside = box > 0.6
        tex = float(sub[inside].std(axis=0).mean()) if inside.sum() > 50 else 0.0
        plates.append({"text": x["t"], "cov": round(cov, 3), "fill_std": round(tex, 1), "box": [X0, Y0, X1, Y1]})
    res["text_boxes"] = plates
    semi = (a > 0.12) & (a < 0.55)
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0); gy = cv2.Sobel(a, cv2.CV_32F, 0, 1)
    smooth = semi & (np.hypot(gx, gy) < 0.02)
    sc = {"share": round(float(smooth.mean()), 4)}
    if smooth.sum() > 500:
        ys, xs = np.nonzero(smooth); bb = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
        # a PLATE has a hard border; a feathered local shade does not: share of the region's outline where alpha drops
        # from >= 0.3 to < 0.05 within 3 px
        reg = (a > 0.12).astype(np.uint8); edge = reg - cv2.erode(reg, np.ones((3, 3), np.uint8))
        out3 = cv2.dilate(reg, np.ones((7, 7), np.uint8)) - reg
        hard = float(((cv2.dilate((a < 0.05).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0) & (edge > 0) & (a >= 0.3)).sum()) / max(1, int(edge.sum()))
        sc.update(bbox=bb, fill=round(float(smooth.sum()) / max(1, (bb[2] - bb[0]) * (bb[3] - bb[1])), 3),
                  alpha_median=round(float(np.median(a[smooth])), 3), hard_edge=round(hard, 3))
    res["scrim"] = sc
    # brand / handle (DUCK hard rule 2026-11-22): '@' in the graphic's own text; a non-text blob next to the brand word
    brand = {"at_sign": [x["t"] for x in lines if "@" in x["t"]], "mark_next_to_brand": []}
    for x in lines:
        if "onlyfans" not in x["t"].lower().replace(" ", ""): continue
        x0, y0, x1, y1 = [int(v) for v in x["b"]]; h = max(8, y1 - y0)
        for X0, X1 in ((max(0, x0 - 2 * h), max(0, x0 - 4)), (min(1920, x1 + 4), min(1920, x1 + 2 * h))):
            blob = a[max(0, y0 - h // 3):min(1080, y1 + h // 3), X0:X1] > 0.7
            if blob.size and blob.mean() > 0.12:
                n_, lab, st, _ = cv2.connectedComponentsWithStats(blob.astype(np.uint8))
                big = [s_ for s_ in st[1:] if s_[4] > 0.08 * h * h]
                if big: brand["mark_next_to_brand"].append({"side": "left" if X1 <= x0 else "right", "fill": round(float(blob.mean()), 2)})
    res["brand"] = brand
    # over the real plate: contrast of the graphic's own lines on the COMPOSITE over >= 5 hold frames (legibility.py)
    if g.plate:
        vid, s0, kind = g.plate
        plate = C.grab(vid, s0 + fi / M["fps"], 1920, 1080, fmt="rgb24")
        if plate is not None:
            comp = (rgba[..., :3].astype(np.float32) * a[..., None] + plate.astype(np.float32) * (1 - a[..., None])).astype(np.uint8)
            res["plate"] = {"video": vid, "t": round(s0 + fi / M["fps"], 3), "kind": kind}
            res["ocr_plate"] = [{"t": x["t"], "c": x["c"], "b": x["b"]} for x in ocr(comp)]      # evidence only (not spelling)
            h0, h1 = M["hold_frames"]
            idx = sorted(set([int(v) for v in np.linspace(h0, h1, 5)] + [fi]))
            per = {i_: [] for i_ in range(len(lines))}
            # round 2 (maker vs critic contrast dispute): measure on the RENDERED composite at final resolution = the FINAL
            # itself (graded + look + graphic), when the FINAL is newer than this graphic; else composite over the plate
            fin = os.path.join(S_ROOT[0], "50_build", "FINAL.mp4") if S_ROOT and S_ROOT[0] else None
            use_final = bool(fin and getattr(g, "tl0", None) is not None and os.path.exists(fin) and os.path.getmtime(fin) > os.path.getmtime(g.mov))
            res["contrast_on"] = "FINAL composite @%.2fs" % g.tl0 if use_final else "graphic over %s plate" % kind
            for fidx in idx:
                gf = rgba if fidx == fi else C.grab(g.mov, 0, 1920, 1080, fmt="rgba", tonemap=False, frame_index=int(fidx))
                pl = C.grab(fin, g.tl0 + fidx / M["fps"], 1920, 1080, fmt="rgb24", tonemap=False) if use_final else (plate if fidx == fi else C.grab(vid, s0 + fidx / M["fps"], 1920, 1080, fmt="rgb24"))
                if gf is None or pl is None: continue
                af = gf[..., 3:4].astype(np.float32) / 255.0; rgbf = gf[..., :3].astype(np.float32) / 255.0
                cf = pl.astype(np.float32) / 255.0 if use_final else rgbf * af + pl.astype(np.float32) / 255.0 * (1 - af)
                for li, x in enumerate(lines):
                    x0, y0, x1, y1 = [int(v) for v in x["b"]]
                    if x1 - x0 < 4 or y1 - y0 < 4: continue
                    rs_ = [(glyph_contrast_coded if use_final else LG.glyph_contrast)(cf, ink, (y1 - y0) * 0.9) for ink in LG.ink_candidates(rgbf, af[..., 0], (x0, y0, x1, y1))]
                    rs_ = [r_ for r_ in rs_ if r_]
                    if rs_: per[li].append(max(r_["ratio"] for r_ in rs_))
            con = []
            for li, x in enumerate(lines):
                if not per[li]: continue
                hpx = x["b"][3] - x["b"][1]; cap = hpx * 0.72
                con.append({"text": x["t"], "ratio": round(float(np.percentile(per[li], 10)), 2), "ratio_min": round(min(per[li]), 2),
                            "frames": len(per[li]), "h_px": round(hpx, 1), "limit": LG.limit_for(cap)})
            res["contrast"] = con
    return res


def plate_checks(g, M):
    """Does the graphic belong to the plate? camera motion under a static overlay, grain match, plate luma; hearts vs her face."""
    if not g.plate: return {"na": "no plate"}
    vid, s0, kind = g.plate; fps = M["fps"]; out = {}
    fv, lv = M["first_vis"], M["last_vis"]
    # camera motion of the plate over the life of the graphic (30 fps, 480x270 grey, phase correlation)
    win = np.outer(np.hanning(TH), np.hanning(TW)).astype(np.float32)
    prev, path, shifts = None, 0.0, []
    for f in C.frames(vid, TW, TH, "gray", start=s0 + fv / fps, dur=(lv - fv + 1) / fps, fps=30, vf_pre=C.plate_vf(vid)):
        f = f.astype(np.float32)
        if prev is not None:
            (dx, dy), r = cv2.phaseCorrelate(prev, f, win)
            if r > 0.05:
                d = np.hypot(dx, dy) * 1920 / TW; path += d; shifts.append(d)
        prev = f
    dur = max(1e-3, (lv - fv + 1) / fps)
    j = M.get("hold_jitter") or {}
    out["camera"] = {"path_px": round(path, 1), "px_per_s": round(path / dur, 1), "p95_step_px": round(float(np.percentile(shifts, 95)), 2) if shifts else 0.0,
                     "graphic_drift_px_s": j.get("drift_px_s"), "tracked": bool((g.spec.get("needs") or {}).get("track"))}
    # grain: plate noise vs noise on the graphic's flat fill at the hold frame
    fi = M["hold_mid_frame"]
    rgba = C.grab(g.mov, 0, 1920, 1080, fmt="rgba", tonemap=False, frame_index=fi)
    plate = C.grab(vid, s0 + fi / fps, 1920, 1080, fmt="rgb24")
    if plate is not None and rgba is not None:
        a = rgba[..., 3].astype(np.float32) / 255.0
        comp = rgba[..., :3].astype(np.float32) * a[..., None] + plate.astype(np.float32) * (1 - a[..., None])
        def hp(img):
            y = 0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]
            b = cv2.GaussianBlur(y, (0, 0), 1.5); loc = cv2.blur(np.abs(y - cv2.GaussianBlur(y, (0, 0), 6)), (15, 15))
            return y - b, loc
        hpp, locp = hp(plate.astype(np.float32)); hpc, _ = hp(comp)
        flat_p = (a < 0.02) & (locp < np.percentile(locp, 20))
        flat_g = (a > 0.97) & (cv2.blur(np.abs(hpc), (9, 9)) < 4)
        out["grain"] = {"plate_sigma": round(float(hpp[flat_p].std()), 2) if flat_p.sum() > 500 else None,
                        "graphic_sigma": round(float(hpc[flat_g].std()), 2) if flat_g.sum() > 500 else None,
                        "graphic_flat_px": int(flat_g.sum())}
        out["plate_luma"] = round(float((0.2126 * plate[..., 0] + 0.7152 * plate[..., 1] + 0.0722 * plate[..., 2]).mean() / 255), 3)
        # glow / text over her face (any recipe) + hearts placement
        sys.path.insert(0, C.EDITOR_TOOLS)
        import ebvision as vision
        hs = []
        idx = np.linspace(fv, lv, 10).astype(int) if (g.recipe == "confetti-burst") else [fi]
        for i in idx:
            gf = rgba if i == fi else C.grab(g.mov, 0, 1920, 1080, fmt="rgba", tonemap=False, frame_index=int(i))
            pl = plate if i == fi else C.grab(vid, s0 + i / fps, 1920, 1080, fmt="rgb24")
            if gf is None or pl is None: continue
            d = vision.detect(cv2.cvtColor(pl, cv2.COLOR_RGB2BGR), ocr=False, faces=True, people=True, hands=False, salient=False)
            al = gf[..., 3].astype(np.float32) / 255.0; tot = float(al.sum()) + 1e-6
            row = {"frame": int(i), "faces": len(d.get("faces", []))}
            fc = 0.0
            for fb in d.get("faces", []):
                x0, y0, x1, y1 = fb["b"]; pw, ph = 0.1 * (x1 - x0), 0.1 * (y1 - y0)
                X0, Y0, X1, Y1 = int(max(0, x0 - pw)), int(max(0, y0 - ph)), int(min(1920, x1 + pw)), int(min(1080, y1 + ph))
                fc = max(fc, float(al[Y0:Y1, X0:X1].mean()) if Y1 > Y0 and X1 > X0 else 0.0)
            row["face_cover"] = round(fc, 4)
            ppl = d.get("people", [])
            if ppl:
                x0, y0, x1, y1 = max(ppl, key=lambda p: (p["b"][2] - p["b"][0]) * (p["b"][3] - p["b"][1]))["b"]
                cx, w = (x0 + x1) / 2, (x1 - x0) * 1.6 / 2
                X0, X1 = int(max(0, cx - w)), int(min(1920, cx + w))
                row["around_share"] = round(float(al[:, X0:X1].sum()) / tot, 3)
            hs.append(row)
        out["face"] = hs
    return out


def glyph_contrast_coded(comp01, ink_mask, line_h_px):
    """round 2: same WCAG measure as legibility.glyph_contrast, for a CODED frame (FINAL, HEVC, rescaled): the letter's
    anti-aliased / compressed edge is ~2 px wide, so the ink core is eroded 1 px and the ring starts 3 px out - otherwise
    the ring's darkest 20 % are the letter's own edge pixels and dark text on a white wall reads 2:1 instead of 10:1."""
    ink = ink_mask.astype(np.uint8)
    core = cv2.erode(ink, np.ones((3, 3), np.uint8))
    if int(core.sum()) < 12: core = ink
    pad = cv2.dilate(ink, np.ones((7, 7), np.uint8))
    return LG.glyph_contrast(comp01, core.astype(bool), line_h_px) if False else _gc_ring(comp01, core, pad, line_h_px)


def _gc_ring(comp01, core, pad, line_h_px, ring_frac=0.35):
    r = max(5, int(round(line_h_px * ring_frac)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    ring = (cv2.dilate(core, k) > 0) & (pad == 0)
    if int(ring.sum()) < 12 or int(core.sum()) < 12: return None
    L = LG.rel_lum(comp01); li = float(np.median(L[core > 0])); lr = L[ring]
    lb = float(np.percentile(lr, 80)) if li >= float(np.median(lr)) else float(np.percentile(lr, 20))
    return {"ratio": round(LG.wcag(li, lb), 2), "ink_L": round(li, 4), "ring_L": round(lb, 4), "n_ink": int(core.sum()), "n_ring": int(ring.sum())}


S_ROOT = [None]   # round 2: project root (set in main) for the FINAL-composite contrast


def relative_tremble(g, M):
    """Decision 2026-11-22 (maker vs critic dispute): tremble = motion of the graphic RELATIVE TO THE PLATE at its anchor,
    not absolute motion (a graphic honestly following a handheld plate moves with it). Both measured at FULL render size
    (4K) on a crop: plate = raw clip patch at the track point (render.json plate_fit.track.point_1080) or under the graphic;
    graphic = its own alpha in the same frames. Per-frame shifts by phase correlation (sub-pixel), residual r = g - p,
    position error e = cumsum(r) minus a 15-frame moving average (intended slow drift / slide is not tremble).
    Limit: RMS(e) <= 0.5 px at 4K (warn 0.35). Particles (confetti) are exempt."""
    if not g.plate or g.recipe in ("confetti-burst",): return {"na": "no plate or particles"}
    vid, s0, kind = g.plate; fps = M["fps"]; Wr = (g.render.get("size") or [3840, 2160])[0]; k = Wr / 1920.0
    h0, h1 = M["hold_frames"]
    if h1 - h0 < 20: return {"na": "hold shorter than 20 frames"}
    tr = ((g.render.get("plate_fit") or {}).get("track"))
    tracked = isinstance(tr, dict) and tr.get("applied", True) is not False and bool(tr.get("src"))
    bb = None
    for r_ in M.get("curve", []):
        pass
    # graphic bbox at hold mid (analysis 960 px -> render px)
    fr = C.grab(g.mov, 0, 960, 540, fmt="rgba", tonemap=False, frame_index=M["hold_mid_frame"])
    if fr is None: return {"na": "no frame"}
    al = fr[..., 3] > 25
    if al.sum() < 30: return {"na": "empty hold"}
    ys, xs = np.nonzero(al); gb = [xs.min() * Wr / 960, ys.min() * Wr / 960, xs.max() * Wr / 960, ys.max() * Wr / 960]
    P = 256
    if tracked and tr.get("point_1080"):
        cx, cy = tr["point_1080"][0] * k, tr["point_1080"][1] * k
    else:
        cx, cy = (gb[0] + gb[2]) / 2, (gb[1] + gb[3]) / 2
    def crop_box(cx, cy, Wfull, Hfull):
        x0 = int(min(max(0, cx - P), Wfull - 2 * P)); y0 = int(min(max(0, cy - P), Hfull - 2 * P)); return x0, y0
    Hr = (g.render.get("size") or [3840, 2160])[1]
    px0, py0 = crop_box(cx, cy, Wr, Hr)
    gx0, gy0 = crop_box((gb[0] + gb[2]) / 2, (gb[1] + gb[3]) / 2, Wr, Hr)
    pr = C.probe(vid); sx = pr["w"] / float(Wr)                      # raw may differ from the render size
    vf_p = ",".join([v for v in [C.plate_vf(vid), "crop=%d:%d:%d:%d" % (int(2 * P * sx), int(2 * P * sx), int(px0 * sx), int(py0 * sx)), "fps=%g" % fps] if v])
    pl = [f.astype(np.float32) for f in C.frames(vid, 2 * P, 2 * P, "gray", start=s0 + h0 / fps, dur=(h1 - h0 + 1) / fps, vf_pre=vf_p)]
    ga = []
    for i, f in enumerate(C.frames(g.mov, 2 * P, 2 * P, "rgba", vf_pre="select=between(n\\,%d\\,%d),crop=%d:%d:%d:%d" % (h0, h1, 2 * P, 2 * P, gx0, gy0))):
        ga.append(f[..., 3].astype(np.float32) / 255.0)
    n = min(len(pl), len(ga))
    if n < 20: return {"na": "decoded %d plate / %d graphic frames" % (len(pl), len(ga))}
    win = np.outer(np.hanning(2 * P), np.hanning(2 * P)).astype(np.float32)
    dp, dg, rp, rg = [], [], [], []
    for i in range(1, n):
        (ax, ay), r1 = cv2.phaseCorrelate(pl[i - 1], pl[i], win); dp.append((ax / sx, ay / sx)); rp.append(r1)
        (bx, by), r2 = cv2.phaseCorrelate(ga[i - 1], ga[i], win); dg.append((bx, by)); rg.append(r2)
    dp, dg = np.array(dp), np.array(dg)
    if np.median(rg) < 0.2: return {"na": "graphic changes shape in the hold (phase resp %.2f)" % float(np.median(rg))}
    if np.median(rp) < 0.5:
        return {"na": "plate patch has no texture to measure against (phase resp %.2f) - judge by eye" % float(np.median(rp)), "tracked": tracked}
    plate_ok = True
    ref = dp if plate_ok else np.zeros_like(dp)
    e = np.cumsum(dg - ref, axis=0)
    kk = 15; ker = np.ones(kk) / kk
    sm = np.stack([np.convolve(np.pad(e[:, j], kk // 2, mode="edge"), ker, "valid") for j in range(2)], 1)
    dev = np.hypot(*(e - sm).T)
    rms = float(np.sqrt(np.mean(dev ** 2)))
    plate_path = float(np.hypot(*np.cumsum(dp, axis=0)[-1])) if len(dp) else 0.0
    # round 2: a graphic LOCKED to the frame (static shot, no track - r: static shot = no tracking) is judged by its OWN
    # motion in the frame; the plate's micro-shake under it is the camera, not a graphic tremble
    eo = np.cumsum(dg, axis=0); smo = np.stack([np.convolve(np.pad(eo[:, j], kk // 2, mode="edge"), ker, "valid") for j in range(2)], 1)
    devo = np.hypot(*(eo - smo).T); own_rms = float(np.sqrt(np.mean(devo ** 2)))
    return {"rms_px_4k": round(rms * 3840.0 / Wr, 3), "p95_px_4k": round(float(np.percentile(dev, 95)) * 3840.0 / Wr, 3),
            "frames": int(n), "tracked": tracked, "plate_resp": round(float(np.median(rp)), 3), "graphic_resp": round(float(np.median(rg)), 3),
            "plate_motion_px_4k": round(float(np.mean(np.hypot(*dp.T))) * 3840.0 / Wr, 3), "plate_ref_used": bool(plate_ok),
            "slide_px_4k": round(float(np.hypot(*(e[-1] - e[0]))) * 3840.0 / Wr, 2), "limit_rms_px_4k": 0.5,
            "own_rms_px_4k": round(own_rms * 3840.0 / Wr, 3)}


def main():
    ap = C.add_common_args(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    S = C.GfxSet(a)
    S_ROOT[0] = S.out if getattr(S, "project", None) else None
    od = S.check_dir("gfx_measure")
    for g in S.items:
        key = "%s|%s|%s" % (g.render.get("hash"), os.path.getmtime(g.mov), VERSION)
        op = os.path.join(od, g.id + ".json")
        if os.path.exists(op) and not a.force:
            old = json.load(open(op))
            if old.get("key") == key:
                print(g.id, "cached"); continue
        t0 = time.time()
        rows, fps = curves(g)
        M = analyse(rows, fps, g, S.style)
        if not M.get("empty"):
            M["hold"] = hold_checks(g, M, S.style)
            M["plate_fit"] = plate_checks(g, M)
            try:
                M["rel_tremble"] = relative_tremble(g, M)
            except Exception as ex:
                M["rel_tremble"] = {"na": "error %s" % ex}
        M.update(id=g.id, recipe=g.recipe, key=key, mov=g.mov, plate=list(g.plate) if g.plate else None,
                 size=g.render.get("size"), secs=round(time.time() - t0, 1),
                 curve=[{k: (round(v, 5) if isinstance(v, float) else v) for k, v in r.items() if k in ("i", "mass", "dx", "dy", "resp", "sharp", "diff", "luma")} for r in rows])
        json.dump(M, open(op, "w"), indent=1)
        e = M.get("entry", {})
        print("%s %-20s %3d f  entry %.2fs pop %.2f speed %.0f blur %s  readable %.2fs  %.0fs" % (
            g.id, g.recipe, M["frames"], e.get("s", 0), e.get("pop_ratio", 0), e.get("max_speed_px_f", 0),
            (e.get("blur") or {}).get("sharp_ratio"), M.get("readable_s", 0), M["secs"]))


if __name__ == "__main__":
    main()
