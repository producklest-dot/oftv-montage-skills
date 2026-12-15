#!/usr/bin/env python3
"""layers.py - what was REALLY composited into the final, layer by layer (eb-screen-critics, 2026-11-22).

The screen critics used to guess from OCR which text is a subtitle and which is a graphic, and took graphic boxes from the
PLANNED zone rect. Both produced false findings (E2E B30: subtitle cues read as cards; G04 zone "full" = "100 % of face").
This module reads the layers the assembler composited:

  subtitles  30_elements/subs/render.json chunks (cue id + timeline frames f0..f1) + subs.mov alpha -> per cue the pixel
             rect of the drawn subtitle (alpha > ALPHA_T, union of 3 frames) and its exact time span.
  graphics   50_build/timeline.json layers.placed.gfx_over / gfx_behind (G id, start frame F, n frames) + gfx/G##/render.mov
             (ProRes 4444 straight alpha) -> per graphic an alpha mask every MASK_STEP frames over its whole life, the
             bounding box per sampled frame, the phases (in / hold / out from render.json timing), layer, text,
             and `subs_moved` (the element declares that the subtitle was moved for it, see SKILL.md).

All rects are in pixels of the FINAL frame (W x H given by the caller). Masks are stored at MASK_W x MASK_H.
Cache: <cache>/layers_<hash>.npz (+ .json), keyed by the render files' size+mtime and render.json hashes.

  python layers.py <project> [--W 3840 --H 2160]      # prints a summary (cues, graphics, boxes)
"""
import argparse, glob, hashlib, json, os, subprocess, sys
import numpy as np

ALPHA_T = 0.30      # alpha above this = visible graphic ink (drop shadows below ~0.3 are not "ink"); measured on gfxkit-2 renders
MASK_W, MASK_H = 480, 270   # 1/8 of 4K: 8 px at 2160p = 4 px at 1080p, enough for face/hand/subtitle overlap tests
MASK_STEP = 6       # every 6th frame of a 60 fps render = 10 masks per second


def _ffmpeg_alpha(path, select, w, h):
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-i", path, "-vf",
           "select='%s',alphaextract,scale=%d:%d:flags=area" % (select, w, h), "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL)
    buf = r.stdout; n = len(buf) // (w * h)
    return np.frombuffer(buf[:n * w * h], np.uint8).reshape(n, h, w) if n else np.zeros((0, h, w), np.uint8)


def _tree(terms):
    if len(terms) == 1: return terms[0]
    m = len(terms) // 2; return "(%s+%s)" % (_tree(terms[:m]), _tree(terms[m:]))


def _bbox(mask, thr=int(ALPHA_T * 255)):
    ys, xs = np.where(mask > thr)
    if not len(xs): return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def _sig(paths):
    h = hashlib.sha1()
    for p in paths:
        if p and os.path.exists(p):
            st = os.stat(p); h.update(("%s %d %d;" % (p, st.st_size, int(st.st_mtime))).encode())
    return h.hexdigest()[:16]


class Layers:
    """subs: [{"id","s","e","f0","f1","rect":[x0,y0,x1,y1] px,"text"}]
    gfx:  [{"id","s","e","F","n","fps","layer","text","subs_moved","phases":{"in":[a,b],"hold":[a,b],"out":[a,b]} (timeline s),
            "masks": uint8[k,MASK_H,MASK_W], "mask_t": [timeline s per mask], "boxes": [px rect | None per mask]}]"""

    def __init__(self, W, H):
        self.W, self.H = W, H; self.subs, self.gfx = [], []; self.src = []; self.band = None; self.stale = []

    # ---- queries
    def cue_at(self, t, tol=0.0):
        for q in self.subs:
            if q["s"] - tol <= t < q["e"] + tol: return q
        return None

    def gfx_at(self, t):
        return [g for g in self.gfx if g["s"] <= t < g["e"]]

    def mask_index(self, g, t):
        if not g["mask_t"]: return None
        i = int(np.argmin([abs(x - t) for x in g["mask_t"]]))
        return i if abs(g["mask_t"][i] - t) <= 0.6 * MASK_STEP / g["fps"] + 1e-6 else None

    def box_at(self, g, t):
        i = self.mask_index(g, t); return g["boxes"][i] if i is not None else None

    def mask_at(self, g, t):
        """float mask 0..1 at MASK_W x MASK_H (alpha > ALPHA_T), or None if not visible."""
        i = self.mask_index(g, t)
        if i is None: return None
        return (g["masks"][i] > int(ALPHA_T * 255)).astype(np.float32)

    def cover(self, g, t, rect):
        """share of `rect` (px of the final) covered by graphic ink at t (0..1)."""
        m = self.mask_at(g, t)
        if m is None: return 0.0
        sx, sy = MASK_W / self.W, MASK_H / self.H
        x0, y0 = max(0, int(rect[0] * sx)), max(0, int(rect[1] * sy)); x1, y1 = min(MASK_W, int(np.ceil(rect[2] * sx))), min(MASK_H, int(np.ceil(rect[3] * sy)))
        if x1 <= x0 or y1 <= y0: return 0.0
        return float(m[y0:y1, x0:x1].mean())

    def ink_px(self, g, t, rect):
        """graphic ink pixels (in final px^2) inside rect at t."""
        return self.cover(g, t, rect) * max(0.0, (rect[2] - rect[0]) * (rect[3] - rect[1]))

    def exact_box(self, g, t):
        """alpha bbox at FULL render resolution for the render frame shown at t (masks are 1/8 size and can be 1 cell too
        big at the edges - used to confirm edge/safe-area findings before they are reported)."""
        k = int(round((t - g["s"]) * g["fps"]))
        k = max(0, min(k, max(0, g["n"] - 1)))
        key = (g["id"], k)
        if not hasattr(self, "_exact"): self._exact = {}
        if key not in self._exact:
            p = os.path.join(self.root, g["file"]) if getattr(self, "root", None) else g["file"]
            r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-i", p, "-vf", "select='eq(n\\,%d)',alphaextract" % k,
                                "-fps_mode", "passthrough", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, stdin=subprocess.DEVNULL)
            rw, rh = self.render_size.get(g["id"], (self.W, self.H))
            a = np.frombuffer(r.stdout, np.uint8)
            b = _bbox(a.reshape(rh, rw)) if a.size == rw * rh else None
            self._exact[key] = [round(b[0] * self.W / rw), round(b[1] * self.H / rh), round(b[2] * self.W / rw), round(b[3] * self.H / rh)] if b else None
        return self._exact[key]

    def phase(self, g, t):
        for k in ("in", "hold", "out"):
            a, b = g["phases"].get(k, (None, None))
            if a is not None and a <= t < b: return k
        return "hold"

    def summary(self):
        return {"src": self.src, "band": self.band, "stale": self.stale,
                "subs": [{k: q[k] for k in ("id", "s", "e", "rect")} for q in self.subs],
                "gfx": [{"id": g["id"], "layer": g["layer"], "s": round(g["s"], 3), "e": round(g["e"], 3), "masks": len(g["mask_t"]),
                         "union_box": union([b for b in g["boxes"] if b]), "subs_moved": g["subs_moved"], "phases": g["phases"]} for g in self.gfx]}


def union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes: return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def load(project, W, H, cache_dir, log=print):
    """project = ebio.Project. Returns Layers or None if the project has no rendered layers (old final / plain video)."""
    R = project.root; L = Layers(W, H); L.root = R; L.render_size = {}
    tl = project.load("50_build/timeline.json") if project.exists("50_build/timeline.json") else None
    if not tl: return None
    fps = float(tl.get("fps") or 60.0)
    st = project.load("30_elements/subs/style.json") if project.exists("30_elements/subs/style.json") else {}
    pos = (st or {}).get("position") or {}
    if "y0" in pos: L.band = [0.0, pos["y0"] * H, float(W), pos["y1"] * H]
    os.makedirs(cache_dir, exist_ok=True)
    subs_r = project.load("30_elements/subs/render.json") if project.exists("30_elements/subs/render.json") else None
    subs_mov = os.path.join(R, subs_r["file"]) if subs_r and subs_r.get("file") else None
    placed = ((tl.get("layers") or {}).get("placed") or {})
    gl = [(g, "over") for g in placed.get("gfx_over", [])] + [(g, "behind_model") for g in placed.get("gfx_behind", [])]
    gpaths = [os.path.join(R, "30_elements/gfx/%s/render.mov" % g["id"]) for g, _ in gl]
    key = _sig([subs_mov, os.path.join(R, "30_elements/subs/render.json"), os.path.join(R, "50_build/timeline.json")] + gpaths +
               [os.path.join(R, "30_elements/gfx/%s/render.json" % g["id"]) for g, _ in gl]) + "_%dx%d" % (W, H)
    cj, cn = os.path.join(cache_dir, "layers_%s.json" % key), os.path.join(cache_dir, "layers_%s.npz" % key)
    # a layer counts only if it is the one the FINAL was assembled from (timeline.layers sha == element hash); an element
    # re-rendered after the assembly is NOT in the final -> not used, reported as stale (the final needs a re-assembly)
    tls = ((tl.get("layers") or {}).get("subs") or {}).get("sha") or ""
    subs_fresh = bool(subs_r) and (not tls or tls.split("_")[0] == subs_r.get("source_hash"))
    if subs_r and not subs_fresh:
        L.stale.append("subs: render.json source_hash %s (saved %s) != FINAL timeline.layers.subs %s - subtitles changed after the assembly" % (subs_r.get("source_hash"), subs_r.get("saved"), tls))
    gsha = {g["id"]: g.get("sha") for g in (tl.get("layers") or {}).get("gfx_over", []) + (tl.get("layers") or {}).get("gfx_behind", [])}
    if os.path.exists(cj) and os.path.exists(cn):
        meta = json.load(open(cj)); z = np.load(cn)
        L.subs = meta["subs"] if subs_fresh else []; L.src = [x for x in meta["src"] if subs_fresh or not x.startswith("subs")]
        for g in meta["gfx"]:
            L.render_size[g["id"]] = tuple(g.get("size") or (W, H))
            if gsha.get(g["id"]) and g.get("hash") and gsha[g["id"]] != g["hash"]: continue
            g["masks"] = z[g["id"]] if g["id"] in z.files else np.zeros((0, MASK_H, MASK_W), np.uint8); L.gfx.append(g)
        L.stale = sorted(set(L.stale) | set(x for x in meta.get("stale", []) if not x.startswith("subs") or not subs_fresh))
        return L
    # ---- subtitles: cue chunks + drawn rect
    if subs_r and subs_fresh and subs_mov and os.path.exists(subs_mov):
        sw, sh = 960, int(round(960 * H / W))
        chunks = [c for c in subs_r.get("chunks", []) if c.get("kind") == "cue"]
        want = []
        for c in chunks:
            f0, f1 = c["f0"], c["f1"]
            want += sorted({min(f1 - 1, f0 + 3), (f0 + f1) // 2, max(f0, f1 - 4)})
        want = sorted(set(want))
        frames = _ffmpeg_alpha(subs_mov, _tree(["eq(n\\,%d)" % n for n in want]), sw, sh) if want else []
        got = dict(zip(want, frames))
        sx, sy = W / sw, H / sh
        cues = {q["id"]: q for q in (project.load("30_elements/subs/subs.json") or {}).get("cues", [])} if project.exists("30_elements/subs/subs.json") else {}
        for c in chunks:
            f0, f1 = c["f0"], c["f1"]
            bb = union([_bbox(got[n]) for n in {min(f1 - 1, f0 + 3), (f0 + f1) // 2, max(f0, f1 - 4)} if n in got])
            rect = [round(bb[0] * sx), round(bb[1] * sy), round(bb[2] * sx), round(bb[3] * sy)] if bb else None
            q = cues.get(c["cue"], {})
            if L.subs and L.subs[-1]["id"] == c["cue"] and L.subs[-1]["f1"] == f0:   # a cue split into 2 chunks (karaoke states)
                L.subs[-1]["f1"] = f1; L.subs[-1]["e"] = round(f1 / fps, 4); L.subs[-1]["rect"] = union([L.subs[-1]["rect"], rect]); continue
            L.subs.append({"id": c["cue"], "f0": f0, "f1": f1, "s": round(f0 / fps, 4), "e": round(f1 / fps, 4), "rect": rect,
                           "text": q.get("text") or " ".join(q.get("lines", []))})
        L.src.append("subs.mov alpha + subs/render.json (%d cues)" % len(L.subs))
    # ---- graphics: alpha masks over the whole life
    for (g, lay), p in zip(gl, gpaths):
        gd = os.path.join(R, "30_elements/gfx", g["id"])
        spec = json.load(open(os.path.join(gd, "spec.json"))) if os.path.exists(os.path.join(gd, "spec.json")) else {}
        rj = json.load(open(os.path.join(gd, "render.json"))) if os.path.exists(os.path.join(gd, "render.json")) else {}
        if gsha.get(g["id"]) and rj.get("hash") and gsha[g["id"]] != rj["hash"]:
            L.stale.append("%s: render.json hash %s != FINAL timeline sha %s - graphic changed after the assembly (not used)" % (g["id"], rj["hash"], gsha[g["id"]])); continue
        gfps = float(rj.get("fps") or fps); s = g["F"] / fps; n = int(g.get("n") or rj.get("frames") or 0); e = s + n / fps
        layer = spec.get("layer") or ("full" if (rj.get("fullscreen") or spec.get("fullscreen")) else None) or g.get("layer") or lay
        tm = rj.get("timing") or {}
        phases = {k: [round(s + tm[k][0], 3), round(s + tm[k][1], 3)] for k in ("in", "hold", "out") if isinstance(tm.get(k), list)}
        moved = bool(spec.get("subs_moved") or rj.get("subs_moved") or (spec.get("subs") or {}).get("moved"))
        masks = _ffmpeg_alpha(p, "not(mod(n\\,%d))" % MASK_STEP, MASK_W, MASK_H) if os.path.exists(p) else np.zeros((0, MASK_H, MASK_W), np.uint8)
        masks = masks[: (n + MASK_STEP - 1) // MASK_STEP] if n else masks
        sx, sy = W / MASK_W, H / MASK_H
        boxes = []
        for m in masks:
            b = _bbox(m); boxes.append([round(b[0] * sx), round(b[1] * sy), round(b[2] * sx), round(b[3] * sy)] if b else None)
        L.gfx.append({"id": g["id"], "s": round(s, 4), "e": round(e, 4), "F": g["F"], "n": n, "fps": gfps, "layer": layer,
                      "text": " / ".join(v for v in (spec.get("text") or {}).values() if isinstance(v, str)),
                      "subs_moved": moved, "phases": phases, "masks": masks,
                      "mask_t": [round(s + i * MASK_STEP / gfps, 4) for i in range(len(masks))], "boxes": boxes,
                      "file": os.path.relpath(p, R), "hash": rj.get("hash"), "size": rj.get("size") or [W, H]})
        L.render_size[g["id"]] = tuple(rj.get("size") or (W, H))
    if gl: L.src.append("gfx render.mov alpha x timeline.layers.placed (%d graphics, mask every %d frames)" % (len(gl), MASK_STEP))
    json.dump({"subs": L.subs, "src": L.src, "stale": L.stale, "gfx": [{k: v for k, v in g.items() if k != "masks"} for g in L.gfx]}, open(cj, "w"), indent=0)
    np.savez_compressed(cn, **{g["id"]: g["masks"] for g in L.gfx})
    return L


if __name__ == "__main__":
    sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools"); import ebio
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--W", type=int, default=3840); ap.add_argument("--H", type=int, default=2160)
    a = ap.parse_args(); P = ebio.Project(a.project)
    L = load(P, a.W, a.H, P.path("50_build/cache/eb-screen-critics"))
    print(json.dumps(L.summary() if L else None, indent=1))
