#!/usr/bin/env python3
"""composite.py - put an overlay INTO a real shot: behind her (matte), standing on a surface, in her hand, or in front.

Usage (all coordinates = pixels of the reference frame = first frame of --range, clip pixel size):
  composite.py --plate <clip> --range S E --out <dir> --overlay <rgba.png | dir of rgba pngs | alpha .mov/.webm>
     --layer behind|surface|front     behind = text/object between background and her (needs --matte)
                                      surface = object on a surface; her body/hand still occludes it if --matte given
                                      front = over everything (still gets shadow / colour match)
     [--matte <matte.py out dir>] [--track <surface.py json>] [--fit billboard|plane]
     --anchor X,Y [--anchor-at bottom|center] --height PX [--place-quad x1,y1,..,x4,y4]
     [--t-in 0] [--t-out <len>] [--fade 0.12] [--pop 0.25]          (seconds relative to range start)
     [--shadow 0.55] [--shadow-size 1.0] [--shadow-dir 0,0] [--no-match] [--emissive] [--blend over|screen] [--motion-blur 0.5] [--light-wrap 0.12]
     [--codec h264|prores] [--keep-audio]
     [--project <proj> --vfx-id V01 --anchor-word W00123 --object "..." --contact table|hand|wall|floor|none --recipe <id>
      --asset-kind code|ai_object|cc0|own_photo --asset-source <url/path> --asset-licence <text> --sfx X014]
Writes <out>/render.mp4 (or .mov), <out>/stats.json, and with --project: 30_elements/vfx/<id>/spec.json (+ copies render there).

fit: billboard = object stands upright; it follows the anchor point, scale and roll of the tracked surface (objects on tables,
     things in hand). plane = overlay lies IN the tracked plane (writing on a wall/floor): the whole image warps by H.
"""
import argparse, glob, json, os, shutil, sys
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C


SPOT_TH = 30.0   # mean luma change (0-255) around the object footprint vs the first frame, aligned by the track; the
                 # threshold is max(30, 2.5 x median of the first 15 visible frames). Measured: F45 table, nothing enters:
                 # median 9.9, p95 19.3 (no flag); F12 bowl put down on the spot from frame 114: values up to 62 (flagged).

# ---------------------------------------------------------------- overlay source
class Overlay:
    def __init__(self, path, fps):
        self.frames, self.still = [], None
        if os.path.isdir(path):
            self.frames = sorted(glob.glob(os.path.join(path, "*.png")))
        elif path.lower().endswith(".png"):
            self.still = self._load(path)
        else:  # video with alpha -> extract to cache once
            d = os.path.join(C.CACHE, "overlay", C.clip_hash(path)); os.makedirs(d, exist_ok=True)
            if not glob.glob(os.path.join(d, "*.png")):
                os.system('ffmpeg -v error -nostdin -y -c:v libvpx-vp9 -i "%s" -vf fps=%g -pix_fmt rgba "%s/%%06d.png" 2>/dev/null || '
                          'ffmpeg -v error -nostdin -y -i "%s" -vf fps=%g -pix_fmt rgba "%s/%%06d.png"' % (path, fps, d, path, fps, d))
            self.frames = sorted(glob.glob(os.path.join(d, "*.png")))
        self._cache = {}

    @staticmethod
    def _load(p):
        im = cv2.imread(p, cv2.IMREAD_UNCHANGED)
        if im.ndim == 2: im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
        if im.shape[2] == 3: im = np.dstack([im, np.full(im.shape[:2], 255, np.uint8)])
        return cv2.cvtColor(im, cv2.COLOR_BGRA2RGBA)

    def get(self, j):
        if self.still is not None: return self.still
        j = min(j, len(self.frames) - 1)
        if j not in self._cache: self._cache = {j: self._load(self.frames[j])}
        return self._cache[j]


# ---------------------------------------------------------------- plate analysis
def noise_sigma(rgb):
    """Per-channel grain sigma from flat areas: residual after 3x3 median, in 8-bit units."""
    f = rgb.astype(np.float32)
    res = f - cv2.medianBlur(rgb, 3).astype(np.float32)
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grad = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    flat = grad <= np.percentile(grad, 30)
    if flat.sum() < 1000: flat = grad <= np.percentile(grad, 60)
    out = [float(np.std(res[..., c][flat])) for c in range(3)]
    return [x if np.isfinite(x) else 0.0 for x in out]


def acutance(gray, mask=None):
    """Edge sharpness: mean gradient on the strongest edges divided by local contrast. Higher = sharper."""
    g = gray.astype(np.float32)
    gm = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    if mask is not None: gm = gm[mask]
    gm = gm.ravel()
    if gm.size < 50: return None
    top = gm[gm >= np.percentile(gm, 97)]
    con = np.percentile(g if mask is None else g[mask], 95) - np.percentile(g if mask is None else g[mask], 5) + 1e-3
    return float(top.mean() / con)


def detail_ratio(gray, mask=None):
    """Fine detail (<~1 px) relative to mid detail (1-5 px). Sharp synthetic images ~0.8, soft phone footage 0.4-0.6."""
    g = gray.astype(np.float32)
    f = g - cv2.GaussianBlur(g, (0, 0), 1.2); m = cv2.GaussianBlur(g, (0, 0), 1.2) - cv2.GaussianBlur(g, (0, 0), 5)
    if mask is not None: f, m = f[mask], m[mask]
    if f.size < 100: return None
    return float(f.std() / (m.std() + 1e-3))


_EDGE_TABLE = None


def _edge_table():
    """detail_ratio of a synthetic sharp edge pattern blurred by sigma: maps a plate's ratio to its optical softness."""
    global _EDGE_TABLE
    if _EDGE_TABLE is None:
        rng = np.random.default_rng(1); im = np.full((400, 400), 128, np.uint8)
        for _ in range(60):
            x, y = rng.integers(0, 380, 2); w, h = rng.integers(10, 120, 2)
            cv2.rectangle(im, (int(x), int(y)), (int(x + w), int(y + h)), int(rng.integers(0, 255)), -1)
        _EDGE_TABLE = [(sg, detail_ratio(cv2.GaussianBlur(im, (0, 0), sg) if sg else im)) for sg in [0, 0.4, 0.6, 0.8, 1.0, 1.3, 1.6, 2.0, 2.5]]
    return _EDGE_TABLE


def match_blur_sigma(plate_gray_patch, ov_rgba):
    """Gaussian sigma (px) so the overlay is as soft as the plate around the anchor.
    Textured overlay (photo object): match its interior fine-detail ratio to the plate's.
    Flat graphic (text, flat fill): read the plate's softness off a synthetic edge table (plate grain inflates the ratio,
    so this errs on the sharp side) - an overlay sharper than the plate is the classic 'pasted' look."""
    target = detail_ratio(plate_gray_patch)
    if target is None: return 0.6
    m = cv2.erode((ov_rgba[..., 3] > 250).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    g = cv2.cvtColor(np.ascontiguousarray(ov_rgba[..., :3]), cv2.COLOR_RGB2GRAY)
    interior = g.astype(np.float32)[m]
    if m.sum() < 200 or interior.std() < 6.0:
        tab = _edge_table()
        return float(min(tab, key=lambda r: abs(r[1] - target))[0]) or 0.4
    best, bs = 0.4, 1e9
    for sg in [0.4, 0.5, 0.6, 0.7, 0.8, 1.0, 1.2, 1.5, 2.0]:
        v = detail_ratio(cv2.GaussianBlur(g, (0, 0), sg), m)
        if v is not None and abs(v - target) < bs: best, bs = sg, abs(v - target)
    return best


def lab_mean(rgb, mask=None):
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    if mask is not None: lab = lab[mask]
    return lab.reshape(-1, 3).mean(0)


def color_match(ov_rgb, ov_a, plate_rgb, region_mask, emissive=False):
    """White balance: carry the plate's colour cast (a/b offset of its neutral-ish pixels) into the overlay;
    exposure: pull overlay brightness 40 % toward the local plate level (not for emissive/neon); blacks: lift to plate's floor."""
    lab = cv2.cvtColor(ov_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    plab = cv2.cvtColor(plate_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    reg = plab[region_mask] if region_mask is not None and region_mask.any() else plab.reshape(-1, 3)
    chroma = np.hypot(reg[:, 1] - 128, reg[:, 2] - 128)
    neutral = reg[chroma < np.percentile(chroma, 40)]
    cast = neutral[:, 1:].mean(0) - 128.0
    # saturation: overlay chroma never more vivid than the scene allows (pull 50 % toward plate's p90 chroma)
    oc = np.hypot(lab[..., 1] - 128, lab[..., 2] - 128)
    m0 = ov_a > 0.5
    if m0.any():
        ratio = np.percentile(chroma, 90) / max(np.percentile(oc[m0], 90), 1.0)
        f = np.clip(ratio ** 0.5, 0.65, 1.0)
        lab[..., 1:] = 128 + (lab[..., 1:] - 128) * f
    lab[..., 1:] += 0.6 * cast
    m = ov_a > 0.5
    if not emissive and m.any():
        ol = lab[..., 0][m].mean(); pl = reg[:, 0].mean()
        lab[..., 0] *= np.clip((pl / max(ol, 1.0)) ** 0.4, 0.75, 1.15)
    out = cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float32)
    floor = np.percentile(plate_rgb.reshape(-1, 3), 1, axis=0).astype(np.float32)
    out = floor + out * (1 - floor / 255.0)
    return np.clip(out, 0, 255), cast


def motion_kernel(dx, dy):
    L = int(round(np.hypot(dx, dy)))
    if L < 2: return None
    k = np.zeros((L * 2 + 1, L * 2 + 1), np.float32)
    c = L; ang = np.arctan2(dy, dx)
    for t in np.linspace(-L / 2, L / 2, L * 2):
        k[int(round(c + t * np.sin(ang))), int(round(c + t * np.cos(ang)))] = 1
    return k / k.sum()


def edge_halo(plate, pm, la, r=6):
    """Where her matte edge crosses the overlay, classify each edge pixel by the PLATE colour:
    fat  = matte says 'her' (0.5..0.95) but the plate pixel looks like the local background -> wall rim around her (halo)
    thin = matte says 'background' (0.05..0.5) but the plate pixel looks like her (hair strands) -> overlay cuts her hair
    Returns (fat_fraction, thin_fraction) over edge pixels that lie on the overlay; 0..1, lower is better."""
    over = la > 0.5
    f = plate.astype(np.float32)
    fg = (pm > 0.97).astype(np.float32); bg = (pm < 0.03).astype(np.float32)
    k = (0, 0)
    def lmean(m):
        num = cv2.GaussianBlur(f * m[..., None], k, r * 2); den = cv2.GaussianBlur(m, k, r * 2)[..., None]
        return num / np.maximum(den, 1e-3), den[..., 0]
    mf, df = lmean(fg); mb, db = lmean(bg)
    dfg = np.linalg.norm(f - mf, axis=2); dbg = np.linalg.norm(f - mb, axis=2)
    ok = (df > 0.02) & (db > 0.02) & over & (np.linalg.norm(mf - mb, axis=2) > 25)   # only where fg/bg differ
    fat_px = ok & (pm >= 0.5) & (pm <= 0.95); thin_px = ok & (pm >= 0.05) & (pm < 0.5)
    fat = float((dbg[fat_px] < dfg[fat_px]).mean()) if fat_px.sum() > 30 else 0.0
    thin = float((dfg[thin_px] < dbg[thin_px]).mean()) if thin_px.sum() > 30 else 0.0
    return fat, thin


# ---------------------------------------------------------------- per-frame placement
def local_affine(H, x, y, eps=10.0):
    """Scale + roll of homography H at point (x,y): how a small upright object at that spot should transform."""
    p = cv2.perspectiveTransform(np.float32([[[x, y], [x + eps, y], [x, y - eps]]]), H)[0]
    vx, vy = p[1] - p[0], p[2] - p[0]
    scale = (np.linalg.norm(vx) + np.linalg.norm(vy)) / (2 * eps)
    roll = np.degrees(np.arctan2(vx[1], vx[0]))
    return p[0], scale, roll


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plate", required=True); ap.add_argument("--range", nargs=2, type=float, required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--overlay", required=True)
    ap.add_argument("--layer", choices=["behind", "surface", "front"], required=True)
    ap.add_argument("--matte"); ap.add_argument("--track"); ap.add_argument("--fit", choices=["billboard", "plane"], default="billboard")
    ap.add_argument("--anchor", required=True); ap.add_argument("--anchor-at", choices=["bottom", "center"], default="bottom")
    ap.add_argument("--height", type=float, required=True)
    ap.add_argument("--place-quad", help="x1,y1,..,x4,y4 (TL,TR,BR,BL) in the reference frame: overlay drawn INTO this quad "
                                         "(word painted on a wall in perspective); --anchor/--height then only feed shadow/metrics")
    ap.add_argument("--t-in", type=float, default=0.0); ap.add_argument("--t-out", type=float); ap.add_argument("--fade", type=float, default=0.12)
    ap.add_argument("--pop", type=float, default=0.0)
    ap.add_argument("--shadow", type=float, default=0.55); ap.add_argument("--shadow-size", type=float, default=1.0)
    ap.add_argument("--hand-rotate", action="store_true", help="object turns with the hand (a held sword); default stays upright")
    ap.add_argument("--shadow-dir", default="0,0", help="soft shadow offset as fraction of object width, x,y in the plane (look at real shadows in the shot: e.g. 0.25,-0.1 = falls back-right)")
    ap.add_argument("--no-match", action="store_true"); ap.add_argument("--emissive", action="store_true")
    ap.add_argument("--blend", choices=["over", "screen"], default="over", help="screen = light-emitting overlay (orbs, neon glow)")
    ap.add_argument("--motion-blur", type=float, default=0.5); ap.add_argument("--light-wrap", type=float, default=0.12)
    ap.add_argument("--codec", default="h264"); ap.add_argument("--keep-audio", action="store_true")
    ap.add_argument("--project"); ap.add_argument("--vfx-id"); ap.add_argument("--anchor-word"); ap.add_argument("--object", default="")
    ap.add_argument("--contact", default="none"); ap.add_argument("--recipe", default="")
    ap.add_argument("--asset-kind", default="code"); ap.add_argument("--asset-source", default=""); ap.add_argument("--asset-licence", default="")
    ap.add_argument("--sfx"); ap.add_argument("--text", default="")
    a = ap.parse_args()

    info = C.probe(a.plate); W, H = info["w"], info["h"]; fps = info["fps"]
    s, e = a.range; t_out = a.t_out if a.t_out is not None else e - s
    ov = Overlay(a.overlay, fps)
    track = json.load(open(a.track)) if a.track else None
    if a.layer == "behind" and not a.matte: raise SystemExit("--layer behind needs --matte")
    ax, ay = map(float, a.anchor.split(","))
    os.makedirs(a.out, exist_ok=True)
    ext = ".mov" if a.codec == "prores" else ".mp4"
    out_video = os.path.join(a.out, "render" + ext)
    wr = C.Writer(out_video, W, H, fps, a.codec, audio_from=a.plate if a.keep_audio else None, audio_ss=s, audio_t=e - s)
    stats = {"frames": [], "blur_sigma": None, "grain_plate": None, "cast_ab": None}
    prev_pos, blur_sigma, grain = None, None, None
    hand_ref = None
    spot_ref = None   # (gray plate at first visible frame, footprint mask, H at that frame)
    for i, plate in enumerate(C.read_frames(a.plate, s, e)):
        t = i / fps
        alpha_t = 0.0
        if a.t_in <= t <= t_out:
            alpha_t = min(1.0, (t - a.t_in) / a.fade if a.fade > 0 else 1.0, (t_out - t) / a.fade if a.fade > 0 else 1.0)
        pm = None
        if a.matte:
            p = os.path.join(a.matte, "alpha", "%06d.png" % i)
            if os.path.exists(p):
                pm = cv2.imread(p, 0)
                if pm.shape != (H, W): pm = cv2.resize(pm, (W, H))
                pm = pm.astype(np.float32) / 255.0
        if alpha_t <= 0:
            wr.write(plate); stats["frames"].append({"i": i, "on": False}); continue
        src = ov.get(int((t - a.t_in) * fps))
        oh, ow = src.shape[:2]
        # premultiply before any resampling: warping straight RGBA drags the black RGB of transparent pixels into the edge
        # (dark fringe / 'sticker outline'); unpremultiply after the warp
        sa = src[..., 3:4].astype(np.float32) / 255.0
        srcp = np.dstack([src[..., :3].astype(np.float32) * sa, src[..., 3:4].astype(np.float32)])
        # ---- where is the anchor in this frame
        scale, roll, Hm = 1.0, 0.0, None
        pos = np.float32([ax, ay])
        if track:
            fr = track["frames"][min(i, len(track["frames"]) - 1)]
            if track["mode"] == "hand":
                if fr.get("palm") is None:
                    wr.write(plate); stats["frames"].append({"i": i, "on": False, "why": "hand lost"}); continue
                if hand_ref is None: hand_ref = (np.float32(fr["palm"]), fr["scale_px"], fr["angle_deg"])
                d = np.float32([ax, ay]) - hand_ref[0]
                # hand 'scale' swings with foreshortening when the hand turns: only follow it gently (clamped);
                # the offset stays upright (things above a hand float with gravity, not with the wrist) unless --hand-rotate
                sc = float(np.clip(fr["scale_px"] / hand_ref[1], 0.85, 1.2))
                if a.hand_rotate:
                    rr = np.radians(fr["angle_deg"] - hand_ref[2])
                    R = np.float32([[np.cos(rr), -np.sin(rr)], [np.sin(rr), np.cos(rr)]]); roll = fr["angle_deg"] - hand_ref[2]
                else:
                    R = np.eye(2, dtype=np.float32); roll = 0.0
                pos = np.float32(fr["palm"]) + R @ d * sc; scale = sc
            else:
                Hm = np.array(fr["H"], np.float64)
                pos, scale, roll = local_affine(Hm, ax, ay)
        pop = 1.0
        if a.pop > 0 and t - a.t_in < a.pop:
            x = (t - a.t_in) / a.pop
            pop = 1 + 0.08 * np.sin(np.pi * x) if x > 0.6 else (x / 0.6) * 1.08
            pop = max(pop, 0.01)
        # ---- build the overlay layer at frame size (premultiplied float)
        hpx = a.height * scale * pop
        k = hpx / oh
        if a.place_quad:
            # overlay mapped onto a quad drawn on the wall / floor in the reference frame (true perspective), then follows H
            qd = np.float32(list(map(float, a.place_quad.split(",")))).reshape(4, 2)
            qc = qd.mean(0); qd = (qd - qc) * pop + qc
            A = cv2.getPerspectiveTransform(np.float32([[0, 0], [ow, 0], [ow, oh], [0, oh]]), qd).astype(np.float64)
            M = (Hm if Hm is not None else np.eye(3)) @ A
            layer = cv2.warpPerspective(srcp, M, (W, H), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
        elif a.fit == "plane" and Hm is not None:
            # overlay defined in reference-frame pixels, then warped by H (lies in the plane)
            kr = a.height * pop / oh
            ox, oy = ax - ow * kr / 2, (ay - oh * kr) if a.anchor_at == "bottom" else (ay - oh * kr / 2)
            A = np.float64([[kr, 0, ox], [0, kr, oy], [0, 0, 1]])
            M = Hm @ A
            layer = cv2.warpPerspective(srcp, M, (W, H), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
        else:
            M2 = cv2.getRotationMatrix2D((ow / 2, oh if a.anchor_at == "bottom" else oh / 2), -roll, k)
            M2[:, 2] += pos - np.float32([ow / 2, oh if a.anchor_at == "bottom" else oh / 2])
            layer = cv2.warpAffine(srcp, M2, (W, H), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
        la = np.clip(layer[..., 3] / 255.0, 0, 1)
        lrgb = layer[..., :3] / np.maximum(la[..., None], 1e-4)
        lrgb[la < 1e-3] = 0
        on = la > 0.02
        if not on.any():
            wr.write(plate); stats["frames"].append({"i": i, "on": False, "why": "off frame"}); continue
        ys, xs = np.nonzero(on); bx0, bx1, by0, by1 = xs.min(), xs.max(), ys.min(), ys.max()
        pad = int(max(bx1 - bx0, by1 - by0) * 0.6) + 10
        region = np.zeros((H, W), bool); region[max(0, by0 - pad):by1 + pad, max(0, bx0 - pad):bx1 + pad] = True
        region &= ~on
        if pm is not None: region &= pm < 0.3
        # ---- spot intrusion: did something real (her hand, a bowl, a passer-by) move into the object's footprint?
        intr = None
        if a.layer != "behind" and not (track and track["mode"] == "hand"):
            gcur = cv2.cvtColor(plate, cv2.COLOR_RGB2GRAY).astype(np.float32)
            foot = cv2.dilate(on.astype(np.uint8), np.ones((25, 25), np.uint8))
            if spot_ref is None:
                spot_ref = (gcur, foot.astype(bool), Hm.copy() if Hm is not None else np.eye(3))
            else:
                g0, f0, H0 = spot_ref
                rel = (Hm if Hm is not None else np.eye(3)) @ np.linalg.inv(H0)
                g0w = cv2.warpPerspective(g0, rel, (W, H)); f0w = cv2.warpPerspective(f0.astype(np.uint8), rel, (W, H)).astype(bool)
                ring = f0w & ~cv2.erode(on.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)   # visible part around the object
                if ring.sum() > 200: intr = float(np.abs(gcur - g0w)[ring].mean())
        # ---- colour, blur, grain (measured once on the first visible frame, kept for the whole shot = no flicker)
        if not a.no_match:
            if blur_sigma is None:
                g = cv2.cvtColor(plate, cv2.COLOR_RGB2GRAY)
                y0, y1, x0, x1 = max(0, by0 - pad), by1 + pad, max(0, bx0 - pad), bx1 + pad
                lay8 = np.dstack([np.clip(lrgb, 0, 255), la * 255]).astype(np.uint8)
                blur_sigma = match_blur_sigma(g[y0:y1, x0:x1], lay8[by0:by1 + 1, bx0:bx1 + 1])
                grain = noise_sigma(plate)
                stats["blur_sigma"], stats["grain_plate"] = round(blur_sigma, 2), [round(x, 2) for x in grain]
            lrgb, cast = color_match(np.clip(lrgb, 0, 255).astype(np.uint8), la, plate, region, a.emissive)
            stats["cast_ab"] = [round(float(cast[0]), 2), round(float(cast[1]), 2)]
            if blur_sigma > 0:
                prem = cv2.GaussianBlur(lrgb * la[..., None], (0, 0), blur_sigma); la = cv2.GaussianBlur(la, (0, 0), blur_sigma)
                lrgb = prem / np.maximum(la[..., None], 1e-4)
            # grain is mostly luma in phone footage: one noise field for all channels, slightly clumped like real grain
            n0 = cv2.GaussianBlur(np.random.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 0.6)
            n0 *= 1.0 / (n0.std() + 1e-6)
            lrgb = lrgb + n0[..., None] * np.float32(np.mean(grain))
        # ---- motion blur from anchor velocity
        mb = None
        if prev_pos is not None and a.motion_blur > 0:
            v = (pos - prev_pos) * a.motion_blur
            mb = motion_kernel(float(v[0]), float(v[1]))
            if mb is not None:
                prem = cv2.filter2D(lrgb * la[..., None], -1, mb); la = cv2.filter2D(la, -1, mb)
                lrgb = prem / np.maximum(la[..., None], 1e-4)
        prev_pos = pos
        # ---- light wrap: background light bleeds into the overlay edge
        if a.light_wrap > 0 and not a.emissive:
            edge = la - cv2.erode(la, np.ones((5, 5), np.uint8))
            bgb = cv2.GaussianBlur(plate.astype(np.float32), (0, 0), 6)
            lrgb = lrgb * (1 - a.light_wrap * edge[..., None]) + bgb * (a.light_wrap * edge[..., None])
        la = la * alpha_t
        out = plate.astype(np.float32)
        # ---- contact shadow (on the surface plane, under the contact point)
        sh_on = 0.0
        if a.shadow > 0 and a.layer != "behind":
            sh = np.zeros((H, W), np.float32)
            wpx = (bx1 - bx0) * 0.5 * a.shadow_size
            sdx, sdy = map(float, a.shadow_dir.split(","))
            def ell(img, c, rx, ry, val):
                cv2.ellipse(img, (int(c[0]), int(c[1])), (max(1, int(rx)), max(1, int(ry))), 0, 0, 360, val, -1)
            if Hm is not None and a.fit == "billboard":
                # drawn lying on the plane in reference coords, warped by H = correct perspective, moves with the surface
                ref_ao = np.zeros((H, W), np.float32); ref_soft = np.zeros((H, W), np.float32)
                rw = wpx / max(scale, 1e-3)
                ell(ref_ao, (ax, ay + rw * 0.02), rw * 0.55, rw * 0.09, 1.0)
                ell(ref_soft, (ax + rw * sdx, ay + rw * sdy), rw * 0.95, rw * 0.26, 1.0)
                ao = cv2.warpPerspective(ref_ao, Hm, (W, H)); soft_l = cv2.warpPerspective(ref_soft, Hm, (W, H))
            else:
                ao = np.zeros((H, W), np.float32); soft_l = np.zeros((H, W), np.float32)
                ell(ao, (pos[0], pos[1] + wpx * 0.02), wpx * 0.55, wpx * 0.08, 1.0)
                ell(soft_l, (pos[0] + wpx * sdx, pos[1] + wpx * sdy), wpx * 0.95, wpx * 0.24, 1.0)
            ao = cv2.GaussianBlur(ao, (0, 0), max(2.0, wpx * 0.06)); soft_l = cv2.GaussianBlur(soft_l, (0, 0), max(3, wpx * 0.18))
            sh = np.clip(0.85 * ao + 0.5 * soft_l, 0, 1) * a.shadow * alpha_t
            if pm is not None and a.layer != "front": sh *= (1 - pm)
            out *= (1 - sh[..., None]); sh_on = float(sh.max())
        # ---- layer order
        lay_a = la.copy()
        if pm is not None and a.layer in ("behind", "surface"):
            lay_a *= (1 - pm)
        if a.blend == "screen":   # emissive light: brightens what is under it, never darkens (glow on her shirt/hand)
            out = 255 - (255 - out) * (1 - lrgb * lay_a[..., None] / 255.0)
        else:
            out = out * (1 - lay_a[..., None]) + lrgb * lay_a[..., None]
        out = np.nan_to_num(out, nan=0.0)
        wr.write(np.clip(out, 0, 255).astype(np.uint8))
        # ---- halo metrics where her edge crosses the overlay
        vis = la > 0.5
        hid_pct = float((vis & (pm > 0.5)).sum() / max(vis.sum(), 1)) if pm is not None else 0.0
        letters = None
        if a.text and pm is not None:
            # per glyph (connected component of the word, left -> right): share hidden by her this frame
            n, lab, st, _ = cv2.connectedComponentsWithStats(vis.astype(np.uint8), 8)
            comps = sorted([j for j in range(1, n) if st[j, cv2.CC_STAT_AREA] > 0.02 * vis.sum()], key=lambda j: st[j, 0])
            hb = pm > 0.5
            letters = [round(float((hb & (lab == j)).sum() / st[j, cv2.CC_STAT_AREA]), 2) for j in comps]
        halo_out = halo_in = None
        if pm is not None and a.layer in ("behind", "surface"):
            halo_out, halo_in = edge_halo(plate, pm, la)
        stats["frames"].append({"i": i, "on": True, "pos": [round(float(pos[0]), 1), round(float(pos[1]), 1)], "scale": round(float(scale), 4),
                                "roll": round(float(roll), 2), "shadow_max": round(sh_on, 3), "mb_px": 0 if mb is None else int(mb.shape[0] // 2),
                                "hidden_by_her": round(hid_pct, 3), "letters_hidden": letters, "spot_change": None if intr is None else round(intr, 1), "halo_out": None if halo_out is None else round(halo_out, 3), "halo_in": None if halo_in is None else round(halo_in, 3)})
    wr.close()
    on = [f for f in stats["frames"] if f["on"]]
    ho = [f["halo_out"] for f in on if f.get("halo_out") is not None]; hi = [f["halo_in"] for f in on if f.get("halo_in") is not None]
    hb = [f.get("hidden_by_her", 0) for f in on]
    sc = [f["spot_change"] for f in on if f.get("spot_change") is not None]
    lh = [f["letters_hidden"] for f in on if f.get("letters_hidden")]
    worst_letters = [max(col) for col in zip(*[x for x in lh if len(x) == len(lh[0])])] if lh else None
    base = sorted(sc[:15])[len(sc[:15]) // 2] if sc else 0.0
    spot_th = max(SPOT_TH, 2.5 * base)
    summ = {"spot_threshold": round(spot_th, 1), "letters_hidden_max": worst_letters,
            "spot_change_p95": round(float(np.percentile(sc, 95)), 1) if sc else None,
            "spot_intruded_frames": [f["i"] for f in on if (f.get("spot_change") or 0) > spot_th][:100],
            "frames_on": len(on), "hidden_by_her_mean": round(float(np.mean(hb)), 3) if hb else 0.0, "hidden_by_her_max": round(float(max(hb)), 3) if hb else 0.0, "frames": len(stats["frames"]), "shadow": any(f["shadow_max"] > 0.05 for f in on),
            "halo_out_mean": round(float(np.mean(ho)), 3) if ho else None, "halo_in_mean": round(float(np.mean(hi)), 3) if hi else None,
            "blur_sigma": stats["blur_sigma"], "grain_plate": stats["grain_plate"], "cast_ab": stats["cast_ab"], "match": not a.no_match,
            "track_quality": track["quality"] if track else None,
            "matte_quality": json.load(open(os.path.join(a.matte, "matte.json")))["quality"] if a.matte else None}
    C.save_json(os.path.join(a.out, "stats.json"), {"schema": "vfx_stats/1", "made_by": "eb-vfx/composite.py", "summary": summ,
                                                     "args": vars(a), "frames": stats["frames"]})
    print("render", out_video, json.dumps(summ)[:600])
    if a.project and a.vfx_id:
        write_spec(a, summ, out_video, s, e)


def write_spec(a, summ, out_video, s, e):
    sys.path.insert(0, C.EDITOR_TOOLS); import ebio
    P = ebio.Project(a.project)
    rel = "30_elements/vfx/%s" % a.vfx_id
    os.makedirs(P.path(rel), exist_ok=True)
    dst = os.path.join(P.path(rel), os.path.basename(out_video)); shutil.copy2(out_video, dst)
    shutil.copy2(os.path.join(a.out, "stats.json"), os.path.join(P.path(rel), "stats.json"))
    src = os.path.relpath(os.path.realpath(a.plate), P.root) if os.path.realpath(a.plate).startswith(P.root) else a.plate
    fid = os.path.basename(a.plate).split("_")[0].split(".")[0]
    layer = {"behind": "behind_model", "surface": "on_surface", "front": "over"}[a.layer]
    spec = {"id": a.vfx_id, "recipe": a.recipe, "text": {"title": a.text} if a.text else {}, "object": a.object,
            "anchor": {"word": a.anchor_word, "offset": a.t_in}, "dur": round(((a.t_out if a.t_out is not None else e - s) - a.t_in), 3),
            "layer": layer, "contact": a.contact, "shadow": bool(summ["shadow"]), "count_limit": "3-6 per video",
            "pos": {"anchor_px": a.anchor, "height_px": a.height, "fit": a.fit}, "needs": {"matte": bool(a.matte), "track": bool(a.track)},
            "sfx": a.sfx, "src": {"f": fid, "path": src, "s": s, "e": e},
            "asset": {"kind": a.asset_kind, "source": a.asset_source, "licence": a.asset_licence, "depicts_model": False},
            "files": {"render": rel + "/" + os.path.basename(out_video), "stats": rel + "/stats.json",
                      "matte": os.path.abspath(a.matte) if a.matte else None, "track": os.path.abspath(a.track) if a.track else None},
            "measured": summ}
    P.save(rel + "/spec.json", spec, schema="vfx/1", made_by="eb-vfx")
    print("spec ->", P.path(rel + "/spec.json"))


if __name__ == "__main__":
    main()
