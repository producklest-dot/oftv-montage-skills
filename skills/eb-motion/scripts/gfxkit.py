"""gfxkit - the eb-motion rendering engine (pure code: numpy + OpenCV + Pillow + ffmpeg).

Why pure code (measured 2026-11-21, see SKILL.md "Engine choice"): same swing-card test at 3840x2160 60 fps with alpha
rendered far faster than HyperFrames / Remotion headless Chrome, needs no browser, no network, no account, and the
spatial part (person matte "behind the model", free-zone placement) lives in the same process.

Model: a Scene of Layers. A Layer = sprite (premultiplied float32 RGBA, anchor) + props(t) -> dict(x, y, s, sx, sy,
rz, ry, rx, op, blur) in DESIGN pixels (1920x1080 grid; the canvas scales to the output size). 3D yaw/pitch = true
perspective homography (focal `persp`). Motion blur = sub-frame accumulation (N samples over the shutter) only for
layers that move during that frame. Everything is a pure function of t: re-renders are bit-identical.
"""
import math, os, subprocess, functools
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter

cv2.setNumThreads(1)   # parallelism = forked frame workers; an OpenCV thread pool created before fork deadlocks the children

GW, GH = 1920, 1080


# ------------------------------------------------------------------ easing
def clamp(p): return 0.0 if p < 0 else 1.0 if p > 1 else p


def ease(name, p, k=None):
    p = clamp(p)
    if name in ("lin", "linear", "none"): return p
    if name == "expo.out": return 1.0 if p >= 1 else 1 - 2 ** (-10 * p)
    if name == "expo.in": return 0.0 if p <= 0 else 2 ** (10 * (p - 1))
    if name == "power2.out": return 1 - (1 - p) ** 2
    if name == "power3.out": return 1 - (1 - p) ** 3
    if name == "power4.out": return 1 - (1 - p) ** 4
    if name == "power2.in": return p ** 2
    if name == "power3.in": return p ** 3
    if name == "power2.inOut": return 2 * p * p if p < .5 else 1 - (-2 * p + 2) ** 2 / 2
    if name == "power3.inOut": return 4 * p ** 3 if p < .5 else 1 - (-2 * p + 2) ** 3 / 2
    if name == "sine.inOut": return -(math.cos(math.pi * p) - 1) / 2
    if name == "back.out":
        s = 1.70158 if k is None else k; q = p - 1; return 1 + (s + 1) * q ** 3 + s * q ** 2
    if name == "back.in":
        s = 1.70158 if k is None else k; return (s + 1) * p ** 3 - s * p ** 2
    raise ValueError(name)


def overshoot_k(ov):
    """back.out constant giving a peak overshoot of `ov` (0.045 = 4.5 %); solved numerically once."""
    best, bk = 9, 1.0
    for k in np.linspace(0.05, 3.0, 300):
        pk = max(ease("back.out", p, k) for p in np.linspace(0, 1, 200)) - 1
        if abs(pk - ov) < best: best, bk = abs(pk - ov), k
    return float(bk)


def seg(t, t0, dur, name="power3.out", k=None):
    """0..1 progress of a tween that starts at t0 and lasts dur."""
    return ease(name, (t - t0) / dur if dur > 0 else 1.0, k)


def lerp(a, b, p): return a + (b - a) * p


# ------------------------------------------------------------------ colour
def rgb(hexs, a=1.0):
    h = hexs.lstrip("#"); return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)


def luma(hexs):
    r, g, b, _ = rgb(hexs); return 0.2126 * r + 0.7152 * g + 0.0722 * b


# ------------------------------------------------------------------ sprites
class Sprite:
    """Premultiplied float32 RGBA + anchor (ax, ay) in sprite pixels. `scale` = sprite px per DESIGN px."""
    def __init__(self, arr, ax=None, ay=None, scale=1.0):
        self.a = arr.astype(np.float32); self.h, self.w = arr.shape[:2]
        self.ax = self.w / 2 if ax is None else ax; self.ay = self.h / 2 if ay is None else ay
        self.scale = scale

    @staticmethod
    def from_pil(img, ax=None, ay=None, scale=1.0):
        a = np.asarray(img.convert("RGBA"), np.float32) / 255; a[..., :3] *= a[..., 3:4]
        return Sprite(a, ax, ay, scale)

    def tinted(self, op):
        return Sprite(self.a * op, self.ax, self.ay, self.scale)


@functools.lru_cache(maxsize=64)
def font(path, px, wght=None, wdth=None, opsz=None):
    f = ImageFont.truetype(path, max(4, int(round(px))))
    try:
        axes = f.get_variation_axes(); vals = []
        for ax in axes:
            nm = ax.get("name", b"")
            nm = nm.decode() if isinstance(nm, bytes) else str(nm)
            v = ax["default"]
            if "eight" in nm and wght: v = wght
            elif "idth" in nm and wdth: v = wdth
            elif "ptical" in nm: v = opsz or min(max(px / 4, ax["minimum"]), ax["maximum"])
            vals.append(min(max(v, ax["minimum"]), ax["maximum"]))
        f.set_variation_by_axes(vals)
    except Exception:
        pass
    return f


TEXT_SPRITES = []


def recolour_text(sp, new_fill):
    """Re-ink a text sprite in place: glyph pixels (colour ~ old fill) take new_fill; when the new ink is dark the light/dark
    shadow halo is faded to 25 % (a dark halo around dark ink only muddies it)."""
    a = sp.a; al = a[..., 3]; m = al > 0.02
    col = np.zeros_like(a[..., :3]); col[m] = a[..., :3][m] / al[m][:, None]
    old = np.array(rgb(sp.fill)[:3], np.float32); new = np.array(rgb(new_fill)[:3], np.float32)
    glyph = m & (np.abs(col - old).max(axis=-1) < 0.22)
    a[..., :3][glyph] = new * al[glyph][:, None]
    if float(np.dot(new, [0.2126, 0.7152, 0.0722])) < 0.35:
        halo = m & ~glyph; a[halo] *= 0.25
    sp.fill = new_fill


def text_sprite(text, fpath, size, S, fill="#ffffff", wght=700, wdth=None, tracking=0.0, stroke=0.0, stroke_fill=None,
                shadow=None, glow=None, fill_alpha=1.0, gradient=None, ax="left", ay="baseline", italic_skew=0.0):
    """Text rendered at output resolution (size in design px * S). tracking in em; stroke in design px (outline-only when
    fill_alpha=0). shadow = dict(dx, dy, blur, alpha, colour); glow = dict(blur, alpha, colour). Anchor ax left|center|right,
    ay baseline|center|top. Returns Sprite with scale=S (sprite px per design px)."""
    px = size * S; f = font(fpath, px, wght, wdth, min(96, max(12, size * 0.5)))   # opsz from DESIGN size: same shapes at every output size
    asc, desc = f.getmetrics()
    adv = [f.getlength(ch) for ch in text]
    tr = tracking * px
    width = sum(adv) + tr * max(0, len(text) - 1)
    sw = int(round(stroke * S))
    pad = int(px * 0.35 + sw * 2 + (shadow or {}).get("blur", 0) * S * 3 + (glow or {}).get("blur", 0) * S * 3 + abs(italic_skew) * px)
    Wd, Hd = int(width + 2 * pad), int(asc + desc + 2 * pad)
    base_y = pad + asc
    mask = Image.new("L", (Wd, Hd), 0); smask = Image.new("L", (Wd, Hd), 0)
    d = ImageDraw.Draw(mask); ds = ImageDraw.Draw(smask)
    x = pad
    for ch, a in zip(text, adv):
        d.text((x, base_y), ch, font=f, fill=255, anchor="ls")
        if sw: ds.text((x, base_y), ch, font=f, fill=255, anchor="ls", stroke_width=sw, stroke_fill=255)
        x += a + tr
    m = np.asarray(mask, np.float32) / 255
    sm = np.asarray(smask, np.float32) / 255 if sw else None
    if italic_skew:
        M = np.float32([[1, -italic_skew, italic_skew * base_y], [0, 1, 0]])
        m = cv2.warpAffine(m, M, (Wd, Hd), flags=cv2.INTER_LINEAR)
        if sm is not None: sm = cv2.warpAffine(sm, M, (Wd, Hd), flags=cv2.INTER_LINEAR)
    out = np.zeros((Hd, Wd, 4), np.float32)

    def over(col_rgb, alpha):
        nonlocal out
        a = alpha[..., None]; out[..., :3] = np.array(col_rgb, np.float32) * a + out[..., :3] * (1 - a); out[..., 3:4] = a + out[..., 3:4] * (1 - a)
    shape = np.maximum(m, sm) if sm is not None else m
    if sm is not None and fill_alpha == 0: shape = np.clip(sm - m, 0, 1)   # outline-only: shadow/glow of the ring, not a filled ghost
    if glow:
        g = cv2.GaussianBlur(shape, (0, 0), glow["blur"] * S) * glow.get("alpha", 0.6)
        over(rgb(glow.get("colour", fill))[:3], np.clip(g * glow.get("gain", 1.6), 0, 1))
    if shadow:
        shs = [shadow]
        if not shadow.get("single"):
            # + tight contact shadow so small text reads on busy plates (film titles: soft ambient + crisp contact)
            shs.append(dict(blur=max(1.2, size * 0.022), dy=max(1.0, size * 0.018), dx=0, alpha=min(0.9, shadow.get("alpha", 0.6) + 0.15),
                            colour=shadow.get("colour", "#000000")))
        for sd in shs:
            sh = cv2.GaussianBlur(shape, (0, 0), max(0.5, sd.get("blur", 8) * S))
            sh = np.roll(np.roll(sh, int(sd.get("dy", 4) * S), 0), int(sd.get("dx", 0) * S), 1) * sd.get("alpha", 0.6)
            over(rgb(sd.get("colour", "#000000"))[:3], np.clip(sh, 0, 1))
    if sm is not None:
        ring = np.clip(sm - m * fill_alpha, 0, 1) if fill_alpha > 0 else sm * (1 - m) + m * 0
        if fill_alpha == 0: ring = np.clip(sm - m, 0, 1)
        over(rgb(stroke_fill or fill)[:3], ring)
    if fill_alpha > 0:
        if gradient:
            top, bot = np.array(rgb(gradient[0])[:3]), np.array(rgb(gradient[1])[:3])
            ys = np.linspace(0, 1, Hd)[:, None, None]; col = top * (1 - ys) + bot * ys
            a = (m * fill_alpha)[..., None]; out[..., :3] = col * a + out[..., :3] * (1 - a); out[..., 3:4] = a + out[..., 3:4] * (1 - a)
        else:
            over(rgb(fill)[:3], m * fill_alpha)
    out[..., :3] *= 1  # already premultiplied by construction (colour*alpha over)
    axp = {"left": pad, "center": pad + width / 2, "right": pad + width}[ax]
    ayp = {"baseline": base_y, "center": pad + (asc + desc) / 2, "top": pad, "capcenter": base_y - asc * 0.36}[ay]
    sp = Sprite(out, axp, ayp, S); sp.text_w = width / S; sp.asc = asc / S
    sp.is_text, sp.fill, sp.label = True, fill if fill_alpha > 0 else (stroke_fill or fill), text   # readability guard reads these
    sp.outline = fill_alpha <= 0
    TEXT_SPRITES.append(sp)                                    # base sprites: the readability guard may re-ink them in place
    return sp


def text_width(text, fpath, size, wght=700, tracking=0.0, wdth=None):
    f = font(fpath, size * 4, wght, wdth, min(96, max(12, size * 0.5))); return (sum(f.getlength(c) for c in text) + tracking * size * 4 * max(0, len(text) - 1)) / 4


def mask_sprite(mask, colour, S, ax=None, ay=None, alpha=1.0):
    """float mask (0..1) at output resolution -> coloured premultiplied sprite."""
    c = np.array(rgb(colour)[:3], np.float32); a = (mask * alpha)[..., None]
    return Sprite(np.concatenate([c * a, a], -1), ax, ay, S)


def canvas_mask(wd, hd, S, ss=2):
    """blank supersampled uint8 mask for cv2 AA drawing; returns (img, k) where k = px per design px."""
    k = S * ss; return np.zeros((int(hd * k), int(wd * k)), np.uint8), k


def finish_mask(img, ss=2):
    if ss > 1: img = cv2.resize(img, (img.shape[1] // ss, img.shape[0] // ss), interpolation=cv2.INTER_AREA)
    return img.astype(np.float32) / 255


def shadow_of(sp, blur, alpha, colour="#000000", dx=0, dy=0, spread=1.0):
    """Soft drop shadow sprite of another sprite (same anchor), offset in design px."""
    S = sp.scale; pad = int(blur * S * 3 + abs(dx) * S + abs(dy) * S)
    a = np.pad(sp.a[..., 3], pad)
    a = cv2.GaussianBlur(a, (0, 0), max(0.5, blur * S)) * alpha
    a = np.roll(np.roll(a, int(dy * S), 0), int(dx * S), 1)
    return mask_sprite(np.clip(a * spread, 0, 1), colour, S, sp.ax + pad, sp.ay + pad)


def rounded_rect_mask(w, h, r, S, ss=3):
    img = Image.new("L", (int(w * S * ss), int(h * S * ss)), 0)
    ImageDraw.Draw(img).rounded_rectangle([0, 0, img.width - 1, img.height - 1], int(r * S * ss), fill=255)
    return np.asarray(img.resize((int(w * S), int(h * S)), Image.LANCZOS), np.float32) / 255


def image_card(img_bgr, w, h, S, radius=18, border=0, border_col="#ffffff", thickness=0, thick_col="#dddddd"):
    """Photo card (cover-cropped), rounded, optional paper border and a 'slab' thickness edge (Durniev 563.8)."""
    tw, th = int((w + 2 * border) * S), int((h + 2 * border) * S)
    ih, iw = img_bgr.shape[:2]; sc = max(w * S / iw, h * S / ih)
    im = cv2.resize(img_bgr, (int(iw * sc + 1), int(ih * sc + 1)), interpolation=cv2.INTER_AREA)
    oy, ox = (im.shape[0] - int(h * S)) // 2, (im.shape[1] - int(w * S)) // 2
    im = im[oy:oy + int(h * S), ox:ox + int(w * S)][..., ::-1].astype(np.float32) / 255
    out = np.zeros((th + int(thickness * S), tw + int(thickness * S), 4), np.float32)
    outer = rounded_rect_mask(w + 2 * border, h + 2 * border, radius + border * 0.6, S)
    if thickness:
        tc = np.array(rgb(thick_col)[:3], np.float32)
        for k in range(int(thickness * S), 0, -1):
            a = outer[..., None]; reg = out[k:k + th, k:k + tw]
            reg[..., :3] = tc * a * (0.82 + 0.18 * k / (thickness * S)) + reg[..., :3] * (1 - a); reg[..., 3:4] = a + reg[..., 3:4] * (1 - a)
    reg = out[:th, :tw]; a = outer[..., None]; bc = np.array(rgb(border_col)[:3], np.float32)
    reg[..., :3] = bc * a + reg[..., :3] * (1 - a); reg[..., 3:4] = a + reg[..., 3:4] * (1 - a)
    inner = rounded_rect_mask(w, h, radius, S)[..., None]
    b = int(border * S); r2 = reg[b:b + im.shape[0], b:b + im.shape[1]]
    r2[..., :3] = im[:r2.shape[0], :r2.shape[1]] * inner[:r2.shape[0], :r2.shape[1]] + r2[..., :3] * (1 - inner[:r2.shape[0], :r2.shape[1]])
    return Sprite(out, None, None, S)


# ------------------------------------------------------------------ scene
class Layer:
    def __init__(self, sprite, props, z=0, name="", blur_ok=True):
        self.sprite = sprite          # Sprite or callable(t) -> Sprite
        self.props = props            # callable(t) -> dict
        self.z = z; self.name = name; self.blur_ok = blur_ok


class Scene:
    def __init__(self, dur, fps=60, W=3840, H=2160, persp=1600, shutter_deg=240, samples=8):
        self.dur, self.fps, self.W, self.H = dur, fps, W, H
        self.S = W / GW; self.persp = persp; self.shutter = shutter_deg / 360.0; self.samples = samples
        self.layers = []; self.cues = []; self.post = None

    def add(self, sprite, props, z=0, name="", blur_ok=True, front=False):
        """front=True: layer stays IN FRONT of her when the graphic is behind_model (small labels must stay readable)."""
        L = Layer(sprite, props, z, name, blur_ok); L.front = front; self.layers.append(L); return L

    def frame_split(self, t):
        """(behind, front) accumulations; front is None when no layer is marked front."""
        fr = [l for l in self.layers if getattr(l, "front", False)]
        if not fr: return self.frame(t), None
        keep = self.layers
        try:
            self.layers = [l for l in keep if not getattr(l, "front", False)]; b = self.frame(t)
            self.layers = fr; f = self.frame(t)
        finally:
            self.layers = keep
        return b, f

    def cue(self, t, kind, note=""):
        self.cues.append({"t": round(t, 3), "type": kind, "note": note})

    # --- geometry
    def _H(self, sp, p):
        """3x3 homography sprite px -> output px."""
        S = self.S; k = 1.0 / sp.scale  # sprite px -> design px
        s = p.get("s", 1.0); sx, sy = s * p.get("sx", 1.0), s * p.get("sy", 1.0)
        A = np.array([[k * sx, 0, -sp.ax * k * sx], [0, k * sy, -sp.ay * k * sy], [0, 0, 1]], np.float64)  # local design coords centred on anchor
        rz, ry, rx = math.radians(p.get("rz", 0)), math.radians(p.get("ry", 0)), math.radians(p.get("rx", 0))
        Rz = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
        if ry or rx:
            Ry = np.array([[math.cos(ry), 0, math.sin(ry)], [0, 1, 0], [-math.sin(ry), 0, math.cos(ry)]])
            Rx = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
            R = Ry @ Rx @ Rz; f = self.persp
            # project plane point (u,v,0): X = R[:,0]u + R[:,1]v ; screen = f*X/(f+Z)
            P = np.array([[f * R[0, 0], f * R[0, 1], 0], [f * R[1, 0], f * R[1, 1], 0], [R[2, 0], R[2, 1], f]])
            P = P / f
            M = P
        else:
            M = Rz
        T = np.array([[S, 0, p.get("x", 0) * S], [0, S, p.get("y", 0) * S], [0, 0, 1]])
        return T @ M @ A

    def _draw(self, acc, sp, p, roi):
        op = p.get("op", 1.0)
        if op <= 0.001: return
        Hm = self._H(sp, p)
        corners = np.array([[0, 0, 1], [sp.w, 0, 1], [sp.w, sp.h, 1], [0, sp.h, 1]], np.float64).T
        c = Hm @ corners; c = c[:2] / c[2]
        bl = p.get("blur", 0) * self.S
        pad = int(bl * 3) + 2
        x0, y0 = int(max(math.floor(c[0].min()) - pad, roi[0])), int(max(math.floor(c[1].min()) - pad, roi[1]))
        x1, y1 = int(min(math.ceil(c[0].max()) + pad, roi[2])), int(min(math.ceil(c[1].max()) + pad, roi[3]))
        if x1 <= x0 or y1 <= y0: return
        Tm = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], np.float64) @ Hm
        is_aff = abs(Tm[2, 0]) < 1e-12 and abs(Tm[2, 1]) < 1e-12
        if is_aff:
            w = cv2.warpAffine(sp.a, (Tm[:2] / Tm[2, 2]).astype(np.float32), (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        else:
            w = cv2.warpPerspective(sp.a, Tm.astype(np.float32), (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        if bl > 0.3: w = cv2.GaussianBlur(w, (0, 0), bl)
        if op < 1: w = w * op
        dst = acc[y0:y1, x0:x1]
        dst *= (1 - w[..., 3:4]); dst += w

    def _bbox(self, sp, p):
        Hm = self._H(sp, p); corners = np.array([[0, 0, 1], [sp.w, 0, 1], [sp.w, sp.h, 1], [0, sp.h, 1]], np.float64).T
        c = Hm @ corners; c = c[:2] / c[2]; return c

    def frame(self, t):
        """Premultiplied float32 RGBA at output size, plus the dirty bbox."""
        acc = np.zeros((self.H, self.W, 4), np.float32); roi = (0, 0, self.W, self.H)
        dt = self.shutter / self.fps
        for L in sorted(self.layers, key=lambda l: l.z):
            p = L.props(t)
            if p is None or p.get("op", 1) <= 0.001:
                # it may still be visible inside the shutter window
                if p is None: continue
            sp = L.sprite(t) if callable(L.sprite) else L.sprite
            if sp is None: continue
            moving = False
            if L.blur_ok and self.samples > 1:
                pa, pb = L.props(t - dt / 2), L.props(t + dt / 2)
                if pa and pb:
                    ca, cb = self._bbox(sp, pa), self._bbox(sp, pb)
                    moving = float(np.abs(ca - cb).max()) > 1.5 or abs(pa.get("op", 1) - pb.get("op", 1)) > 0.05
            if moving:
                # adaptive sample count: one sample per ~3 output px of travel inside the shutter (no visible stepping)
                disp = float(np.abs(ca - cb).max())
                n = int(min(48, max(self.samples, math.ceil(disp / 3.0))))
                pks = [L.props(t + (k + 0.5) / n * dt - dt / 2) for k in range(n)]
                # accumulate in a buffer the size of the swept bbox only (round 3: was a full 4K float buffer per moving layer)
                bbs = [self._bbox(sp, pk) for pk in pks if pk]
                if not bbs: continue
                allc = np.hstack(bbs); bl = max((pk.get("blur", 0) for pk in pks if pk), default=0) * self.S; pad = int(bl * 3) + 3
                X0, Y0 = int(max(0, math.floor(allc[0].min()) - pad)), int(max(0, math.floor(allc[1].min()) - pad))
                X1, Y1 = int(min(self.W, math.ceil(allc[0].max()) + pad)), int(min(self.H, math.ceil(allc[1].max()) + pad))
                if X1 <= X0 or Y1 <= Y0: continue
                tmp = np.zeros((Y1 - Y0, X1 - X0, 4), np.float32)
                for pk in pks:
                    if pk: self._draw_add(tmp, sp, pk, (X0, Y0, X1, Y1), 1.0 / n, off=(X0, Y0))
                dst = acc[Y0:Y1, X0:X1]; dst *= (1 - tmp[..., 3:4]); dst += tmp
            else:
                self._draw(acc, sp, p, roi)
        if self.post: acc = self.post(t, acc)
        return acc

    def _draw_add(self, tmp, sp, p, roi, wgt, off=(0, 0)):
        """additive (for motion blur averaging); tmp covers roi, its (0, 0) = output px `off`"""
        op = p.get("op", 1.0)
        if op <= 0.001: return
        Hm = self._H(sp, p)
        corners = np.array([[0, 0, 1], [sp.w, 0, 1], [sp.w, sp.h, 1], [0, sp.h, 1]], np.float64).T
        c = Hm @ corners; c = c[:2] / c[2]
        bl = p.get("blur", 0) * self.S; pad = int(bl * 3) + 2
        x0, y0 = int(max(math.floor(c[0].min()) - pad, roi[0])), int(max(math.floor(c[1].min()) - pad, roi[1]))
        x1, y1 = int(min(math.ceil(c[0].max()) + pad, roi[2])), int(min(math.ceil(c[1].max()) + pad, roi[3]))
        if x1 <= x0 or y1 <= y0: return
        Tm = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], np.float64) @ Hm
        if abs(Tm[2, 0]) < 1e-12 and abs(Tm[2, 1]) < 1e-12:
            w = cv2.warpAffine(sp.a, (Tm[:2] / Tm[2, 2]).astype(np.float32), (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
        else:
            w = cv2.warpPerspective(sp.a, Tm.astype(np.float32), (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
        if bl > 0.3: w = cv2.GaussianBlur(w, (0, 0), bl)
        tmp[y0 - off[1]:y1 - off[1], x0 - off[0]:x1 - off[0]] += w * (op * wgt)


# ------------------------------------------------------------------ output
class Writer:
    """ProRes 4444 with alpha (straight alpha, yuva444p10le) via ffmpeg; or PNG sequence when path ends with '/'."""
    def __init__(self, path, W, H, fps, encoder="prores_ks"):
        self.path, self.W, self.H = path, W, H
        self.png = path.endswith("/")
        if self.png:
            os.makedirs(path, exist_ok=True); self.n = 0; return
        args = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (W, H),
                "-r", str(fps), "-i", "-", "-threads", "4"]
        if encoder == "prores_videotoolbox":
            args += ["-c:v", "prores_videotoolbox", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
        else:
            args += ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "8", "-vendor", "apl0"]
        args += [path]
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE)

    def write(self, prem):
        a = prem[..., 3:4]
        rgbv = np.divide(prem[..., :3], a, out=np.zeros_like(prem[..., :3]), where=a > 1e-5)
        o = np.concatenate([np.clip(rgbv, 0, 1), np.clip(a, 0, 1)], -1)
        o = (o * 255 + 0.5).astype(np.uint8)
        if self.png:
            cv2.imwrite(os.path.join(self.path, "%06d.png" % self.n), cv2.cvtColor(o, cv2.COLOR_RGBA2BGRA)); self.n += 1
        else:
            self.p.stdin.write(o.tobytes())

    def close(self):
        if not self.png:
            self.p.stdin.close(); self.p.wait()
            if self.p.returncode: raise RuntimeError("ffmpeg failed")


_JOB = {}


def _to_u8(prem):
    """straight-alpha uint8; only the non-empty bbox is converted (round 3: a 4K frame is mostly empty)."""
    out = np.zeros(prem.shape, np.uint8)
    a0 = prem[::8, ::8, 3] > 1e-5
    if not a0.any() and not (prem[..., 3] > 1e-5).any(): return out
    if a0.any():
        ys = np.nonzero(a0.any(1))[0]; xs = np.nonzero(a0.any(0))[0]
        y0, y1 = max(0, (ys[0] - 1) * 8), min(prem.shape[0], (ys[-1] + 2) * 8); x0, x1 = max(0, (xs[0] - 1) * 8), min(prem.shape[1], (xs[-1] + 2) * 8)
    else:
        y0, y1, x0, x1 = 0, prem.shape[0], 0, prem.shape[1]
    r = prem[y0:y1, x0:x1]; a = r[..., 3:4]
    rgbv = np.divide(r[..., :3], a, out=np.zeros_like(r[..., :3]), where=a > 1e-5)
    o = np.concatenate([np.clip(rgbv, 0, 1), np.clip(a, 0, 1)], -1)
    out[y0:y1, x0:x1] = (o * 255 + 0.5).astype(np.uint8)
    return out


_FCACHE = {"sig": None, "b": None, "f": None, "split": None}


def _signature(sc, t):
    """everything that decides the scene pixels at t (sprite objects + props at t and over the shutter). Equal signature
    = identical scene frame -> reuse (held graphics: most frames of a hold). Sprite objects are kept in the signature so a
    freed sprite's id can never be recycled into a false hit."""
    dt = sc.shutter / sc.fps; sig = []
    for L in sc.layers:
        sp = L.sprite(t) if callable(L.sprite) else L.sprite
        p = L.props(t)
        if p is None or sp is None: sig.append(None); continue
        pa, pb = L.props(t - dt / 2), L.props(t + dt / 2)
        sig.append((sp, tuple(sorted(p.items())), pa and tuple(sorted(pa.items())), pb and tuple(sorted(pb.items()))))
    return sig


def _same(a, b):
    if a is None or b is None or len(a) != len(b): return False
    for x, y in zip(a, b):
        if x is None or y is None:
            if x is not y: return False
            continue
        if x[0] is not y[0] or x[1:] != y[1:]: return False
    return True


def _scene_frames(sc, t, split):
    sig = _signature(sc, t)
    if _same(sig, _FCACHE["sig"]) and _FCACHE["split"] == split:
        b = _FCACHE["b"]; f = _FCACHE["f"]
        return b.copy(), (None if f is None else f.copy())
    if split: b, f = sc.frame_split(t)
    else: b, f = sc.frame(t), None
    _FCACHE.update(sig=sig, b=b.copy(), f=None if f is None else f.copy(), split=split)
    return b, f


def _frame_with_hook(sc, hook, i):
    if not hook: return _scene_frames(sc, i / sc.fps, False)[0]
    b, f = _scene_frames(sc, i / sc.fps, True)
    if getattr(hook, "full", False): return hook(i, b, f)        # platefx: warps/matches front layers too
    b = hook(i, b)
    if f is not None: b = f + b * (1 - f[..., 3:4])
    return b


ENV_IN_FRAMES = 12      # 2026-11-23 Sakura audit: G01/G02 popped 0 -> 60-70 % alpha in one frame
ENV_OUT_FRAMES = 18     # 2026-11-23 Sakura audit: 13 of 23 graphics were cut off by `dur` mid-out (chapter-word up to 100 %)
EDGE_ALPHA_MAX = 0.02   # render fails when the first or last frame is more visible than this


def master_env(i, n, n_in=ENV_IN_FRAMES, n_out=ENV_OUT_FRAMES, i0=0, i1=None):
    """Engine-wide in/out guarantee on top of every template's own animation (all recipes). i0 / i1 = first / last frame
    that has any content (templates start at t0 > 0, or finish their own out early). Eased 0 -> 1 over n_in frames from
    i0 (frame i0 itself = 0, so a template that starts at full opacity can't pop) and eased 1 -> 0 over n_out frames
    ending at i1 (frame i1 = exactly 0; the file's last frame is 0). A template whose out is truncated by `dur` now always
    lands at 0 inside `dur`."""
    i1 = n - 1 if i1 is None else i1
    span = i1 - i0 + 1
    if span <= 2 or i < i0 or i > i1: return 0.0
    n_in = max(2, min(n_in, span // 3)); n_out = max(2, min(n_out, span // 3))
    k = i - i0
    a = ease("sine.inOut", k / float(n_in)) if k < n_in else 1.0
    j = i1 - i
    b = ease("sine.inOut", j / float(n_out - 1)) if j < n_out - 1 else 1.0
    return a * b


def content_span(scene, n, thr=0.004, W=480):
    """(first, last) frame index with any visible pixel, probed on a low-res single-sample render."""
    sv = (scene.W, scene.H, scene.S, scene.samples)
    scene.W, scene.H, scene.S, scene.samples = W, int(round(W * 9 / 16)), W / GW, 1
    try:
        has = lambda i: float(scene.frame(i / scene.fps)[..., 3].max()) > thr
        i0 = next((i for i in range(n) if has(i)), 0)
        i1 = next((i for i in range(n - 1, i0, -1) if has(i)), n - 1)
    finally:
        scene.W, scene.H, scene.S, scene.samples = sv
    return i0, i1


def _work(i):
    sc, hook = _JOB["scene"], _JOB["hook"]
    fr = _frame_with_hook(sc, hook, i)
    if _JOB.get("env", True):
        e = master_env(i, _JOB["n"], getattr(sc, "env_in_frames", ENV_IN_FRAMES), getattr(sc, "env_out_frames", ENV_OUT_FRAMES), *_JOB["span"])
        if e < 1.0: fr = fr * np.float32(e)
    return _to_u8(fr).tobytes()


def render(scene, path, frame_hook=None, encoder="prores_ks", log=None, workers=None):
    """Frames are pure functions of t, so they render in parallel (fork, ordered imap) and stream to one ffmpeg.
    Every frame gets the master in/out envelope (master_env; scene.master_env = False opts out, e.g. a full-screen insert
    that must cut hard), and the render FAILS when the first or last frame's max alpha > EDGE_ALPHA_MAX."""
    import time, multiprocessing as mp
    wr = Writer(path, scene.W, scene.H, scene.fps, encoder); t0 = time.time()
    n = int(round(scene.dur * scene.fps))
    workers = workers or max(1, min(6, (os.cpu_count() or 4) - 4))
    _JOB["scene"], _JOB["hook"], _JOB["n"], _JOB["env"] = scene, frame_hook, n, getattr(scene, "master_env", True)
    _JOB["span"] = content_span(scene, n) if _JOB["env"] else (0, n - 1)
    scene.content_span = list(_JOB["span"])
    edge = {}

    def _edge(i, b):
        if i == 0 or i == n - 1:
            edge[i] = float(np.frombuffer(b, np.uint8)[3::4].max()) / 255.0
    if workers > 1:
        with mp.get_context("fork").Pool(workers) as pool:
            for i, b in enumerate(pool.imap(_work, range(n), chunksize=6)):   # contiguous frames per worker: the hold cache hits
                _edge(i, b)
                if wr.png:
                    o = np.frombuffer(b, np.uint8).reshape(scene.H, scene.W, 4)
                    cv2.imwrite(os.path.join(wr.path, "%06d.png" % wr.n), cv2.cvtColor(o, cv2.COLOR_RGBA2BGRA)); wr.n += 1
                else:
                    wr.p.stdin.write(b)
    else:
        for i in range(n):
            b = _work(i); _edge(i, b)
            if wr.png:
                o = np.frombuffer(b, np.uint8).reshape(scene.H, scene.W, 4)
                cv2.imwrite(os.path.join(wr.path, "%06d.png" % wr.n), cv2.cvtColor(o, cv2.COLOR_RGBA2BGRA)); wr.n += 1
            else:
                wr.p.stdin.write(b)
    wr.close()
    scene.edge_alpha = {"first": round(edge.get(0, 0.0), 4), "last": round(edge.get(n - 1, 0.0), 4)}
    if _JOB["env"] and max(edge.values() or [0.0]) > EDGE_ALPHA_MAX:
        raise RuntimeError("gfx render FAILED edge-alpha check: first %.3f last %.3f > %.2f (graphic would pop in/out)" %
                           (scene.edge_alpha["first"], scene.edge_alpha["last"], EDGE_ALPHA_MAX))
    if log: log("rendered %d frames in %.1fs (%d workers), edge alpha %s, content frames %s" % (n, time.time() - t0, workers, scene.edge_alpha, scene.content_span))
    return n, time.time() - t0


# ------------------------------------------------------------------ helpers used by templates
def wiped(sp, frac, direction="l2r", soft=0.06):
    """Reveal a sprite progressively (mask ramp). frac 0..1; soft = edge width as fraction of the sprite width."""
    if frac >= 1: return sp
    if frac <= 0: return None
    n = sp.w if direction in ("l2r", "r2l") else sp.h
    x = np.linspace(0, 1, n, dtype=np.float32)
    if direction in ("r2l", "b2t"): x = 1 - x
    m = np.clip((frac * (1 + soft) - x) / soft, 0, 1)
    m = m[None, :, None] if direction in ("l2r", "r2l") else m[:, None, None]
    o = Sprite(sp.a * m, sp.ax, sp.ay, sp.scale)
    for k in ("is_text", "fill", "label", "asc", "text_w"):
        if hasattr(sp, k): setattr(o, k, getattr(sp, k))
    return o


def path_mask(points, width, S, frac=1.0, closed=False, ss=2, pad=8, cap=True):
    """Anti-aliased stroke along a polyline (design px), drawn up to `frac` of its length (draw-on). Returns (mask, x0, y0)
    where (x0, y0) is the design-px origin of the mask."""
    pts = np.array(points, np.float64)
    if closed: pts = np.vstack([pts, pts[:1]])
    seglen = np.hypot(*np.diff(pts, axis=0).T); L = seglen.sum(); want = L * clamp(frac)
    out = [pts[0]]; acc = 0
    for i, sl in enumerate(seglen):
        if acc + sl <= want: out.append(pts[i + 1]); acc += sl
        else:
            r = (want - acc) / sl if sl else 0; out.append(pts[i] + (pts[i + 1] - pts[i]) * r); break
    out = np.array(out)
    x0, y0 = pts[:, 0].min() - pad - width, pts[:, 1].min() - pad - width
    x1, y1 = pts[:, 0].max() + pad + width, pts[:, 1].max() + pad + width
    k = S * ss
    img = np.zeros((int((y1 - y0) * k) + 1, int((x1 - x0) * k) + 1), np.uint8)
    if len(out) >= 2 and want > 0:
        q = ((out - [x0, y0]) * k * 16).astype(np.int32)
        cv2.polylines(img, [q], False, 255, max(1, int(width * k)), cv2.LINE_AA, shift=4)
        if cap:
            for e in (q[0], q[-1]): cv2.circle(img, tuple(int(v) for v in e), max(1, int(width * k / 2)), 255, -1, cv2.LINE_AA, shift=4)
    return finish_mask(img, ss), x0, y0


def poly_mask(points, S, ss=3, pad=4):
    pts = np.array(points, np.float64)
    x0, y0 = pts[:, 0].min() - pad, pts[:, 1].min() - pad; x1, y1 = pts[:, 0].max() + pad, pts[:, 1].max() + pad
    k = S * ss
    img = np.zeros((int((y1 - y0) * k) + 1, int((x1 - x0) * k) + 1), np.uint8)
    q = ((pts - [x0, y0]) * k * 16).astype(np.int32)
    cv2.fillPoly(img, [q], 255, cv2.LINE_AA, shift=4)
    return finish_mask(img, ss), x0, y0


def circle_mask(r, S, ring=0.0, ss=3, pad=4):
    """filled disc (ring=0) or ring of width `ring` design px. Centre at (r+pad, r+pad) design px."""
    k = S * ss; n = int((2 * r + 2 * pad) * k) + 1
    img = np.zeros((n, n), np.uint8); c = (int((r + pad) * k * 16),) * 2
    if ring > 0: cv2.circle(img, c, int((r - ring / 2) * k * 16), 255, max(1, int(ring * k)), cv2.LINE_AA, shift=4)
    else: cv2.circle(img, c, int(r * k * 16), 255, -1, cv2.LINE_AA, shift=4)
    return finish_mask(img, ss)


def pin_mask(h, S, hole=0.36, ss=3):
    """map pin (teardrop) of height h design px, with a round hole; anchor = tip (bottom centre)."""
    r = h * 0.36; cx, cy = r + 4, r + 4
    k = S * ss; W, Hh = int((2 * r + 8) * k), int((h + 8) * k)
    img = np.zeros((Hh, W), np.uint8)
    cv2.circle(img, (int(cx * k * 16), int(cy * k * 16)), int(r * k * 16), 255, -1, cv2.LINE_AA, shift=4)
    tip = (cx, 4 + h); a = np.radians(35)
    pts = np.array([[cx - r * np.cos(a), cy + r * np.sin(a)], [cx + r * np.cos(a), cy + r * np.sin(a)], tip]) * k * 16
    cv2.fillPoly(img, [pts.astype(np.int32)], 255, cv2.LINE_AA, shift=4)
    if hole: cv2.circle(img, (int(cx * k * 16), int(cy * k * 16)), int(r * hole * k * 16), 0, -1, cv2.LINE_AA, shift=4)
    m = finish_mask(img, ss)
    return m, cx * S, (4 + h) * S


def heart_mask(size, S, ss=3):
    t = np.linspace(0, 2 * np.pi, 200)
    x = 16 * np.sin(t) ** 3; y = -(13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t))
    pts = np.stack([x, y], 1) * size / 34 + size / 2 + 4
    m, x0, y0 = poly_mask(pts, S, ss, pad=4)
    return m


def check_mask(size, S, frac=1.0, width=None):
    pts = [[0.12 * size, 0.55 * size], [0.40 * size, 0.80 * size], [0.90 * size, 0.22 * size]]
    return path_mask(pts, width or size * 0.13, S, frac)


def const(**kw):
    return lambda t: dict(kw)


def scrim_sprite(w, h, S, colour, alpha=0.35):
    """Feathered darkening ellipse (NOT a plate: no edge, no shape you can see) behind a text block on a busy/bright plate
    (r183 'darken ~30 % under the title')."""
    m = np.zeros((max(8, int(h * S / 4)), max(8, int(w * S / 4))), np.float32)
    cv2.ellipse(m, (m.shape[1] // 2, m.shape[0] // 2), (int(m.shape[1] * 0.30), int(m.shape[0] * 0.26)), 0, 0, 360, 1.0, -1)
    m = cv2.GaussianBlur(m, (0, 0), min(m.shape) * 0.12, borderType=cv2.BORDER_CONSTANT); m = m / max(m.max(), 1e-6)
    m *= np.outer(np.sin(np.linspace(0, np.pi, m.shape[0])), np.sin(np.linspace(0, np.pi, m.shape[1])))  # guaranteed 0 at every edge: no visible box
    m = cv2.resize(m, (int(w * S), int(h * S)))
    return mask_sprite(m, colour, S, alpha=alpha)


# ------------------------------------------------------------------ line breaking by meaning (round 2)
FUNC_WORDS = set("a an the in on at of to for and or with from by into onto as but is was are".split())


def name_units(text, names=()):
    """Split into unbreakable units: known names ("Tel Aviv", "Carmel Market") and runs of Capitalised words stay whole."""
    words = text.split(); units, i = [], 0
    low = [n.lower().split() for n in sorted(names, key=lambda n: -len(n.split())) if n.strip()]
    while i < len(words):
        hit = None
        for n in low:
            if [w.lower().strip(".,!?") for w in words[i:i + len(n)]] == n: hit = len(n); break
        if hit is None:
            j = i
            # Capitalised run (mid-sentence) = a name; ALL-CAPS text gives no case signal -> names list only
            while j + 1 < len(words) and words[j][:1].isupper() and words[j + 1][:1].isupper() and not words[j].isupper() and not words[j + 1].isupper() \
                    and words[j].lower() not in FUNC_WORDS and words[j + 1].lower() not in FUNC_WORDS:
                j += 1
            hit = j - i + 1
        units.append(" ".join(words[i:i + hit])); i += hit
    return units


AUX_WORDS = {"was", "is", "were", "are", "has", "had", "have", "will", "can", "did", "does"}


def break_lines(text, width_fn, max_w, names=(), max_lines=3):
    """Best line split by meaning: never inside a name unit, never a line ending on a function word ("IN", "OF"),
    no one-word orphan when avoidable, then the most balanced widths under max_w. Returns list of lines."""
    units = name_units(text, names)
    if width_fn(text) <= max_w or len(units) == 1: return [text]
    best, best_cost = None, 1e18
    import itertools
    n = len(units)
    for k in range(1, min(max_lines, n)):
        for cuts in itertools.combinations(range(1, n), k):
            parts = [" ".join(units[a:b]) for a, b in zip((0,) + cuts, cuts + (n,))]
            ws = [width_fn(p) for p in parts]
            cost = (max(ws) - min(ws)) + sum(20 * min(max(0, w - max_w), 0.12 * max_w) + 3000 * max(0, w - 1.12 * max_w) for w in ws) + 400 * k   # meaning beats a small (<=12 %) overflow
            for p in parts[:-1]:
                if p.split()[-1].lower().strip(".,") in FUNC_WORDS: cost += 5000          # dangling preposition / article
            if len(parts[-1].split()) == 1 and n > 2: cost += 800                      # orphan
            for a, b in zip(parts[:-1], parts[1:]):
                if b.split()[0].lower() in AUX_WORDS: cost += 2500                     # subject torn from its verb ("TEL AVIV / WAS")
                if b in names or any(b.upper().startswith(nm.upper() + " ") for nm in names if " " in nm): cost -= 300   # a clause starts with its name
            if cost < best_cost: best, best_cost = parts, cost
    return [p.rstrip(" ·|").strip() for p in (best or [text])]   # a separator never ends a line
