#!/usr/bin/env python3
"""matte.py - per-frame person matte for a clip (the spatial toolbox's base layer).

Usage:
  matte.py <clip> [--range S E | --start S --end E] [--fps F] --out <dir> [--backend vision|instance|birefnet|mediapipe] [--scale W]
           [--temporal 0.5] [--no-refine] [--largest] [--preview]

Output (THE INTERFACE - see SKILL.md top):
  <out>/matte.json            metadata + per-frame quality
  <out>/alpha/000000.png ...  8-bit grey PNG, same pixel size as the decoded clip (or --scale), 255 = person (opaque),
                              frame i = clip time  range_s + i / fps  (fps of the clip; no frame dropping)
Cached by clip content hash + range + backend + params in /Volumes/CLAUDE/3_Work/cache/eb-vfx/matte/<key>/;
<out>/alpha is a symlink to the cache when it already exists.
"""
import argparse, hashlib, json, os, sys, time
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

VERSION = 5


# ---------------------------------------------------------------- backends (coarse alpha, any resolution)
def make_backend(name):
    if name == "vision":
        import vision_seg as V
        return lambda rgb: V.seg_person(rgb, "accurate")
    if name == "instance":
        import vision_seg as V
        return lambda rgb: np.clip(V.seg_instance(rgb), 0, 1)
    if name == "birefnet":
        import birefnet_seg as B
        import vision_seg as V
        # BiRefNet is salient-object: AND it with a dilated Vision person mask so furniture never enters the matte
        def f(rgb):
            a = B.seg(rgb)
            p = V.seg_person(rgb, "balanced")
            p = cv2.resize(p, (a.shape[1], a.shape[0]))
            p = cv2.dilate((p > 0.3).astype(np.uint8), np.ones((25, 25), np.uint8)).astype(np.float32)
            return a * p
        return f
    if name == "mediapipe":
        import mediapipe as mp
        from mediapipe.tasks import python as mpt
        from mediapipe.tasks.python import vision as mpv
        seg = mpv.ImageSegmenter.create_from_options(mpv.ImageSegmenterOptions(
            base_options=mpt.BaseOptions(model_asset_path="/Volumes/CLAUDE/2_Apps/_resources/models/mediapipe/selfie_multiclass_256x256.tflite"),
            output_confidence_masks=True))
        return lambda rgb: 1.0 - seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))).confidence_masks[0].numpy_view()[..., 0]
    raise SystemExit("unknown backend " + name)


# ---------------------------------------------------------------- refinement
def harden(alpha):
    """Vision returns 0.5-0.8 INSIDE small / dark figures (text would shine through her body). Everything deeper than
    ~0.6 % of frame width inside the >0.25 region becomes opaque; softness survives only in the edge band."""
    h, w = alpha.shape
    k = max(5, int(w * 0.006)) | 1
    inner = cv2.erode((alpha > 0.25).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    inner = cv2.GaussianBlur(inner.astype(np.float32), (0, 0), k / 4)
    return np.maximum(alpha, inner)


def refine(alpha, rgb):
    """Guided filter with the frame as guide: snaps the soft network edge to real hair / cloth edges."""
    h, w = alpha.shape
    # work at <=1920 wide for speed, then upsample the linear coefficients (fast guided filter)
    k = min(1.0, 1920.0 / w)
    sw, sh = int(w * k), int(h * k)
    g = cv2.cvtColor(cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    p = cv2.resize(alpha, (sw, sh), interpolation=cv2.INTER_AREA)
    r, eps = 6, 1e-3
    box = lambda x: cv2.boxFilter(x, -1, (2 * r + 1, 2 * r + 1))
    mI, mp_, mIp, mII = box(g), box(p), box(g * p), box(g * g)
    a = (mIp - mI * mp_) / (mII - mI * mI + eps)
    b = mp_ - a * mI
    ma, mb = box(a), box(b)
    if k < 1.0:
        ma = cv2.resize(ma, (w, h), interpolation=cv2.INTER_LINEAR); mb = cv2.resize(mb, (w, h), interpolation=cv2.INTER_LINEAR)
        G = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    else:
        G = g
    out = ma * G + mb
    # guided filter can leak inside flat regions: keep the core solid / far background empty
    core = cv2.erode((alpha > 0.9).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    far = cv2.erode((alpha < 0.1).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    out[core] = 1.0; out[far] = 0.0
    return np.clip(out, 0, 1)


def keep_largest(alpha):
    m = (alpha > 0.5).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    if n <= 2: return alpha
    big = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    keep = cv2.dilate((lab == big).astype(np.uint8), np.ones((15, 15), np.uint8)).astype(np.float32)
    return alpha * keep


# ---------------------------------------------------------------- quality
def flow_small(g0, g1):
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    return dis.calc(g0, g1, None)


def warp(img, flow_s, w, h):
    """Warp img (prev frame) into the current frame using flow computed cur->prev at small size."""
    fh, fw = flow_s.shape[:2]
    f = cv2.resize(flow_s, (w, h)) * np.array([w / fw, h / fh], np.float32)
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return cv2.remap(img, gx + f[..., 0], gy + f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def edge_band(alpha, px):
    m = (alpha > 0.5).astype(np.uint8)
    k = np.ones((px, px), np.uint8)
    return (cv2.dilate(m, k) - cv2.erode(m, k)).astype(bool)


def frame_stats(alpha):
    m = (alpha > 0.5).astype(np.uint8)
    area = int(m.sum())
    if area == 0: return {"area": 0.0, "holes": 0, "islands": 0}
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    big = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    h, w = m.shape
    vis = 0.0002 * h * w   # a blob must be >= 0.02 % of the frame (~400 px at 1080p, ~1700 px at 4K) to be visible flicker
    islands = int(sum(1 for i in range(1, n) if i != big and vis <= st[i, cv2.CC_STAT_AREA] < 0.01 * area))
    inv = (1 - m).astype(np.uint8)
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(inv, 4)
    # background components that do not touch the border and are tiny = holes (large ones are real gaps, e.g. arm-hip)
    holes = 0
    for i in range(1, n2):
        x, y, bw, bh, a = st2[i]
        if x == 0 or y == 0 or x + bw >= w or y + bh >= h: continue
        if vis <= a < 0.002 * area: holes += 1
    return {"area": round(area / float(h * w), 4), "holes": holes, "islands": islands}


def area_jumps(rows, k=3, tol=0.08):
    """Frames whose person area differs > tol from the median of +-k neighbours: a limb/shoulder dropped out for a few
    frames (seen on F48 walking: shoulder + arm vanished in single frames). Text behind her would flash through her body."""
    a = np.array([r["area"] for r in rows], float); bad = []
    for i in range(len(a)):
        nb = np.concatenate([a[max(0, i - k):i], a[i + 1:i + 1 + k]])
        if len(nb) and np.median(nb) > 0 and abs(a[i] - np.median(nb)) / np.median(nb) > tol: bad.append(rows[i]["i"])
    return {"area_jump_frames": bad[:200], "area_jump_count": len(bad)}


# ---------------------------------------------------------------- main
def run(clip, out, rng=None, backend="vision", scale=None, temporal=0.5, do_refine=True, largest=False, preview=False, fps=None):
    info = C.probe(clip)
    if fps: info["fps"] = float(fps)
    s, e = (rng if rng else (0.0, info["dur"]))
    w, h = info["w"], info["h"]
    if scale: w, h = int(scale), int(round(scale * info["h"] / info["w"] / 2) * 2)
    key = hashlib.sha1(json.dumps([C.clip_hash(clip), round(s, 3), round(e, 3), backend, w, h, temporal, do_refine, largest, VERSION, fps]).encode()).hexdigest()[:16]
    cdir = os.path.join(C.CACHE, "matte", key)
    os.makedirs(out, exist_ok=True)
    meta_p = os.path.join(cdir, "matte.json")
    if os.path.exists(meta_p):
        meta = json.load(open(meta_p))
        print("cache hit", cdir)
    else:
        os.makedirs(os.path.join(cdir, "alpha"), exist_ok=True)
        seg = make_backend(backend)
        prev_g = prev_a = prev_raw = None
        rows, t0, t_seg = [], time.time(), 0.0
        for i, rgb in enumerate(C.read_frames(clip, s, e, (w, h) if scale else None, fps)):
            ts = time.time()
            a0 = seg(rgb)
            a = cv2.resize(a0.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
            a = harden(a)
            if do_refine: a = refine(a, rgb)
            if largest: a = keep_largest(a)
            t_seg += time.time() - ts
            g = cv2.cvtColor(cv2.resize(rgb, (480, int(480 * h / w))), cv2.COLOR_RGB2GRAY)
            raw = a.copy(); jit_raw = jit = None
            if prev_g is not None:
                fl = flow_small(g, prev_g)
                band = edge_band(a, max(5, w // 200))
                wr = warp(prev_raw, fl, w, h)
                jit_raw = float(np.abs(raw - wr)[band].mean()) if band.any() else 0.0
                if temporal > 0:
                    wa = warp(prev_a, fl, w, h)
                    still = np.abs(a - wa) < 0.25   # do not drag the matte behind real fast motion
                    a = np.where(still, (1 - temporal) * a + temporal * wa, a)
                    jit = float(np.abs(a - wa)[band].mean()) if band.any() else 0.0
                else:
                    jit = jit_raw
            cv2.imwrite(os.path.join(cdir, "alpha", "%06d.png" % i), (a * 255 + 0.5).astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 1])
            st = frame_stats(a)
            rows.append({"i": i, "t": round(s + i / info["fps"], 3), "jitter_raw": None if jit_raw is None else round(jit_raw, 4),
                         "jitter": None if jit is None else round(jit, 4), **st})
            prev_g, prev_a, prev_raw = g, a, raw
        n = len(rows); el = time.time() - t0
        js = [r["jitter"] for r in rows if r["jitter"] is not None]
        jr = [r["jitter_raw"] for r in rows if r["jitter_raw"] is not None]
        meta = {"schema": "matte/1", "made_by": "eb-vfx/matte.py", "clip": os.path.abspath(clip), "clip_hash": C.clip_hash(clip),
                "range": [round(s, 3), round(e, 3)], "fps": info["fps"], "size": [w, h], "frames": n, "backend": backend,
                "refine": do_refine, "temporal": temporal, "largest": largest, "alpha_dir": "alpha", "alpha_fmt": "%06d.png",
                "alpha_meaning": "255 = person opaque (in front), 0 = background; straight (not premultiplied)",
                "speed": {"s_total": round(el, 2), "s_per_frame": round(el / max(n, 1), 3), "s_seg_per_frame": round(t_seg / max(n, 1), 3),
                          "s_per_clip_second": round(el / max(e - s, 1e-6), 2)},
                "quality": {"jitter_mean": round(float(np.mean(js)), 4) if js else 0.0, "jitter_p95": round(float(np.percentile(js, 95)), 4) if js else 0.0,
                            "jitter_raw_mean": round(float(np.mean(jr)), 4) if jr else 0.0,
                            "holes_frames": sum(1 for r in rows if r["holes"] > 0), "islands_frames": sum(1 for r in rows if r["islands"] > 0),
                            "empty_frames": sum(1 for r in rows if r["area"] == 0)},
                "per_frame": rows}
        C.save_json(meta_p, meta)
    # expose in <out>
    link = os.path.join(out, "alpha")
    if not os.path.exists(link): os.symlink(os.path.join(cdir, "alpha"), link)
    # flat copies of the names too (eb-motion reads <out>/000000.png): symlinks, no extra disk
    for i in range(meta["frames"]):
        fl = os.path.join(out, "%06d.png" % i)
        if not os.path.lexists(fl): os.symlink(os.path.join(cdir, "alpha", "%06d.png" % i), fl)
    m2 = dict(meta); m2["cache_dir"] = cdir
    m2["quality"] = dict(meta["quality"]); m2["quality"].update(area_jumps(meta["per_frame"]))
    C.save_json(os.path.join(out, "matte.json"), m2)
    if preview: make_preview(clip, out, m2)
    q, sp = meta["quality"], meta["speed"]
    q = m2["quality"]
    print("matte %s: %d frames %dx%d, %.2f s/frame (%.2f s per clip second), jitter %.4f (raw %.4f), holes in %d frames, islands in %d, area jumps %d"
          % (backend, meta["frames"], meta["size"][0], meta["size"][1], sp["s_per_frame"], sp["s_per_clip_second"], q["jitter_mean"],
             q["jitter_raw_mean"], q["holes_frames"], q["islands_frames"], q["area_jump_count"]))
    return m2


def make_preview(clip, out, meta):
    """3 frames (start/mid/end) composited on green + 200% crop of the hair edge with the worst jitter."""
    pdir = os.path.join(out, "preview"); os.makedirs(pdir, exist_ok=True)
    n = meta["frames"]; s = meta["range"][0]; w, h = meta["size"]
    frames = list(C.read_frames(clip, s, meta["range"][1], (w, h) if [w, h] != [C.probe(clip)["w"], C.probe(clip)["h"]] else None))
    pf = meta["per_frame"]
    worst = max(pf, key=lambda r: r["jitter"] or 0)["i"]
    for tag, i in (("start", 0), ("mid", n // 2), ("end", n - 1), ("worst", worst)):
        if i >= len(frames): continue
        rgb = frames[i]; a = cv2.imread(os.path.join(out, "alpha", "%06d.png" % i), 0).astype(np.float32)[..., None] / 255
        g = np.zeros_like(rgb); g[:] = (40, 200, 40)
        comp = (rgb * a + g * (1 - a)).astype(np.uint8)
        cv2.imwrite(os.path.join(pdir, "%s_full.jpg" % tag), cv2.cvtColor(cv2.resize(comp, (1280, int(1280 * h / w))), cv2.COLOR_RGB2BGR))
        band = edge_band(a[..., 0], 9)
        ys, xs = np.nonzero(band[: int(h * 0.45)])  # upper part = hair / head edge
        if len(ys):
            cw, ch = w // 8, h // 8
            for side, j in (("L", int(np.argmin(xs))), ("R", int(np.argmax(xs)))):
                cy, cx = int(ys[j]), int(xs[j])
                x0 = max(0, min(w - cw, cx - cw // 2)); y0 = max(0, min(h - ch, cy - ch // 2))
                crop = comp[y0:y0 + ch, x0:x0 + cw]
                cv2.imwrite(os.path.join(pdir, "%s_crop200_%s.png" % (tag, side)),
                            cv2.cvtColor(cv2.resize(crop, (cw * 2, ch * 2), interpolation=cv2.INTER_NEAREST), cv2.COLOR_RGB2BGR))
    print("preview ->", pdir)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clip"); ap.add_argument("--out", required=True)
    ap.add_argument("--range", nargs=2, type=float)
    ap.add_argument("--start", type=float); ap.add_argument("--end", type=float)
    ap.add_argument("--fps", type=float, help="sample the matte at this fps (= the render fps); default = clip fps")
    ap.add_argument("--backend", default="vision", choices=["vision", "instance", "birefnet", "mediapipe"])
    ap.add_argument("--scale", type=int, help="output width (default: clip size)")
    ap.add_argument("--temporal", type=float, default=0.5)
    ap.add_argument("--no-refine", action="store_true"); ap.add_argument("--largest", action="store_true")
    ap.add_argument("--preview", action="store_true")
    a = ap.parse_args()
    rng = a.range or ((a.start, a.end) if a.start is not None and a.end is not None else None)
    run(a.clip, a.out, rng, a.backend, a.scale, a.temporal, not a.no_refine, a.largest, a.preview, a.fps)
