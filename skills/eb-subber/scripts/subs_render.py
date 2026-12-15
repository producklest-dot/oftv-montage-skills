#!/usr/bin/env python3
"""subs_render.py <project> [--codec prores|qtrle] [--expect Q005] [--draft]

Renders the subtitle layer as its own transparent overlay for the assembler:
  30_elements/subs/subs.mov     full frame (edl size, e.g. 3840x2160), edl fps (60), straight alpha, same length as the
                                timeline (frames == timeline.frames) -> lay it OVER the picture at 0:00, nothing else.
  30_elements/subs/render.json  file, codec, frames, band, per-cue chunk list, per-token boxes (px) and DERIVED cue/
                                highlight frames (build artefact for critics; invalid as soon as source_hash changes).
Engine: Pillow (variable-font weights, true Gaussian shadow, per-word colour) renders one PNG per visual STATE
(cue x active word) of the band only; ffmpeg builds each cue as an intra-only chunk from a frame-exact symlink sequence
(word highlight lands on the exact frame round(t*fps)), pads to full frame, and the chunks are joined with concat -c copy
(safe: ProRes / qtrle are intra-frame; lesson x_1 was about long-GOP h264). Unchanged chunks are reused by hash, so a
one-cue patch re-encodes one chunk.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time, unicodedata
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sublib as L  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

CODECS = {
    "prores": (["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0"], "yuva444p10le"),
    "qtrle": (["-c:v", "qtrle", "-pix_fmt", "argb"], "argb"),
}


class Painter:
    def __init__(self, cx, st):
        self.W, self.H = cx.size
        self.st = st
        pos = st["position"]
        self.y0, self.y1 = pos["y0_px"], pos["y1_px"]
        self.bh = self.y1 - self.y0
        self.size = pos["size_px"]
        self.base = pos["baseline_px"]
        self.lh = pos["line_h_px"]
        fp = L.font_path(st["font"])
        self.f = {}
        for k, wt in (("n", st["weight"]), ("e", st["emph_weight"])):
            f = ImageFont.truetype(fp, self.size)
            try: f.set_variation_by_axes([wt])
            except Exception: pass
            self.f[k] = f
        self.asc, self.desc = self.f["n"].getmetrics()
        self.stroke = max(1, round(st["outline"]["px_1080"] * self.H / 1080))
        self.col = L.hexrgb(st["colour"]); self.hl = L.hexrgb(st["highlight"])
        self.oc = L.hexrgb(st["outline"]["colour"], int(255 * st["outline"]["alpha"]))
        sh = st["shadow"]
        self.sh_col = L.hexrgb(sh["colour"]); self.sh_a = sh["alpha"]
        self.sh_r = sh["blur_px_1080"] * self.H / 1080 / 2.0
        self.sh_dy = round(sh["dy_em"] * self.size)

    def layout(self, q):
        """token boxes: [(x, baseline_y_full, font_key, text, w)] - identical for every state of the cue."""
        toks = q["tok"]; lines = q["lines"]; out = []; k = 0
        n = len(lines)
        for li, line in enumerate(lines):
            cnt = len(line.split(" "))
            part = toks[k:k + cnt]; k += cnt
            sp = self.f["n"].getlength(" ")
            ws = [self.f["e" if t.get("e") and self.st.get("emph_mode") == "weight" else "n"].getlength(t["t"]) for t in part]
            lw = sum(ws) + sp * (len(part) - 1)
            x = (self.W - lw) / 2.0
            by = self.base - (n - 1 - li) * self.lh
            for t, w in zip(part, ws):
                out.append({"x": x, "by": by, "fk": "e" if t.get("e") and self.st.get("emph_mode") == "weight" else "n", "t": t["t"], "w": w})
                x += w + sp
        if k != len(toks): raise SystemExit("cue %s: lines do not match tokens" % q["id"])
        return out

    def shadow(self, lay):
        m = Image.new("L", (self.W, self.bh), 0); d = ImageDraw.Draw(m)
        for b in lay:
            d.text((b["x"], b["by"] - self.y0 + self.sh_dy), b["t"], font=self.f[b["fk"]], fill=255, anchor="ls",
                   stroke_width=self.stroke * 2, stroke_fill=255)
        m = m.filter(ImageFilter.GaussianBlur(self.sh_r))
        img = Image.new("RGBA", (self.W, self.bh), self.sh_col[:3] + (0,))
        img.putalpha(m.point(lambda v: int(v * self.sh_a)))
        return img

    def state(self, lay, shadow_img, active):
        txt = Image.new("RGBA", (self.W, self.bh), (0, 0, 0, 0)); d = ImageDraw.Draw(txt)
        for i, b in enumerate(lay):
            d.text((b["x"], b["by"] - self.y0), b["t"], font=self.f[b["fk"]], fill=self.hl if i in active else self.col, anchor="ls",
                   stroke_width=self.stroke, stroke_fill=self.oc)
        return Image.alpha_composite(shadow_img.copy(), txt)

    def boxes(self, lay):
        return [[round(b["x"]), round(b["by"] - self.asc * 0.75), round(b["x"] + b["w"]), round(b["by"] + self.desc * 0.3)] for b in lay]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise SystemExit("ffmpeg failed: %s\n%s" % (" ".join(cmd[:12]), r.stderr[-1500:]))
    return r


def count_frames(path):
    r = run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path])
    return int(r.stdout.strip().split(",")[0])


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--codec", default="qtrle", choices=list(CODECS))
    ap.add_argument("--expect", default=None, help="cue id(s) expected to change; warn if others re-render")
    ap.add_argument("--out", default=None, help="write the overlay elsewhere (tests); default 30_elements/subs/subs.mov")
    a = ap.parse_args()
    t_start = time.time()
    cx = L.Ctx(a.project)
    subs = cx.load("subs.json"); st = cx.load("style.json")
    cues = subs["cues"]
    for q in cues:
        if not st.get("emoji") and any(unicodedata.category(ch) == "So" for ch in q["text"]):
            raise SystemExit("cue %s has emoji but style.emoji is false" % q["id"])
    fps = cx.fps; W, H = cx.size
    N = int(cx.tl.get("frames") or round(cx.tl["dur"] * fps))
    rows = L.cue_timing(cx, cues)
    pt = Painter(cx, st)
    sdir = cx.P.path(cx.rel("_states")); cdir = cx.P.path(cx.rel("_chunks"))
    os.makedirs(sdir, exist_ok=True); os.makedirs(cdir, exist_ok=True)
    vcodec, pixfmt = CODECS[a.codec]
    style_h = L.sha(st)
    blank = os.path.join(sdir, "blank_%dx%d.png" % (W, pt.bh))
    if not os.path.exists(blank): Image.new("RGBA", (W, pt.bh), (0, 0, 0, 0)).save(blank)
    # ---- frames per cue
    segs, last = [], 0
    cue_info = []
    for i, (q, r) in enumerate(zip(cues, rows)):
        f0 = max(int(round(r["s"] * fps)), last)
        f1 = min(int(round(r["e"] * fps)), N)
        if i + 1 < len(rows): f1 = min(f1, int(round(rows[i + 1]["s"] * fps)))
        if f1 <= f0: raise SystemExit("cue %s has no frames (%d-%d)" % (q["id"], f0, f1))
        groups = [(max(f0, int(round(g["s"] * fps))), min(f1, int(round(g["e"] * fps))), g["toks"]) for g in r["groups"]]
        seq = []
        for f in range(f0, f1):
            act = next((gi for gi, (g0, g1, _) in enumerate(groups) if g0 <= f < g1), -1)
            seq.append(act)
        rle = []
        for v in seq:
            if rle and rle[-1][0] == v: rle[-1][1] += 1
            else: rle.append([v, 1])
        lay = pt.layout(q)
        if f0 > last: segs.append({"kind": "blank", "f0": last, "f1": f0})
        key = {"lay": [[round(b["x"], 2), b["by"], b["fk"], b["t"]] for b in lay], "rle": rle, "groups": [g[2] for g in groups],
               "style": style_h, "W": W, "H": H, "fps": fps, "codec": a.codec, "band": [pt.y0, pt.y1]}
        segs.append({"kind": "cue", "cue": q["id"], "f0": f0, "f1": f1, "hash": L.sha(key), "lay": lay, "rle": rle, "groups": groups})
        cue_info.append({"id": q["id"], "f0": f0, "f1": f1, "tl_s": round(f0 / fps, 3), "tl_e": round(f1 / fps, 3),
                         "hl": [{"toks": g[2], "f0": g[0], "f1": g[1]} for g in groups], "boxes": pt.boxes(lay), "shift_test": r["shift"]})
        last = f1
    if last < N: segs.append({"kind": "blank", "f0": last, "f1": N})
    # ---- render chunks
    made, reused = [], []
    tmp_root = os.path.join(L.SCRATCH, "tmp"); os.makedirs(tmp_root, exist_ok=True)
    for sg in segs:
        n = sg["f1"] - sg["f0"]
        if sg["kind"] == "blank":
            sg["hash"] = L.sha({"blank": n, "W": W, "H": H, "fps": fps, "codec": a.codec})
        out = os.path.join(cdir, "%s_%s.mov" % (sg.get("cue", "blank"), sg["hash"]))
        sg["file"] = out
        if os.path.exists(out) and os.path.getsize(out) > 0:
            reused.append(sg.get("cue", "blank")); continue
        if sg["kind"] == "blank":
            run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "4", "-f", "lavfi", "-i", "color=c=black@0.0:s=%dx%d:r=%s,format=rgba" % (W, H, fps),
                 "-frames:v", str(n), "-vf", "format=%s" % pixfmt] + vcodec + ["-r", str(fps), out + ".tmp.mov"])
            os.replace(out + ".tmp.mov", out); made.append("blank"); continue
        lay = sg["lay"]; shadow_img = pt.shadow(lay)
        files = {}
        for v, _ in sg["rle"]:
            if v in files: continue
            act = set(sg["groups"][v][2]) if v >= 0 else set()
            pth = os.path.join(sdir, "%s_%s.png" % (L.sha([sg["hash"], v]), v))
            if not os.path.exists(pth): pt.state(lay, shadow_img, act).save(pth, compress_level=1)
            files[v] = pth
        td = tempfile.mkdtemp(prefix="chunk_", dir=tmp_root)
        k = 0
        for v, cnt in sg["rle"]:
            for _ in range(cnt):
                os.symlink(files[v], os.path.join(td, "%06d.png" % k)); k += 1
        run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "4", "-framerate", str(fps), "-i", os.path.join(td, "%06d.png"),
             "-vf", "pad=%d:%d:0:%d:color=0x00000000,format=%s" % (W, H, pt.y0, pixfmt)] + vcodec + ["-r", str(fps), "-frames:v", str(n), out + ".tmp.mov"])
        os.replace(out + ".tmp.mov", out)
        for f in os.listdir(td): os.unlink(os.path.join(td, f))
        os.rmdir(td)
        made.append(sg["cue"])
    # ---- join (intra-only codec -> stream copy is frame exact)
    final = a.out or cx.P.path(cx.rel("subs.mov"))
    lst = os.path.join(tmp_root, "concat_%d.txt" % os.getpid())
    with open(lst, "w") as fh:
        for sg in segs: fh.write("file '%s'\n" % sg["file"].replace("'", "'\\''"))
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", final + ".tmp.mov"])
    os.replace(final + ".tmp.mov", final); os.unlink(lst)
    nf = count_frames(final)
    ok = nf == N
    src_hash = L.sha([subs["cues"], st, cx.tl["words"], cx.load("onsets.json", default={})])
    rel_final = os.path.relpath(final, cx.P.root)
    info = {"file": rel_final, "size": [W, H], "fps": fps, "frames": nf, "frames_expected": N, "frames_ok": ok, "codec": a.codec,
            "pix_fmt": pixfmt, "alpha": "straight", "composite": "overlay at 0:00 over the full picture (same size/fps); no scaling",
            "band": {"y0_px": pt.y0, "y1_px": pt.y1, "y0": st["position"]["y0"], "y1": st["position"]["y1"]},
            "source_hash": src_hash, "style_hash": style_h,
            "chunks": [{"kind": s["kind"], "cue": s.get("cue"), "f0": s["f0"], "f1": s["f1"], "file": os.path.relpath(s["file"], cx.P.root)} for s in segs],
            "derived_note": "cue/highlight frames below are DERIVED from timeline + onsets at render time (for critics); never edit, never treat as a source",
            "cues": cue_info, "rendered": made, "reused_chunks": len(reused), "seconds": round(time.time() - t_start, 1)}
    if a.out is None: cx.save("render.json", info, "subs_render/1")
    else: json.dump(info, open(os.path.splitext(final)[0] + "_render.json", "w"), indent=1)
    if a.expect:
        exp = set(a.expect.split(","))
        extra = [c for c in made if c not in exp and c != "blank"]
        if extra: print("WARNING: re-rendered more than expected: %s" % extra)
    print("overlay %s: %d frames (expected %d) %s, %s, rendered %d chunks %s, reused %d, %.1fs, %.1f MB" % (
        rel_final, nf, N, "OK" if ok else "MISMATCH", a.codec, len(made), made if len(made) < 12 else "", len(reused),
        time.time() - t_start, os.path.getsize(final) / 1e6))
    if not ok: sys.exit(2)


if __name__ == "__main__":
    main()
