#!/usr/bin/env python3
"""render_gfx.py - turn 30_elements/gfx/<G>/spec.json into render.mov (ProRes 4444, alpha) with gfxkit + a template.

  python render_gfx.py <project> G01 [--force] [--preview]                       (normal use)
  python render_gfx.py --spec spec.json --style style_pack.json --out-dir DIR \
         --plate PROXY.mp4 --plate-start S [--size 3840x2160 --fps 60] [--preview]   (tests outside a project)

Spec (CONTRACTS.md gfx) + fields this skill reads:
  recipe            template id = folder in ~/Editor/library/graphics/templates/
  text{...}, data{...}  template fields (each template.json lists them)
  dur               seconds on screen (in + hold + out); template defaults when missing
  layer             over | behind_model | on_surface (on_surface = template places it on pos.surface_y)
  pos{zone, safe, rect?}  zone name or "auto"; rect [x0,y0,x1,y1] in 1920x1080 design px overrides the finder
  plate{f, s}       OPTIONAL raw file id + raw second where the graphic starts (else derived from anchor word / clip)
Writes next to spec.json: render.mov, render.json {hash, timing, zone, sfx_cues, self_check, render_s}.
Cache: hash(spec minus bookkeeping + style pack visual keys + template source + plate range + size/fps); same hash and the
file exists -> nothing is rendered.
"""
import argparse, hashlib, importlib.util, json, os, subprocess, sys, time
import numpy as np, cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import TEMPLATES, EDITOR, spec_hash, abs_lib, MATTE_SCRIPT, SCRATCH
import gfxkit as K
import zones as Z
import platefx as PF
import world as WK

ENGINE_VERSION = "gfxkit-3"   # 3 = master in/out envelope + edge-alpha assertion (2026-11-23)


def load_template(rid):
    p = os.path.join(TEMPLATES, rid, "template.py")
    if not os.path.exists(p): raise SystemExit("no template for recipe %s (have: %s)" % (rid, ", ".join(sorted(os.listdir(TEMPLATES)))))
    spec = importlib.util.spec_from_file_location("tpl_" + rid.replace("-", "_"), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m, hashlib.sha1(open(p, "rb").read()).hexdigest()[:12]


def resolve_plate(P, spec):
    """-> (proxy video path, raw start second) for the shot under the graphic."""
    if spec.get("plate"):
        f, s = spec["plate"]["f"], float(spec["plate"].get("s", 0))
    elif spec.get("anchor", {}).get("word"):
        W = P.words()[spec["anchor"]["word"]]; f, s = W["f"], W["s"] + float(spec["anchor"].get("offset", 0))
    elif spec.get("anchor", {}).get("clip"):
        edl = P.load("20_plan/edl.json"); c = [c for c in edl["clips"] if c["id"] == spec["anchor"]["clip"]][0]
        f = c["f"]; s = P.clip_raw_range(c)[0] + float(spec["anchor"].get("offset", 0))
    else:
        return None, 0.0
    return P.path("50_build/cache/proxy/%s.mp4" % f), s


class Ctx:
    """What a template gets: canvas size, style pack, zone, plate frame, helpers."""
    def __init__(self, style, zone, W, H, fps, plate_img, A):
        self.style, self.zone, self.W, self.H, self.fps = style, zone, W, H, fps
        self.S = W / K.GW; self.pal = style["palette"]; self.mo = style["motion"]; self.world = style.get("world", "editorial")
        self.fonts = {k: abs_lib(v["file"]) for k, v in style["fonts"].items()}
        self.k = K.overshoot_k(self.mo.get("overshoot", 0.04)); self.plate = plate_img; self.A = A
        self.kit = style.get("world_kit") or WK.make_kit(self.world, [], "x"); self.matte_union = None; self.names = []
        self.matte_stack = None; self.matte_stack_step = 3

    # ---- world kit (round 2): the video's own shapes
    def mark(self, size, kind=None): return WK.mark(self.kit, self.pal, size, self.S, kind)
    def rule(self, length, colour=None): return WK.rule(self.kit, self.pal, length, self.S, colour)
    def ornament(self, w, h): return WK.ornament(self.kit, self.pal, w, h, self.S)
    def heart(self, size, colour=None, outline=None): return WK.heart(self.kit, self.pal, size, self.S, colour, outline)

    def lines(self, text, font_key, size, wght, max_w, max_lines=3, tracking=0.0):
        """line breaks by meaning (names whole, no dangling 'in'/'of', no orphan), widths measured with the real font."""
        f = self.fonts[font_key]
        return K.break_lines(text, lambda t: K.text_width(t, f, size, wght, tracking), max_w, getattr(self, "names", []), max_lines)

    def scene(self, dur):
        return K.Scene(dur, self.fps, self.W, self.H, persp=1600, shutter_deg=self.mo.get("shutter_deg", 240), samples=8)

    def accent_for(self, rect=None, min_de=28.0):
        """accent colour unless it melts into the plate under `rect` (CIE76 dE < 28 vs the plate's mean colour there,
        e.g. Sakura periwinkle on Jaffa blue sky) -> then the text colour. Threshold measured on F35 sky (dE 17 = unreadable)."""
        if self.plate is None or rect is None: return self.pal["accent"]
        h, w = self.plate.shape[:2]; x0, y0, x1, y1 = [int(v) for v in (rect[0] * w / 1920, rect[1] * h / 1080, rect[2] * w / 1920, rect[3] * h / 1080)]
        reg = self.plate[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)]
        if reg.size == 0: return self.pal["accent"]
        lab_p = cv2.cvtColor(np.uint8([[reg.reshape(-1, 3).mean(0)]]), cv2.COLOR_BGR2LAB)[0, 0].astype(float)
        r_, g_, b_, _ = K.rgb(self.pal["accent"])
        lab_a = cv2.cvtColor(np.uint8([[[b_ * 255, g_ * 255, r_ * 255]]]), cv2.COLOR_BGR2LAB)[0, 0].astype(float)
        de = float(np.linalg.norm((lab_p - lab_a) * [100 / 255, 1, 1]))
        # + WCAG luminance contrast: a saturated accent over a same-brightness plate fails even with a large hue dE
        lin = lambda c: ((c / 255.0 + 0.055) / 1.055) ** 2.4 if c / 255.0 > 0.04045 else c / 255.0 / 12.92
        bgr = reg.reshape(-1, 3).mean(0); Lp = 0.2126 * lin(bgr[2]) + 0.7152 * lin(bgr[1]) + 0.0722 * lin(bgr[0])
        La = 0.2126 * lin(r_ * 255) + 0.7152 * lin(g_ * 255) + 0.0722 * lin(b_ * 255)
        cr = (max(Lp, La) + 0.05) / (min(Lp, La) + 0.05)
        return self.pal["accent"] if (de >= min_de and cr >= 2.2) else self.pal["text"]

    def text_col_for(self, rect=None):
        """light text on dark plates, dark ink only when the zone is very bright (zone lum from zones.py)."""
        lum = (self.zone or {}).get("lum") or 0.5
        return self.pal["text"] if lum < 0.72 else self.pal["shadow"]


def matte_frames(proxy, s, dur, fps, cache_dir, log=print):
    """Person matte for [s, s+dur) of the plate, one float mask per output frame.
    1) eb-vfx/scripts/matte.py (exists since 2026-11-21): matte.py VIDEO --start S --end E --fps F --out DIR --scale 1920 -> DIR/alpha/%06d.png
    2) else Apple Vision VNGeneratePersonSegmentation (quality 2) on the 1080p proxy (eb-screen-critics/vision.py)."""
    os.makedirs(cache_dir, exist_ok=True)
    n = int(round(dur * fps))
    have = sorted(f for f in os.listdir(cache_dir) if f.endswith(".png"))
    if len(have) >= n and os.path.exists(os.path.join(cache_dir, "source.json")):
        return [os.path.join(cache_dir, f) for f in have[:n]], json.load(open(os.path.join(cache_dir, "source.json")))["by"]
    if os.path.exists(MATTE_SCRIPT) and not os.environ.get("EB_MOTION_FALLBACK_MATTE"):
        # eb-vfx interface (matte.py docstring): <out>/alpha/%06d.png 8-bit, 255 = person, frame i = start + i/fps
        r = subprocess.run([sys.executable, MATTE_SCRIPT, proxy, "--start", "%.3f" % s, "--end", "%.3f" % (s + dur), "--fps", str(fps),
                            "--out", cache_dir, "--scale", "1920"], capture_output=True, text=True)
        ad = os.path.join(cache_dir, "alpha")
        have = sorted(f for f in os.listdir(ad) if f.endswith(".png")) if os.path.isdir(ad) else []
        if r.returncode == 0 and have:
            files = [os.path.join(ad, f) for f in have]
            files += [files[-1]] * max(0, n - len(files))          # hold the last matte if the clip ends early
            json.dump({"by": "eb-vfx/matte.py"}, open(os.path.join(cache_dir, "source.json"), "w"))
            return files[:n], "eb-vfx/matte.py (vision backend)"
        log("eb-vfx matte.py failed (%s) - falling back to Apple Vision" % (r.stderr[-300:] if r.returncode else "no frames"))
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "matte_fallback.py"), proxy, "--start", "%.3f" % s,
                        "--dur", "%.3f" % dur, "--fps", str(fps), "--out", cache_dir], capture_output=True, text=True)
    if r.returncode: raise SystemExit("matte fallback failed: " + r.stderr[-500:])
    json.dump({"by": "apple-vision-person-segmentation-q2"}, open(os.path.join(cache_dir, "source.json"), "w"))
    return [os.path.join(cache_dir, "%06d.png" % k) for k in range(n)], "apple-vision-person-segmentation-q2"


def add_scrim(scene, spec, meta, ctx, zone):
    """Busy or bright plate under the text -> one feathered darkening layer under the whole graphic (not a plate, G6).
    Threshold: zone busy > 0.30 or luma > 0.55 (measured on Sakura F36 flowers wall: busy 0.41 made the 24 px subline unreadable)."""
    # round 3: the legibility guard (composite-measured: re-ink -> local shade -> outline) replaces the blanket scrim; a scrim
    # under the whole block made dark re-inking impossible on white walls. Only an explicit spec.scrim: true adds it.
    if spec.get("scrim") is not True or not zone: return
    if (spec.get("pos") or {}).get("quad") or spec.get("insert"): return          # paint on a wall / full-screen insert: no darkening
    busy, lum = zone.get("busy") or 0, zone.get("lum") or 0
    if spec.get("scrim") is not True and busy <= 0.30 and lum <= 0.55: return
    T = getattr(scene, "timing", {}); th = T.get("hold_mid", scene.dur / 2)
    a = scene.frame(th)[..., 3]
    ys, xs = np.where(a > 0.05)
    if len(xs) == 0: return
    S = ctx.S; x0, x1, y0, y1 = xs.min() / S, xs.max() / S, ys.min() / S, ys.max() / S
    w, h = (x1 - x0) * 1.5 + 160, (y1 - y0) * 1.9 + 160
    sp = K.scrim_sprite(w, h, S, ctx.pal["shadow"], alpha=0.42 if (busy > 0.4 or lum > 0.65) else 0.32)
    i0, i1 = T.get("in", [0, 0.4]); o0, o1 = T.get("out", [scene.dur - 0.4, scene.dur])
    env = lambda t: K.seg(t, i0, max(0.2, (i1 - i0) * 0.7), "power2.out") * (1 - K.seg(t, o0, max(0.2, o1 - o0), "power2.in"))
    scene.add(sp, lambda t: dict(x=(x0 + x1) / 2, y=(y0 + y1) / 2, op=env(t)) if env(t) > 0.001 else None, z=-100, name="scrim", blur_ok=False)
    scene.scrim = {"busy": busy, "lum": lum}


def grab(proxy, t):
    b = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", "%.3f" % t, "-i", proxy, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                       capture_output=True).stdout
    return cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR) if b else None


CPS = 17.0   # Netflix Timed Text Style Guide (children 17 cps; graphics compete with subs + picture) - same number as eb-gfx-critics
READ_PAD = 0.6
def _span_max():
    """SPAN_MAX table read (not imported: no side effects in the render process) from eb-gfx-critics/critics.py - one source."""
    import ast
    try:
        src = open(os.path.expanduser("~/.claude/skills/eb-gfx-critics/scripts/critics.py"), encoding="utf-8").read()
        for node in ast.parse(src).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "SPAN_MAX": return ast.literal_eval(node.value)
    except Exception:
        pass
    return {}


SPAN_MAX = _span_max()


def spec_chars(spec):
    tx = spec.get("text", {}) or {}
    return sum(len(str(v)) for k, v in tx.items() if isinstance(v, str))


def timing_guard(spec, meta):
    """reading speed (17 cps + 0.6 s) vs the hold, and the reference max span (+10 %); adjusts spec.dur, returns a note."""
    dur = float(spec.get("dur") or meta.get("dur", 4.0)); note = {}
    need = spec_chars(spec) / CPS + READ_PAD + 0.9          # + in/out animation time
    if dur < need and not spec.get("dur_fixed"):
        note["extended_for_reading"] = [round(dur, 2), round(need, 2)]; dur = need
    mx = SPAN_MAX.get(spec["recipe"])
    if mx and dur > mx[0] * 1.1 and not spec.get("dur_fixed"):
        note["clamped_to_reference"] = [round(dur, 2), mx[0], mx[1]]; dur = mx[0]
    spec["dur"] = round(dur, 3)
    return note


def _lowres(scene, t, keep=None, W=960):
    """render the scene at W px wide (one sample, no motion blur) - for measuring only; restores the scene."""
    sv = (scene.W, scene.H, scene.S, scene.samples, scene.layers)
    scene.W, scene.H, scene.S, scene.samples = W, int(round(W * 9 / 16)), W / K.GW, 1
    if keep is not None: scene.layers = [l for l in scene.layers if l in keep]
    try:
        return scene.frame_split(t)
    finally:
        scene.W, scene.H, scene.S, scene.samples, scene.layers = sv


def _base_sprite(L, t):
    sp = L.sprite(t) if callable(L.sprite) else L.sprite
    return sp


class Legibility:
    """Round 3 readability guard: measures the RENDERED composite over the real plate at 5 hold frames (legibility.py, the
    same definition the critic uses) and fixes failing lines in this order, re-measuring after every step:
      1. re-ink the line with the pack ink that contrasts the local plate best (text / shadow / paper / main)
      2. soft local shade: a wide feathered glow of the glyph shapes in the contrasting pack colour (darkens / lightens the
         PLATE right around the letters; no edge, no box; alpha <= 0.62)
      3. tight outline tuned to the plate (contact shadow 1-2 px, spread)
    -> the caller moves to the next zone when a line still fails, and refuses when no zone passes."""

    def __init__(self, scene, ctx, proxy, s0, fps, matte_files=None, floor=None, n=5, W=960):
        import legibility as LG
        self.LG, self.sc, self.ctx, self.W, self.H = LG, scene, ctx, W, int(round(W * 9 / 16))
        T = getattr(scene, "timing", {}) or {}
        h0, h1 = T.get("hold", [scene.dur * 0.3, scene.dur * 0.8])
        if h1 - h0 < 0.2: h0, h1 = T.get("hold_mid", scene.dur / 2) - 0.1, T.get("hold_mid", scene.dur / 2) + 0.1
        self.times = [h0 + (h1 - h0) * (k + 0.5) / n for k in range(n)]
        self.floor = np.asarray(floor if floor is not None else [0, 0, 0], np.float32)
        self.plates, self.mattes = [], []
        for t in self.times:
            im = grab(proxy, s0 + t) if proxy else None
            im = cv2.resize(im, (W, self.H), interpolation=cv2.INTER_AREA)[..., ::-1].astype(np.float32) / 255.0 if im is not None else np.full((self.H, W, 3), 0.5, np.float32)
            self.plates.append(im)
            if matte_files:
                m = cv2.imread(matte_files[min(len(matte_files) - 1, int(t * fps))], cv2.IMREAD_GRAYSCALE)
                self.mattes.append(cv2.resize(m, (W, self.H), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0)
            else:
                self.mattes.append(None)
        th = T.get("hold_mid", scene.dur / 2)
        self.groups = {}
        for L in scene.layers:
            sp = _base_sprite(L, th)
            if sp is None or not getattr(sp, "is_text", False) or L.name in ("scrim", "backing", "shade"): continue
            self.groups.setdefault((getattr(sp, "label", "")[:1] if False else "", sp.fill, round(getattr(sp, "asc", 0))), []).append(L)
        self.applied = {}

    def _comp(self, i):
        b, f = _lowres(self.sc, self.times[i], W=self.W)
        m = self.mattes[i]
        if m is not None: b = b * (1 - m)[..., None]
        g = b if f is None else f + b * (1 - f[..., 3:4])
        a = g[..., 3:4]; rgb = g[..., :3] * (1 - self.floor) + self.floor * a      # plate-match black floor (premultiplied)
        return self.plates[i] * (1 - a) + rgb

    def _ink(self, i, layers):
        b, f = _lowres(self.sc, self.times[i], keep=set(layers), W=self.W)
        g = b if f is None else f + b * (1 - f[..., 3:4])
        if self.mattes[i] is not None and not any(getattr(l, "front", False) for l in layers): g = g * (1 - self.mattes[i])[..., None]
        a = g[..., 3]; col = np.divide(g[..., :3], g[..., 3:4], out=np.zeros_like(g[..., :3]), where=g[..., 3:4] > 1e-4)
        sp = _base_sprite(layers[0], self.times[i])
        fill = np.array(K.rgb(sp.fill)[:3], np.float32) if sp is not None else col[a > 0.6].mean(0) if (a > 0.6).any() else np.ones(3)
        return (a > 0.6) & (np.abs(col - fill).max(-1) < 0.16)

    def measure(self, key):
        layers = self.groups[key]; sp = None
        for t in self.times:
            sp = _base_sprite(layers[0], t) or sp
        cap_1080 = (getattr(sp, "asc", 40) or 40) * 0.72
        lh = cap_1080 * 1.3 * self.W / 1920.0
        rats, vis = [], []
        for i in range(len(self.times)):
            ink = self._ink(i, layers)
            if ink.sum() < 12: continue
            r = self.LG.glyph_contrast(self._comp(i), ink, lh)
            if r: rats.append(r["ratio"])
        lim = max(self.LG.limit_for(cap_1080), float(getattr(self.ctx, "min_contrast", 0) or 0))   # spec.data.min_contrast raises the floor
        if not rats: return {"ratio": None, "limit": lim, "cap_px_1080": round(cap_1080, 1), "frames": 0}
        return {"ratio": round(float(np.percentile(rats, 10)), 2), "ratio_min": round(min(rats), 2), "limit": lim,
                "cap_px_1080": round(cap_1080, 1), "frames": len(rats)}

    def _sprites_of(self, key):
        """base text sprites of the group (TEXT_SPRITES registry: callables wrap these)."""
        _, fill, asc = key
        return [x for x in K.TEXT_SPRITES if x.fill == fill and round(getattr(x, "asc", 0)) == asc]

    def _try_ink(self, key):
        pal = self.ctx.pal; sps = self._sprites_of(key)
        if not sps or any(getattr(x, "outline", False) or getattr(x, "keep_ink", False) for x in sps): return None
        cur = self.measure(key); best = (cur["ratio"] or 0, sps[0].fill)
        saved = [(x, x.a.copy(), x.fill) for x in sps]
        for c in [pal[k] for k in ("text", "shadow", "paper", "main") if k in pal]:
            if c == saved[0][2]: continue
            for x, arr, f in saved: x.a[...] = arr; x.fill = f
            for x in sps: K.recolour_text(x, c)
            r = self.measure(key)["ratio"] or 0
            if r > best[0] + 0.3: best = (r, c)
        for x, arr, f in saved: x.a[...] = arr; x.fill = f
        if best[1] != saved[0][2]:
            for x in sps: K.recolour_text(x, best[1])
            return best[1]
        return None

    def _add_glow(self, layers, key, blur_k, alpha, spread, tag):
        """shade layer per text layer: glow of the glyph shape in the contrasting pack colour, same motion as the text."""
        pal = self.ctx.pal; fill = layers[0].sprite.fill if not callable(layers[0].sprite) else (_base_sprite(layers[0], self.times[0]) or K.Sprite(np.zeros((2, 2, 4)))).__dict__.get("fill", pal["text"])
        dark_ink = K.luma(fill) < 0.45
        colour = pal.get("paper", "#ffffff") if dark_ink else pal["shadow"]
        added = []
        for L in layers:
            base = _base_sprite(L, self.times[len(self.times) // 2])
            if base is None: continue
            cap = getattr(base, "asc", 40) * 0.72
            sh = K.shadow_of(base, max(1.0, cap * blur_k), alpha, colour, 0, 0, spread)
            full_mass = float(base.a[..., 3].sum()) + 1e-6

            def sprite_fn(t, L=L, sh=sh, full_mass=full_mass):
                return sh

            def props_fn(t, L=L, full_mass=full_mass):
                q = L.props(t)
                if q is None: return None
                q = dict(q)
                if callable(L.sprite):                    # wiped / masked text: shade follows how much of the word is visible
                    sp = L.sprite(t)
                    if sp is None: return None
                    q["op"] = q.get("op", 1.0) * min(1.0, float(sp.a[..., 3].sum()) / full_mass) ** 0.7
                q.pop("blur", None)
                return q
            nl = self.sc.add(sp_const(sh), props_fn, z=L.z - 0.4, name="shade", blur_ok=True, front=getattr(L, "front", False))
            added.append(nl)
        return added, colour

    def _remove(self, added):
        for l in added:
            if l in self.sc.layers: self.sc.layers.remove(l)

    def fix(self):
        rows, ok = [], True
        for key in list(self.groups):
            layers = self.groups[key]
            m0 = self.measure(key); steps = []
            label = (getattr(_base_sprite(layers[0], self.times[-1]), "label", "") or "")[:40]
            if len(layers) > 1:
                labs = [(getattr(_base_sprite(l, self.times[-1]), "label", "") or "") for l in layers]
                label = ("".join(labs) if all(len(x) == 1 for x in labs) else " ".join(labs))[:40] or label
            m = m0
            # round 2 (DUCK taste): LIGHT ink keeps its colour - a soft local dark shade comes first; re-inking light text to
            # dark brown on pale walls is the last resort (it looked like a print sticker), then the outline
            light_ink = K.luma(key[1]) >= 0.45 if isinstance(key[1], str) else False
            if light_ink and m["ratio"] is not None and m["ratio"] < m["limit"]:
                prev0 = []
                # 2026-11-23 (G02 on the white staircase): stronger soft shades before giving up on light ink - a tighter,
                # denser glow of the glyph shapes (still no edge, no box)
                for alpha, blur_k, spread in ((0.35, 0.6, 1.4), (0.50, 0.6, 1.4), (0.62, 0.7, 1.6), (0.72, 0.8, 1.8), (0.82, 0.9, 2.0), (0.90, 1.0, 2.2),
                                              (0.95, 0.7, 3.0), (1.0, 0.6, 3.6), (1.0, 0.5, 4.5), (1.0, 0.45, 6.0)):
                    self._remove(prev0)
                    prev0, col = self._add_glow(layers, key, blur_k, alpha, spread, "shade")
                    m = self.measure(key)
                    if m["ratio"] >= m["limit"]: break
                steps.append("light ink kept, shade %.2f %s" % (alpha, col))
                if m["ratio"] < m["limit"]: self._remove(prev0); m = self.measure(key); steps.append("shade not enough - removed")
            if m["ratio"] is not None and m["ratio"] < m["limit"] and not getattr(self.ctx, "keep_light_ink", False):
                newink = self._try_ink(key)
                if newink:
                    nk = (key[0], newink, key[2]); self.groups[nk] = self.groups.pop(key); key = nk
                    m = self.measure(key); steps.append("reink->" + newink)
            if m["ratio"] is not None and m["ratio"] < m["limit"]:
                prev = []
                for alpha in (0.30, 0.42, 0.52, 0.62):
                    self._remove(prev)
                    prev, col = self._add_glow(layers, key, 0.55, alpha, 1.25, "shade")
                    m = self.measure(key)
                    if m["ratio"] >= m["limit"]: break
                steps.append("shade %.2f %s" % (alpha, col))
            if m["ratio"] is not None and m["ratio"] < m["limit"]:
                prev2 = []
                for spread in (2.5, 4.0):
                    self._remove(prev2)
                    prev2, col = self._add_glow(layers, key, 0.05, 0.9, spread, "outline")
                    m = self.measure(key)
                    if m["ratio"] >= m["limit"]: break
                steps.append("outline x%.1f" % spread)
            passed = m["ratio"] is None or m["ratio"] >= m["limit"]
            ok &= passed
            rows.append({"text": label, "ratio": m["ratio"], "ratio_min": m.get("ratio_min"), "limit": m["limit"], "ratio_before": m0["ratio"],
                         "cap_px_1080": m["cap_px_1080"], "frames": m["frames"], "steps": steps, "pass": passed,
                         "small_at_480p": m["cap_px_1080"] * 480 / 1080 < 10})
        return ok, rows


def sp_const(sp):
    return sp


def names_for(project_root):
    """names that must never be split by a line break: model, project places/names (words.json flags), common Israel names."""
    names = ["Tel Aviv", "Tel Aviv-Yafo", "Old City", "Carmel Market", "Dizengoff Square", "Jaffa Clock Tower", "Rothschild Boulevard"]
    try:
        import ebio
        P = ebio.Project(project_root); pj = P.load("project.json", {})
        if pj.get("model"): names.append(str(pj["model"]).title())
        if P.exists("10_analysis/words.json"):
            ws = P.load("10_analysis/words.json")["words"]
            names += [w.get("fix") or w["t"] for w in ws if set(w.get("flags") or []) & {"place", "name"}]
    except (Exception, SystemExit):   # outside an editor project (duckcut): just the default names
        pass
    return sorted(set(names), key=lambda n: -len(n))


BRAND_KEYS = ("logo", "icon", "brand_mark", "platform_logo", "badge")


def brand_guard(spec):
    """DUCK hard rule 2026-11-22: no OnlyFans (or any brand) logo / mark / icon in any graphic, and no @handle - plain words
    only ('OnlyFans' + her name). Refuses before anything is rendered."""
    tx = spec.get("text") or {}
    bad = [k for k, v in tx.items() if isinstance(v, str) and "@" in v]
    if bad: raise SystemExit("REFUSED %s: @handle in text.%s - DUCK rule: no handles, write 'OnlyFans' + her name" % (spec.get("id"), bad))
    keys = [k for k in BRAND_KEYS if k in spec or k in (spec.get("data") or {})]
    if keys: raise SystemExit("REFUSED %s: brand logo/icon field %s - DUCK rule: plain text only" % (spec.get("id"), keys))


def pick_zones(A, pos, meta):
    """-> (zone, alternatives for the legibility fallback, note). Round 3: a named pos.zone is HONOURED (round 2 ignored it
    unless safe:false, because 'clear' demanded body < 5 %); it is replaced only when it would put the graphic on her FACE
    (face > 0) or mostly on her body (> 30 %) and safe is not false. Alternatives = the template's zones, best score first,
    face-free only."""
    if pos.get("rect"):
        rr = pos["rect"]
        z = {"zone": "manual", "rect": rr, "free_side": A["free_side"], "faces": A["faces"],
             "lum": Z.score_zone(A, [rr[0] / 1920, rr[1] / 1080, rr[2] / 1920, rr[3] / 1080])[1].get("lum")}
        return z, [], "pos.rect"
    pool = [n for n in (meta.get("zones") or list(Z.ZONES)) if n in Z.ZONES]
    alts = sorted((Z.choose(A, [n]) for n in pool), key=lambda z: z["scores"][z["zone"]][0])
    alts = [z for z in alts if z["scores"][z["zone"]][1].get("face", 1) == 0]
    note = None
    if pos.get("zone") not in (None, "auto"):
        want = Z.choose(A, [pos["zone"]]); sc = want["scores"][want["zone"]][1]
        if not pos.get("safe", True) or (sc.get("face", 1) == 0 and sc.get("body", 1) <= 0.30):
            zone = want; note = "pos.zone honoured"
        else:
            zone = alts[0] if alts else want
            note = "pos.zone %s replaced (face %.2f body %.2f) -> %s" % (pos["zone"], sc.get("face", 0), sc.get("body", 0), zone["zone"])
    else:
        zone = alts[0] if alts else Z.choose(A, pool or list(Z.ZONES)); note = "auto"
    sc0 = zone["scores"][zone["zone"]][1] if zone.get("scores") else {}
    if sc0.get("face", 0) > 0 and A.get("faces"):                    # clip the rect sideways off her (padded) face
        fx0 = min(f[0] - (f[2] - f[0]) * 0.45 for f in A["faces"]); fx1 = max(f[2] + (f[2] - f[0]) * 0.45 for f in A["faces"])
        r = list(zone["rect"])
        if (r[0] + r[2]) / 2 >= (fx0 + fx1) / 2: r[0] = max(r[0], int(fx1))
        else: r[2] = min(r[2], int(fx0))
        if r[2] - r[0] >= 420:
            zone = dict(zone, rect=r, zone=zone["zone"] + "_clipped"); note = (note or "") + "; clipped off her face -> %s" % r
    return zone, [z for z in alts if z["zone"] != zone["zone"]], note


def run(spec, style, out_dir, proxy, s0, W, H, fps, force=False, log=print, project_root=None, insert=False, track_src=None):
    brand_guard(spec)
    tpl, tsha = load_template(spec["recipe"])
    meta = tpl.META
    tnote = timing_guard(spec, meta)
    dur = spec["dur"]
    pos = spec.get("pos", {}) or {}
    zone, A, zone_alts, zone_note = None, None, [], None
    live = bool(proxy and os.path.exists(proxy)) and not insert
    if proxy and os.path.exists(proxy):
        A = Z.analyse_isolated(proxy, s0, s0 + dur, 5, os.path.join(SCRATCH, "zones_cache"), subs_top=Z.subs_top_for(project_root))
        zone, zone_alts, zone_note = pick_zones(A, pos, meta)
    vis_style = {k: style.get(k) for k in ("palette", "fonts", "motion", "world", "world_kit")}
    esha = hashlib.sha1(b"".join(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb").read() for f in
                                 ("gfxkit.py", "platefx.py", "world.py", "render_gfx.py", "legibility.py"))).hexdigest()[:10]   # engine code changes invalidate the cache
    h = spec_hash(spec, [vis_style, tsha, ENGINE_VERSION, esha, proxy and os.path.basename(proxy), round(s0, 3), W, H, fps, zone and zone["rect"]])
    os.makedirs(out_dir, exist_ok=True)
    out_mov, out_json = os.path.join(out_dir, "render.mov"), os.path.join(out_dir, "render.json")
    if not force and os.path.exists(out_mov) and os.path.exists(out_json) and json.load(open(out_json)).get("hash") == h:
        log("cache hit %s %s" % (spec["id"], h)); return json.load(open(out_json))
    plate_img = grab(proxy, s0 + min(dur * 0.5, 1.5)) if proxy else None
    # matte first: templates may place around it (no key digit ever covered), tracking ignores her pixels
    matte_files, matte_by, matte_dir = None, None, None
    if spec.get("layer") == "behind_model" or (spec.get("matte_front") and live):
        matte_dir = os.path.join(out_dir, "matte_%s" % h[:8])
        matte_files, matte_by = matte_frames(proxy, s0, dur, fps, matte_dir, log)
    ctx = Ctx(style, zone, W, H, fps, plate_img, A)
    dd = spec.get("data") or {}
    ctx.min_contrast = float(dd.get("min_contrast", 0) or 0); ctx.keep_light_ink = bool(dd.get("keep_light_ink"))   # 2026-11-23 G02
    ctx.names = names_for(project_root) if project_root else names_for("/nonexistent")
    if matte_files:
        step = max(1, len(matte_files) // 24)
        U = None
        for f in matte_files[::step]:
            m = cv2.imread(f, cv2.IMREAD_GRAYSCALE)
            m = cv2.resize(m, (1920, 1080)) > 100
            U = m if U is None else (U | m)
        ctx.matte_union = U                                           # 1080p bool: where she is at ANY moment of the graphic
        # per-frame stack (480x270, every 3rd frame): letter-by-letter visibility over the whole hold (title-behind-person)
        ctx.matte_stack = [cv2.resize(cv2.imread(f, cv2.IMREAD_GRAYSCALE), (480, 270), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                           for f in matte_files[::3]]
        ctx.matte_stack_step = 3
    # build + legibility (round 3): measure the composite over the real plate; fix by ink -> shade -> outline; else next zone
    floor = None
    if plate_img is not None and spec.get("plate_match", True) and live:
        floor = np.minimum(np.percentile(plate_img.reshape(-1, 3), 1, axis=0)[::-1].astype(np.float32) / 255.0, 0.10)   # = platefx floor
    cands = [zone] + ([z for z in zone_alts] if not pos.get("quad") and spec.get("layer") != "behind_model" and (pos.get("safe", True) or pos.get("zone") in (None, "auto")) else [])
    best, legrows, leg_ok = None, [], True
    for zi, zc in enumerate(cands[:4] if live else [zone]):
        ctx.zone = zc; K.TEXT_SPRITES.clear()
        sc_ = tpl.build(spec, ctx)
        add_scrim(sc_, spec, meta, ctx, zc)
        if not live or spec.get("insert"):
            best = (sc_, zc, True, []); break
        LGd = Legibility(sc_, ctx, proxy, s0, fps, matte_files, floor)
        ok, rows = LGd.fix()
        worst = min([(r["ratio"] or 99) / r["limit"] for r in rows] or [9])
        log("legibility zone %s: %s %s" % (zc and zc["zone"], "PASS" if ok else "FAIL", [(r["text"], r["ratio"], r["limit"], r["steps"]) for r in rows]))
        if best is None or ok or worst > best[3]:
            best = (sc_, zc, ok, worst, rows)
        if ok: break
    scene, zone = best[0], best[1]; ctx.zone = zone
    leg_ok = best[2]; legrows = best[4] if len(best) > 4 else []
    if not leg_ok and not spec.get("allow_low_contrast"):
        raise SystemExit("REFUSED %s: no zone gives readable text (%s). Change the shot / zone / text, or set allow_low_contrast "
                         "with a reason in the spec." % (spec["id"], [(r["text"], r["ratio"], r["limit"]) for r in legrows if not r["pass"]]))
    if getattr(scene, "particles", None) is not None: log("particles placed: %d" % scene.particles)
    # tracking (eb-vfx surface.py): live plate + graphic placed in the world -> sticks to the handheld shot
    track, tq = None, None
    tr = spec.get("track", "auto" if live and meta.get("track", True) and spec.get("layer", "over") in ("over", "behind_model", "on_surface") else None)
    if tr and live:
        tdir = os.path.join(SCRATCH, "track_cache"); os.makedirs(tdir, exist_ok=True)
        if pos.get("quad"):
            mode, arg = "plane", pos["quad"]
        else:
            r = (zone or {}).get("rect") or [660, 340, 1260, 740]
            pt = (tr.get("point") if isinstance(tr, dict) else None) or [(r[0] + r[2]) / 2, (r[1] + r[3]) / 2]
            U = ctx.matte_union
            if U is not None:                                          # never track a point on HER (she moves): nearest static spot
                from scipy.ndimage import distance_transform_edt
                far = distance_transform_edt(~U[::4, ::4]) * 4           # px distance from her matte (any moment)
                if far[min(269, int(pt[1] / 4)), min(479, int(pt[0] / 4))] < 140:
                    yy, xx = np.mgrid[0:far.shape[0], 0:far.shape[1]]
                    cost = np.hypot(xx * 4 - pt[0], yy * 4 - pt[1]) + np.where(far >= 140, 0, 1e6)
                    j = np.unravel_index(int(np.argmin(cost)), cost.shape); pt = [float(j[1] * 4), float(j[0] * 4)]
                    log("track point moved off her matte -> %s" % pt)
            elif A is not None and A.get("occ") is not None:          # no matte: keep the point off her Vision boxes (hands wave through)
                occ = A["occ"]; hh, ww = occ.shape; fx_, fy_ = ww / 1920.0, hh / 1080.0
                bad = cv2.dilate((occ > 0).astype(np.uint8), np.ones((int(80 * fx_) | 1, int(80 * fx_) | 1), np.uint8)) > 0
                busy = A.get("busy"); X, Y = int(pt[0] * fx_), int(pt[1] * fy_)
                if bad[min(hh - 1, Y), min(ww - 1, X)]:
                    yy, xx = np.mgrid[0:hh, 0:ww]
                    cost = np.hypot((xx - X) / fx_, (yy - Y) / fy_) - (busy * 300 if busy is not None else 0) + np.where(bad, 1e6, 0) \
                        + np.where((yy / fy_ > 1080 * 0.78) | (xx / fx_ < 120) | (xx / fx_ > 1800) | (yy / fy_ < 100), 1e6, 0)
                    j = np.unravel_index(int(np.argmin(cost)), cost.shape); pt = [float(j[1] / fx_), float(j[0] / fy_)]
                    log("track point moved off her Vision boxes -> %s" % pt)
            mode, arg = "point", pt
            # textureless anchor (sky, black door): a growing point patch swallows her / the buildings and swims (round 3:
            # 19-42 px residual on G02 sky, G05 door) -> track the whole background instead (plane over the frame, her masked)
            if A is not None and A.get("busy") is not None:
                bz = A["busy"]; hh, ww = bz.shape; X, Y = int(pt[0] * ww / 1920), int(pt[1] * hh / 1080)
                if float(bz[max(0, Y - hh // 8):Y + hh // 8, max(0, X - ww // 10):X + ww // 10].mean()) < 0.10:
                    mode, arg = "plane", [96, 54, 1824, 54, 1824, 1026, 96, 1026]; log("textureless anchor -> global background track")
        tsrc = track_src if (track_src and os.path.exists(track_src)) else proxy
        r0 = tr.get("radius", 160) if isinstance(tr, dict) else 160
        for rad in ([r0] if mode == "plane" else [r0, 320, 480]):         # textureless wall -> grow the patch
            key = hashlib.sha1(("r3|%s|%.3f|%.3f|%s|%s|%s" % (tsrc, s0, dur, mode, arg, rad)).encode()).hexdigest()[:14]
            # matte frames are at the render fps/1920 px; the raw track runs at the clip fps -> matte only for the proxy track
            track, tq = PF.run_track(tsrc, s0, dur, mode, arg, os.path.join(tdir, key + ".json"), matte_dir if tsrc == proxy else None, radius=rad,
                                     model="similarity")
            if track and tq and not ((tq.get("lost_frames") or 0) > 3 or (tq.get("max_frame_step_px") or 0) * 1920.0 / track["size"][0] > 40 or (tq.get("reseeds") or 0) > 1):
                tq = dict(tq, radius_1080=rad); break
        if track and tq:
            kc = 1920.0 / float(track["size"][0])
            tq = dict(tq, src=os.path.basename(tsrc), mode=mode, point_1080=arg if mode == "point" else None)
            # static shot: the plate moves less than tracking noise -> LOCK the graphic to the frame (no track)
            if (tq.get("camera_range_px") or 99) * kc < 0.6:
                log("static plate (range %.2f px @1080) - graphic locked to the frame" % (tq["camera_range_px"] * kc)); tq = dict(tq, applied=False, locked=True); track = None
        if track and tq and ((tq.get("step_err_p95_px") or 0) * 1920.0 / track["size"][0] > 4 or (tq.get("lost_frames") or 0) > 3 or (tq.get("max_frame_step_px") or 0) * 1920.0 / track["size"][0] > 40):
            log("track too noisy %s - not applied" % tq); tq = dict(tq, applied=False); track = None
    quad_H = None
    if pos.get("quad") and getattr(scene, "plane_rect", None):
        x0, y0, x1, y1 = scene.plane_rect
        q = np.float32(pos["quad"]).reshape(4, 2)                    # TL TR BR BL in the shot (design px = proxy px)
        # keep the content's aspect: fit it inside the quad in the quad's own (u, v) plane, aligned per pos.quad_align
        Wq = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2; Hq = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2
        ac, aq = (x1 - x0) / max(1, y1 - y0), Wq / max(1, Hq)
        u0, u1, v0, v1 = 0.0, 1.0, 0.0, 1.0
        al = pos.get("quad_align", "left")
        if ac < aq:
            du = ac / aq; u0 = {"left": 0.0, "center": (1 - du) / 2, "right": 1 - du}[al]; u1 = u0 + du
        else:
            dv = aq / ac; v0 = (1 - dv) / 2; v1 = v0 + dv
        bil = lambda u, v: (q[0] * (1 - u) * (1 - v) + q[1] * u * (1 - v) + q[2] * u * v + q[3] * (1 - u) * v)
        dst = np.float32([bil(u0, v0), bil(u1, v0), bil(u1, v1), bil(u0, v1)]) * ctx.S
        src = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]) * ctx.S
        quad_H = cv2.getPerspectiveTransform(src, dst).astype(np.float64)
    match = spec.get("plate_match", True) and live
    pack_hex = [v for k, v in (style.get("palette") or {}).items() if isinstance(v, str) and v.startswith("#")]
    fx = PF.PlateFX(W, H, fps, dur, proxy if live else None, s0, matte_files, track, quad_H, spec.get("camera"), match,
                    (zone or {}).get("rect"), log, pack_hex)
    read = legrows
    t0 = time.time()
    n, secs = K.render(scene, out_mov + ".part.mov", fx, log=log)
    os.replace(out_mov + ".part.mov", out_mov)
    chk = {}
    if A is not None:
        th = meta.get("hold_at", 0.5) * dur
        keep = scene.layers; scene.layers = [l for l in keep if l.name not in ("scrim", "backing")]
        a = scene.frame(th)[..., 3]; scene.layers = keep
        chk = Z.overlap_report(cv2.resize(a, (1920, 1080)), A)
        if spec.get("layer") == "behind_model": chk["note"] = "behind_model: face/body overlap is cut out by the matte"
    fam = style.get("sfx_family", "")
    if " " in fam:                                                 # prose family (old packs) -> library id (style_pack.SFX_FAMILY_ID)
        fam = {"film": "soft", "soft": "soft", "sport": "kenney_impact_sounds"}.get(style.get("world", ""), "kenney_interface_sounds")
    cues = []
    for c in scene.cues:
        at = "in" if c["t"] <= 0.35 else ("out" if c["t"] >= dur - 0.6 else round(c["t"], 3))
        cues.append(dict(c, gfx=spec["id"], at=at, family=fam))     # eb-sound anchor {"gfx": G, "at": in|out|seconds}
    info = {"schema": "gfx-render/1", "made_by": "eb-motion", "id": spec["id"], "recipe": spec["recipe"], "hash": h, "engine": ENGINE_VERSION,
            "size": [W, H], "fps": fps, "frames": n, "dur": dur, "render_s": round(secs, 1), "file": "render.mov",
            "timing": getattr(scene, "timing", {}), "timing_guard": tnote, "layer": spec.get("layer", "over"), "matte": matte_by,
            "zone": zone and {k: zone[k] for k in ("zone", "rect", "free_side", "lum") if k in zone},
            "plate": {"proxy": proxy and os.path.basename(proxy), "s": round(s0, 3)},
            # fullscreen = opaque full-frame picture (map / insert) that hides her: eb-sync skips measuring points under it.
            # NOT the same as pos.zone "full" (= "anywhere in the frame", e.g. hearts, title behind her).
            "fullscreen": bool(insert or spec.get("insert") or spec.get("layer") == "full"),
            "plate_fit": dict(fx.fit, track=(tq if track else (tq or "none")), quad=bool(quad_H is not None), camera=spec.get("camera")),
            "edge_alpha": getattr(scene, "edge_alpha", None), "content_span": getattr(scene, "content_span", None), "envelope_frames": [K.ENV_IN_FRAMES, K.ENV_OUT_FRAMES],
            "readability": read, "legibility_pass": leg_ok, "zone_note": zone_note, "sfx_cues": cues, "self_check": chk}
    json.dump(info, open(out_json, "w"), ensure_ascii=False, indent=1)
    log("%s %s -> %s (%d frames, %.1fs, zone %s, check %s, track %s)" % (spec["id"], spec["recipe"], out_mov, n, secs, zone and zone["zone"], chk,
                                                                         "yes" if track else "no"))
    return info


def preview(out_dir, proxy, s0, dur, marks=None, log=print):
    """Composite render.mov over the plate (1080p preview mp4) and extract in / hold / out frames as jpg."""
    mov = os.path.join(out_dir, "render.mov"); pv = os.path.join(out_dir, "preview.mp4")
    subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "4", "-ss", "%.3f" % s0, "-t", "%.3f" % dur, "-i", proxy, "-i", mov,
                    "-filter_complex", "[1:v]scale=1920:1080:flags=lanczos,format=yuva444p[g];[0:v][g]overlay=format=auto:shortest=1,format=yuv420p",
                    "-c:v", "h264_videotoolbox", "-b:v", "12M", "-an", pv], check=True)
    marks = marks or {}
    outs = []
    for k, t in marks.items():
        jp = os.path.join(out_dir, "f_%s.jpg" % k)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", pv, "-frames:v", "1", "-q:v", "2", jp], check=True); outs.append(jp)
    return pv, outs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project", nargs="?"); ap.add_argument("gid", nargs="?")
    ap.add_argument("--spec"); ap.add_argument("--style"); ap.add_argument("--out-dir"); ap.add_argument("--plate"); ap.add_argument("--plate-start", type=float, default=0.0)
    ap.add_argument("--proxy-dir"); ap.add_argument("--names-project", default="/Volumes/CLAUDE/3_Work/montage/sakura-20261121-israel"); ap.add_argument("--size", default=None); ap.add_argument("--fps", type=int, default=None); ap.add_argument("--force", action="store_true"); ap.add_argument("--preview", action="store_true")
    ap.add_argument("--track-src", default=None, help="raw plate for tracking (native fps); default proxy")
    a = ap.parse_args()
    if a.spec:
        spec = json.load(open(a.spec)); style = json.load(open(a.style)); out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.spec))
        proxy, s0 = a.plate, a.plate_start
        if not proxy and spec.get("plate") and a.proxy_dir:
            proxy, s0 = os.path.join(a.proxy_dir, "%s.mp4" % spec["plate"]["f"]), float(spec["plate"].get("s", 0))
        W, H = map(int, (a.size or "3840x2160").split("x")); fps = a.fps or 60
        track_src = a.track_src
    else:
        import ebio
        P = ebio.Project(a.project)
        rel = "30_elements/gfx/%s/spec.json" % a.gid
        spec = P.load(rel); style = P.load("10_analysis/style_pack.json"); out_dir = os.path.dirname(P.path(rel))
        proxy, s0 = resolve_plate(P, spec)
        src = {f["id"]: f for f in P.load("10_analysis/sources.json")["files"]}
        fid = os.path.basename(proxy or "").replace(".mp4", "")
        track_src = P.path(src[fid]["path"]) if fid in src and src[fid].get("path") else None
        pj = P.load("project.json", {})
        if a.size: W, H = map(int, a.size.split("x"))
        elif pj.get("size"): W, H = pj["size"]
        else:
            f0 = next(iter(src.values())); W, H = (3840, 2160) if f0.get("w", 1920) >= 3840 else (1920, 1080)
        fps = a.fps or int(round(pj.get("fps") or next(iter(src.values())).get("fps", 30)))
    info = run(spec, style, out_dir, proxy, s0, W, H, fps, a.force, project_root=(a.project if not a.spec else a.names_project), insert=bool(spec.get("insert")), track_src=track_src)
    if a.preview and proxy:
        T = info.get("timing", {}); d = info["dur"]
        marks = {"in": T.get("in_mid", 0.25), "hold": T.get("hold_mid", d * 0.5), "out": T.get("out_mid", d - 0.2)}
        pv, fr = preview(out_dir, proxy, s0, d, marks); print("preview", pv, *fr)


if __name__ == "__main__":
    main()
