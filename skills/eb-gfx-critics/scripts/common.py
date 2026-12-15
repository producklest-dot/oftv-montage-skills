"""Shared helpers for eb-gfx-critics (c_stylec, c_motion, c_accent, c_fresh, c_cover).

Two input modes, same code:
  project mode   <project>                 -> 30_elements/gfx/G##/{spec.json,render.mov,render.json}, 10_analysis/style_pack.json,
                                              plates from sources.json (+ words/edl/timeline when present), output 40_checks/
  directory mode --renders DIR [--specs DIR] --style FILE [--project P] --out DIR
                                           -> DIR/G##/render.mov + render.json, specs in SPECS/G##/spec.json (default = DIR),
                                              plates from P's sources.json (raw 4K, tone-mapped if HLG), output OUT/40_checks/
"""
import datetime, glob, json, os, re, subprocess, sys

import numpy as np

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EDITOR, "tools"))
import ebio  # noqa: E402

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-gfx-critics"
SCREEN = os.path.expanduser("~/.claude/skills/eb-screen-critics/scripts")
EDITOR_TOOLS = os.path.join(EDITOR, "tools")   # ebvision.py (shared Apple Vision helper) lives here since CONTRACTS v2
MADE_BY = "eb-gfx-critics"


# ---------------------------------------------------------------- brain
def brain_checks(critic):
    """[(check_id, label)] the brain says this critic must report (ids, not only labels)."""
    b = json.load(open(os.path.join(EDITOR, "brain.json"), encoding="utf-8"))
    N = {n["id"]: n for n in b["nodes"]}
    return [(l["target"], N[l["target"]]["label"]) for l in b["links"]
            if l.get("source") == critic and l["target"].startswith("k_") and l["target"] in N]


def write_check(out_root, critic, checked, checks, piece=None, extra=None):
    """CONTRACTS check/1. A PASS without evidence becomes FAIL. NA is allowed only with a reason in evidence.
    Always 40_checks/<critic>__<piece>.json (CONTRACTS v2); piece defaults to the piece named in `checked`."""
    for k in checks:
        if not str(k.get("evidence", "")).strip():
            if k.get("result") == "PASS": k["result"] = "FAIL"
            k["evidence"] = k.get("evidence") or "no evidence given"
    # CONTRACTS v2: a manual check still waiting for the looking agent is "pending" -> verdict PENDING (not passed)
    verdict = "FAIL" if any(k["result"] == "FAIL" for k in checks) else ("PENDING" if any(k.get("pending") for k in checks) else "PASS")
    piece = piece or ebio.piece_of(str(checked).split(":")[0])
    data = {"schema": "check/1", "made_by": critic, "critic": critic, "checked": checked, "piece": piece,
            "at": datetime.datetime.now().isoformat(timespec="seconds"), "brain_version": ebio.brain_version(),
            "verdict": verdict, "checks": checks}
    if extra: data.update(extra)
    rel = ebio.check_rel(critic, piece)          # CONTRACTS v2: 40_checks/<critic>__<piece>.json
    p = os.path.join(out_root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"; json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, p)
    return verdict, p


def check_row(cid, label, items, evidence, na=None, fail_if_items=True, manual=None):
    """One check. items: [{"atom","problem","rule","fix","route","severity":"fail|warn|doubt", ...}]."""
    if na:
        row = {"id": cid, "label": label, "result": "NA", "evidence": na, "items": []}
        if "has not answered" in na: row["pending"] = True   # looking agent missing = not passed (CONTRACTS v2)
        return row
    hard = [i for i in items if i.get("severity", "fail") == "fail"]
    res = "FAIL" if (fail_if_items and hard) else "PASS"
    row = {"id": cid, "label": label, "result": res, "evidence": evidence, "items": items}
    if manual: row["manual"] = manual
    return row


# ---------------------------------------------------------------- ffmpeg
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate,pix_fmt,color_transfer,nb_frames,codec_name:format=duration",
                          "-of", "json", path], capture_output=True, text=True).stdout
    j = json.loads(out or "{}"); s = (j.get("streams") or [{}])[0]
    num, den = (s.get("r_frame_rate", "0/1").split("/") + ["1"])[:2]
    return {"w": s.get("width"), "h": s.get("height"), "fps": float(num) / max(1.0, float(den)), "pix_fmt": s.get("pix_fmt"),
            "transfer": s.get("color_transfer"), "codec": s.get("codec_name"),
            "dur": float((j.get("format") or {}).get("duration") or 0), "nb_frames": int(s.get("nb_frames") or 0)}


HLG_VF = ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
          "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def plate_vf(path):
    """Video filter that turns an HLG/PQ iPhone clip into SDR bt709 (same idea as the SDR proxies)."""
    tr = probe(path).get("transfer") or ""
    return HLG_VF if tr in ("arib-std-b67", "smpte2084") else None


def frames(path, w, h, fmt="rgba", start=None, dur=None, fps=None, vf_pre=None, limit=None):
    """Yield frames as uint8 arrays (h, w, C). Decoding is done by ffmpeg -threads 4 under nice."""
    C = {"rgba": 4, "rgb24": 3, "gray": 1}[fmt]
    vf = []
    if vf_pre: vf.append(vf_pre)
    if fps: vf.append("fps=%s" % fps)
    vf.append("scale=%d:%d:flags=area" % (w, h))
    cmd = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4"]
    if start is not None: cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", path]
    if dur is not None: cmd += ["-t", "%.3f" % dur]
    if limit: cmd += ["-frames:v", str(limit)]
    cmd += ["-vf", ",".join(vf), "-pix_fmt", fmt, "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h * C
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n: break
            yield np.frombuffer(b, np.uint8).reshape(h, w, C) if C > 1 else np.frombuffer(b, np.uint8).reshape(h, w)
    finally:
        p.stdout.close(); p.wait()


def grab(path, t, w=None, h=None, fmt="rgb24", tonemap=True, frame_index=None):
    """One frame at time t (accurate seek). frame_index: pick exact frame number (for renders)."""
    pr = probe(path); w = w or pr["w"]; h = h or pr["h"]
    vf = plate_vf(path) if tonemap else None
    if frame_index is not None:
        sel = "select=eq(n\\,%d)" % frame_index
        vf = (vf + "," + sel) if vf else sel
        it = frames(path, w, h, fmt, vf_pre=vf, limit=1)
    else:
        it = frames(path, w, h, fmt, start=max(0.0, t), vf_pre=vf, limit=1)
    for f in it:
        return f.copy()
    return None


# ---------------------------------------------------------------- colour
def hex2rgb(h):
    h = h.lstrip("#"); return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def rgb2lab(rgb):
    """rgb uint8/float (...,3) 0-255 -> CIE Lab (D65), float32."""
    a = np.asarray(rgb, np.float32).reshape(-1, 1, 3) / 255.0
    import cv2
    return cv2.cvtColor(a, cv2.COLOR_RGB2Lab).reshape(np.asarray(rgb).shape[:-1] + (3,))


def de2000(lab1, lab2):
    import colour
    return np.asarray(colour.delta_E(np.asarray(lab1, np.float64), np.asarray(lab2, np.float64), method="CIE 2000"))


def lch(lab):
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    return L, np.hypot(a, b), (np.degrees(np.arctan2(b, a)) + 360) % 360


# ---------------------------------------------------------------- inputs
class Gfx:
    def __init__(self, gid, rdir, spec, render):
        self.id, self.dir, self.spec, self.render = gid, rdir, spec or {}, render or {}
        self.mov = os.path.join(rdir, self.render.get("file", "render.mov"))
        self.recipe = self.spec.get("recipe") or self.render.get("recipe")
        self.plate = None   # (video path, start s, kind)
        self.tl0 = None     # round 2: timeline time of the graphic's first frame (contrast is measured on the FINAL composite)

    def texts(self):
        """All human-readable strings of the spec (text block + a few data fields)."""
        out = []
        def walk(v, key=""):
            if isinstance(v, str):
                if v.strip() and not v.startswith(("/", "http")) and not re.fullmatch(r"[FWGCPSRQ]\d+", v): out.append((key, v))
            elif isinstance(v, dict):
                for k, x in v.items(): walk(x, k)
            elif isinstance(v, list):
                for x in v: walk(x, key)
        walk(self.spec.get("text", {}))
        return out


class GfxSet:
    def __init__(self, a):
        self.a = a
        self.project = None
        tgt = getattr(a, "target", None)
        proj = getattr(a, "project", None)
        if tgt and os.path.isdir(os.path.join(tgt, "10_analysis")): proj = proj or tgt
        if proj: self.project = ebio.Project(proj)
        if getattr(a, "renders", None):
            self.renders = os.path.abspath(a.renders)
            self.specs = os.path.abspath(a.specs or a.renders)
            self.out = os.path.abspath(a.out or os.path.join(SCRATCH, "run_" + os.path.basename(self.renders.rstrip("/"))))
            self.style_path = a.style or (self.project.path("10_analysis/style_pack.json") if self.project else None)
        elif self.project:
            self.renders = self.specs = self.project.path("30_elements/gfx")
            self.out = self.project.root
            self.style_path = a.style or self.project.path("10_analysis/style_pack.json")
        else:
            raise SystemExit("give a project folder or --renders DIR --style FILE")
        self.style = json.load(open(self.style_path, encoding="utf-8")) if self.style_path and os.path.exists(self.style_path) else {}
        self.timeline = self._load("50_build/timeline.json") if self.project and getattr(a, "renders", None) is None else None
        if self.project and self.project.exists("20_plan/edl.json") and self.project.exists("10_analysis/words.json") and getattr(a, "renders", None) is None:
            try: self.timeline = self.project.timeline(write=False)
            except SystemExit: pass
        self.items = self._items()

    def _load(self, rel):
        return self.project.load(rel) if self.project and self.project.exists(rel) else None

    def _items(self):
        only = set((getattr(self.a, "only", None) or "").split(",")) - {""}
        out = []
        for d in sorted(glob.glob(os.path.join(self.renders, "G*"))):
            gid = os.path.basename(d)
            if not re.fullmatch(r"G\d+", gid) or (only and gid not in only): continue
            rj = os.path.join(d, "render.json"); sj = os.path.join(self.specs, gid, "spec.json")
            if not os.path.exists(sj): sj = os.path.join(d, "spec.json")
            spec = json.load(open(sj, encoding="utf-8")) if os.path.exists(sj) else {}
            ren = json.load(open(rj, encoding="utf-8")) if os.path.exists(rj) else {}
            if spec.get("retired"): continue
            g = Gfx(gid, d, spec, ren)
            if not os.path.exists(g.mov): continue
            g.plate = self.resolve_plate(g)
            out.append(g)
        return out

    def raw_path(self, f):
        if not self.project: return None, None
        src = {x["id"]: x for x in self.project.load("10_analysis/sources.json")["files"]}.get(f)
        if not src: return None, None
        raw = self.project.path(src["path"])
        prox = self.project.path("50_build/cache/proxy/%s.mp4" % f)
        return (raw if os.path.exists(raw) else None), (prox if os.path.exists(prox) else None)

    def resolve_plate(self, g):
        """Real plate under the graphic: raw clip (full res) > proxy > a file named in render.json (maps)."""
        sp = g.spec; f = s = None
        if sp.get("plate"):
            f, s = sp["plate"].get("f"), float(sp["plate"].get("s", 0))
        elif sp.get("anchor", {}).get("word") and self.project:
            W = self.project.words().get(sp["anchor"]["word"])
            if W:
                f, s = W["f"], W["s"] + float(sp["anchor"].get("offset", 0))
                tl = self.timeline
                if tl and self.project.exists("20_plan/edl.json"):          # B-roll laid over the word -> that clip is the plate
                    t0 = tl["words"].get(sp["anchor"]["word"], [None])[0]
                    if t0 is not None:
                        t0 += float(sp["anchor"].get("offset", 0)); g.tl0 = t0
                        edl = {c["id"]: c for c in self.project.load("20_plan/edl.json")["clips"]}
                        top = [c for c in tl["clips"] if c["tl_s"] <= t0 < c["tl_e"]]
                        top.sort(key=lambda c: 0 if c.get("track", "A") == "A" else 1)
                        if top:
                            c = top[-1]; e = edl.get(c["id"], {})
                            rs = (c.get("raw") or [e.get("s") or 0])[0]
                            f, s = c.get("f") or e.get("f"), rs + (t0 - c["tl_s"]) * (e.get("speed") or 1.0)
        elif sp.get("anchor", {}).get("clip") and self.project and self.timeline:
            # e2e 2026-11-22: eb-motion render_gfx accepts anchor {"clip": C##, "offset"} (title over a wordless clip) -> plate = that clip
            c = next((c for c in self.timeline["clips"] if c["id"] == sp["anchor"]["clip"]), None)
            if c: f, s = c.get("f"), (c.get("raw") or [0])[0] + float(sp["anchor"].get("offset", 0)); g.tl0 = c["tl_s"] + float(sp["anchor"].get("offset", 0))
        if f and re.fullmatch(r"F\d+", str(f)):
            raw, prox = self.raw_path(f)
            if raw: return (raw, s, "raw")
            if prox: return (prox, s, "proxy")
        pname = (g.render.get("plate") or {}).get("proxy")
        if pname:
            hits = glob.glob(os.path.join(self.specs, "**", pname), recursive=True)
            if hits: return (hits[0], float((g.render.get("plate") or {}).get("s", 0)), "file")
        return None

    def check_dir(self, *parts):
        p = os.path.join(self.out, "40_checks", *parts); os.makedirs(p, exist_ok=True); return p

    def checked_label(self):
        return "gfx" if not getattr(self.a, "renders", None) else "gfx-dir:" + self.renders


def add_common_args(ap):
    ap.add_argument("target", nargs="?", help="project folder (or omit and use --renders)")
    ap.add_argument("--renders", help="folder with G##/render.mov + render.json (directory mode)")
    ap.add_argument("--specs", help="folder with G##/spec.json (default: --renders)")
    ap.add_argument("--style", help="style_pack.json (default: project's)")
    ap.add_argument("--project", help="project for sources/words when in directory mode")
    ap.add_argument("--out", help="output root (gets 40_checks/); default project or scratch")
    ap.add_argument("--only", help="comma list of G ids")
    return ap


def tc(t):
    t = max(0.0, float(t)); return "%d:%05.2f" % (int(t // 60), t % 60)
