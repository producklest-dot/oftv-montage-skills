#!/usr/bin/env python3
"""eb-screen-critics: c_onetext (one subtitle text on screen) + c_spatial (where text/graphics sit vs face/body/edges).

  run   PROJECT_OR_VIDEO [--video F] [--out DIR] [--srt F] [--start S --end E] [--fps 2] [--workers 4] [--only onetext|spatial]
  zones PROJECT_OR_VIDEO --start S --end E [--clip F12] [--fps 4] [--band y0,y1]   (free zones for the motion designer)

PROJECT = editor project folder (has 10_analysis/). Video defaults to 50_build/FINAL.mp4, then proxy.mp4.
Reads (if present): 50_build/timeline.json (cuts, word times), 30_elements/subs/subs.json + style.json, 30_elements/gfx/*/spec.json.
Writes: 40_checks/c_onetext.json, 40_checks/c_spatial.json, evidence crops in 40_checks/evidence_c_onetext/, evidence_c_spatial/.
"""
import argparse, collections, datetime, difflib, glob, json, os, re, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
EB = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EB, "tools"))
import ebio, scan as SC

# ---------------- thresholds (source in brackets; see SKILL.md "Thresholds")
TITLE_SAFE = 0.05      # EBU R95 / SMPTE ST 2046-1: title-safe = central 90 % of a 16:9 frame (5 % each side)
ACTION_SAFE = 0.035    # EBU R95: action-safe 93 %
EDGE_PX = 3            # text box within 3 px of the frame edge = cut by the frame
MIN_CONF = 0.5         # Apple Vision gives 1.0 to real burned text and 0.3-0.5 to texture noise (measured on Sakura v20)
FACE_HARD = 0.05       # any text box covering >5 % of a face box = text on the face (DUCK note 2: label over face/hair)
HAND_HARD = 0.20       # graphic covering >20 % of a hand box = FAIL (DUCK note 32: sticker on her hand)
BODY_WARN = 0.50       # >50 % of a graphic's text box over her silhouette (person matte) = WARN
BEHIND_UNREADABLE = 0.35  # word behind the model with >35 % of its box under the matte = unreadable (calibrated: see SKILL.md)
CUE_OK = 0.85          # OCR vs expected cue similarity (difflib ratio on normalised text) below this = mismatch
TRACK_GAP = 1.01       # a text object ends when not seen for > 1 s


_HASH = {}
def file_hash(path):
    """sha1 of the whole file (16 hex) - content identity of a render; mtime/size alone missed re-renders (B36)."""
    import hashlib
    st = os.stat(path); k = (path, st.st_size, st.st_mtime)
    if k not in _HASH:
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 22), b""): h.update(blk)
        _HASH[k] = h.hexdigest()[:16]
    return _HASH[k]


def tc(t):
    m = int(t // 60); return "%d:%04.1f" % (m, t - 60 * m)


def norm(s): return re.sub(r"[^a-z0-9' ]+", " ", s.lower()).split()


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0: return 0.0
    i = (x1 - x0) * (y1 - y0); return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i)


def inter_frac(a, b):
    """area(a & b) / area(a)"""
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0: return 0.0
    return (x1 - x0) * (y1 - y0) / max(1.0, (a[2] - a[0]) * (a[3] - a[1]))


_SPELL = None
def misspelled(tokens):
    global _SPELL
    if _SPELL is None:
        from AppKit import NSSpellChecker
        _SPELL = NSSpellChecker.sharedSpellChecker()
    # macOS ignores ALL-CAPS words by default, so titles are checked in Capitalised form
    return [t for t in tokens if len(t) > 2 and t.isalpha() and _SPELL.checkSpellingOfString_startingAt_(t.capitalize() if t.isupper() else t, 0).length > 0]


# ---------------- inputs
class Ctx:
    def __init__(self, a):
        self.a = a
        tgt = os.path.abspath(a.target)
        self.project = ebio.Project(tgt) if os.path.isdir(os.path.join(tgt, "10_analysis")) else None
        if self.project:
            R = self.project.root
            self.video = a.video or next((os.path.join(R, p) for p in ["50_build/FINAL.mp4", "50_build/proxy.mp4"] if os.path.exists(os.path.join(R, p))), None)
            self.out = R
        else:
            self.video = a.video or tgt
            self.out = os.path.abspath(a.out or os.path.join("/Volumes/CLAUDE/3_Work/scratch/eb-screen-critics", "run_" + os.path.splitext(os.path.basename(self.video))[0]))
        if (not self.video or not os.path.exists(self.video)) and not getattr(a, "clip", None): raise SystemExit("no video to check (give --video)")
        self.timeline = self._load("50_build/timeline.json")
        self.subs = self._load("30_elements/subs/subs.json")
        self.style = self._load("30_elements/subs/style.json")
        self.cache = os.path.join(self.out, "50_build/cache/eb-screen-critics") if self.project else os.path.join(self.out, "cache")

    def _load(self, rel):
        if not self.project or not self.project.exists(rel): return None
        return self.project.load(rel)

    def expected_cues(self):
        """[(s, e, text)] on the timeline: subs.json + timeline words, or an SRT given with --srt."""
        if self.a.srt:
            out, blk = [], open(self.a.srt, encoding="utf-8-sig").read().strip().split("\n\n")
            for b in blk:
                L = b.strip().splitlines()
                m = [l for l in L if "-->" in l]
                if not m: continue
                s, e = [sum(float(x) * f for x, f in zip(p.replace(",", ".").split(":"), (3600, 60, 1))) for p in m[0].split("-->")]
                out.append((s, e, " ".join(L[L.index(m[0]) + 1:])))
            return out, "srt:" + os.path.basename(self.a.srt)
        if self.subs and self.timeline:
            W = self.timeline.get("words", {}); out = []
            for q in self.subs["cues"]:
                ts = [W[w] for w in q["w"] if w in W]
                if ts: out.append((ts[0][0], ts[-1][1], q.get("text") or " ".join(q.get("lines", [])), q["id"]))
            return [(o[0], o[1], o[2]) for o in out], "subs.json+timeline.json"
        return None, None

    def planned_gfx(self):
        """Planned graphics boxes from 30_elements/gfx/*/spec.json -> [{"id","s","e","box"(px),"layer","text"}]"""
        if not self.project: return []
        W = (self.timeline or {}).get("words", {}); out = []
        for p in sorted(glob.glob(self.project.path("30_elements/gfx/*/spec.json"))):
            g = json.load(open(p, encoding="utf-8")); anc = g.get("anchor", {})
            if anc.get("word") not in W: continue
            s = W[anc["word"]][0] + anc.get("offset", 0.0)
            pos = g.get("pos", {}); box = None
            rj = os.path.join(os.path.dirname(p), "render.json")      # eb-motion writes the placed rect (1920x1080 design px)
            rect = (json.load(open(rj)).get("zone") or {}).get("rect") if os.path.exists(rj) else None
            rect = rect or pos.get("rect")
            if rect: box = [rect[0] / 1920, rect[1] / 1080, rect[2] / 1920, rect[3] / 1080]
            box = box or pos.get("box") or zone_box(pos.get("zone"))
            if not box: continue
            out.append({"id": g["id"], "s": s, "e": s + g.get("dur", 0), "box_n": box, "layer": g.get("layer"), "text": g.get("text", {})})
        return out


ZONES = {}
for i, r in enumerate(["upper", "middle", "lower"]):
    for j, c in enumerate(["left", "center", "right"]):
        name = "center" if (r, c) == ("middle", "center") else ("%s_%s" % (r, c))
        x0 = TITLE_SAFE + j * (1 - 2 * TITLE_SAFE) / 3; y0 = TITLE_SAFE + i * (1 - 2 * TITLE_SAFE) / 3
        ZONES[name] = [round(x0, 4), round(y0, 4), round(x0 + (1 - 2 * TITLE_SAFE) / 3, 4), round(y0 + (1 - 2 * TITLE_SAFE) / 3, 4)]


def zone_box(z): return ZONES.get(z)


# ---------------- text objects
def text_rows(frames, W, H):
    """flatten OCR lines with conf filter"""
    rows = []
    for fi, f in enumerate(frames):
        for k, x in enumerate(f.get("text", [])):
            if x["c"] < MIN_CONF: continue
            b = x["b"]; h = b[3] - b[1]
            if h < 0.008 * H: continue
            rows.append({"fi": fi, "t": f["t"], "txt": x["t"], "b": b, "c": x["c"], "h": h, "cx": (b[0] + b[2]) / 2, "cy": (b[1] + b[3]) / 2})
    return rows


def learn_band(rows, W, H, style=None):
    """Subtitle band: the y position where horizontally centred lines of subtitle size sit most of the time."""
    if style and isinstance(style.get("position"), dict) and "y0" in style["position"]:
        p = style["position"]; return {"y0": p["y0"] * H, "y1": p["y1"] * H, "cy": (p["y0"] + p["y1"]) / 2 * H, "h": (p["y1"] - p["y0"]) * H / 2, "src": "style.json"}
    cand = [r for r in rows if abs(r["cx"] - W / 2) < 0.12 * W and 0.02 * H < r["h"] < 0.09 * H and (r["b"][2] - r["b"][0]) > 1.5 * r["h"]]
    if len(cand) < 5: return None
    hist = collections.Counter(int(r["cy"] / (0.02 * H)) for r in cand)
    bin_, _ = hist.most_common(1)[0]
    mem = [r for r in cand if abs(int(r["cy"] / (0.02 * H)) - bin_) <= 1]
    cy = float(np.median([r["cy"] for r in mem])); h = float(np.median([r["h"] for r in mem]))
    return {"cy": cy, "h": h, "y0": cy - 1.6 * h, "y1": cy + 1.0 * h, "src": "learned from %d centred lines" % len(mem),
            "x0": float(np.percentile([r["b"][0] for r in mem], 5)), "x1": float(np.percentile([r["b"][2] for r in mem], 95))}


def classify_rows(rows, band, W, H):
    for r in rows:
        centred = abs(r["cx"] - W / 2) < 0.12 * W
        latin = len(re.findall(r"[A-Za-z]", r["txt"])) >= 3 and (r["b"][2] - r["b"][0]) > 2.5 * r["h"]
        if not latin: r["cls"] = "other"; continue
        in_band = band and band["y0"] <= r["cy"] <= band["y1"]
        sub_size = band and 0.6 * band["h"] <= r["h"] <= 1.6 * band["h"]
        r["cls"] = "sub" if (centred and in_band and 0.6 * band["h"] <= r["h"] <= 2.2 * band["h"]) else ("subish" if (centred and sub_size and len(r["txt"].split()) >= 2) else "other")


def track(rows, W):
    objs = []
    active = []
    for r in sorted(rows, key=lambda r: (r["t"], r["cy"])):
        if r["cls"] == "sub": continue
        best, bs = None, 0.0
        for o in active:
            if r["t"] - o["last"]["t"] > TRACK_GAP or o["last"]["fi"] == r["fi"]: continue
            s = iou(o["last"]["b"], r["b"])
            if s < 0.25 and difflib.SequenceMatcher(None, o["last"]["txt"].lower(), r["txt"].lower()).ratio() > 0.7 and \
               abs(o["last"]["cx"] - r["cx"]) < 0.08 * W and abs(o["last"]["cy"] - r["cy"]) < 0.08 * W: s = 0.26
            if s > bs: best, bs = o, s
        if best and bs >= 0.25: best["obs"].append(r); best["last"] = r
        else:
            o = {"obs": [r], "last": r}; objs.append(o); active.append(o)
        active = [o for o in active if r["t"] - o["last"]["t"] <= TRACK_GAP]
    per_frame = collections.Counter(r["fi"] for r in rows if r["cls"] == "subish")
    for r in rows:
        if r["cls"] == "subish" and per_frame[r["fi"]] >= 3: r["cls"] = "other"     # a list/receipt card, not a subtitle
    for i, o in enumerate(objs):
        ob = o["obs"]; o["id"] = "T%03d" % (i + 1); o["s"], o["e"] = ob[0]["t"], ob[-1]["t"]
        o["text"] = collections.Counter(x["txt"] for x in ob).most_common(1)[0][0]
        steps = [abs(a["cx"] - b["cx"]) + abs(a["cy"] - b["cy"]) for a, b in zip(ob, ob[1:])]
        o["move"] = float(np.median(steps)) / W if steps else 0.0
        o["conf"] = float(np.mean([x["c"] for x in ob]))
        # graphic = steady overlay text; scene = text that moves with the camera (signs, menus, labels on objects)
        o["cls"] = "gfx" if (o["move"] < 0.006 and o["conf"] >= 0.9 and (len(ob) >= 2 or ob[0]["cls"] == "subish")) else "scene"
        if ob[0]["cls"] == "subish" and len(ob) >= 2 and ob[-1]["t"] - ob[0]["t"] >= 1.0: o["cls"] = "subish"
        for x in ob: x["obj"] = o["id"]; x["ocls"] = o["cls"]
    return objs


def spans(items, gap=0.75):
    """group per-frame findings [(t, item)] into spans"""
    out, last = [], {}
    for t, it in sorted(items, key=lambda x: x[0]):
        k = it.get("key"); sp = last.get(k)
        if sp and t - sp["e"] <= gap: sp["e"] = t; sp["n"] += 1; sp["all"].append((t, it))
        else: sp = {"s": t, "e": t, "n": 1, "key": k, "all": [(t, it)]}; out.append(sp); last[k] = sp
    return sorted(out, key=lambda x: x["s"])


# ---------------- evidence
EVIDENCE = []


class Evidence:
    def __init__(self, video, folder, rel):
        self.video, self.folder, self.rel = video, folder, rel; self.n = 0
        key = SC.video_key(video) + ":" + file_hash(video)
        kf = os.path.join(folder, ".video_key")
        if os.path.isdir(folder) and os.listdir(folder) and (not os.path.exists(kf) or open(kf).read().strip() != key):
            # crops of an older render would be reused by name - move the old folder aside (never deleted)
            dst = os.path.join("/Volumes/CLAUDE/3_Work/_to_delete/eb-screen-critics", "%s_%s_%s" % (
                os.path.basename(os.path.dirname(os.path.dirname(folder))), os.path.basename(folder), time.strftime("%Y%m%d-%H%M%S")))
            os.makedirs(os.path.dirname(dst), exist_ok=True); os.replace(folder, dst) if os.stat(folder).st_dev == os.stat(os.path.dirname(dst)).st_dev else __import__("shutil").move(folder, dst)
        os.makedirs(folder, exist_ok=True); open(kf, "w").write(key); self.done = set(); EVIDENCE.append(self)

    def prune(self):
        """crops left from an earlier run of the same render that this run did not cite -> moved aside (never deleted)."""
        old = [f for f in os.listdir(self.folder) if f.endswith(".jpg") and os.path.join(self.folder, f) not in self.done]
        if not old: return 0
        dst = os.path.join("/Volumes/CLAUDE/3_Work/_to_delete/eb-screen-critics", "%s_%s_unused_%s" % (
            os.path.basename(os.path.dirname(os.path.dirname(self.folder))), os.path.basename(self.folder), time.strftime("%Y%m%d-%H%M%S")))
        os.makedirs(dst, exist_ok=True)
        for f in old: __import__("shutil").move(os.path.join(self.folder, f), os.path.join(dst, f))
        return len(old)

    def save(self, t, name, boxes, pad=80, W=1920, H=1080, full=False):
        """boxes = [(box, (b,g,r), label)]; crop to their union (+pad) unless full; returns relative path."""
        import cv2
        fn = "%s_%s.jpg" % (name, tc(t).replace(":", "m").replace(".", "s"))
        p = os.path.join(self.folder, fn)
        if p not in self.done:
            self.done.add(p)
            r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % t, "-i", self.video, "-frames:v", "1",
                                "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
            img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
            if img is None: return "(frame grab failed at %s)" % tc(t)
            H, W = img.shape[:2]
            for b, col, lab in boxes:
                b = [int(v) for v in b]; cv2.rectangle(img, (b[0], b[1]), (b[2], b[3]), col, 3)
                if lab: cv2.putText(img, lab, (b[0] + 4, max(20, b[1] - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, col, 2)
            cv2.putText(img, tc(t), (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 3)
            if not full and boxes:
                x0 = max(0, int(min(b[0][0] for b in boxes)) - pad); y0 = max(0, int(min(b[0][1] for b in boxes)) - pad)
                x1 = min(W, int(max(b[0][2] for b in boxes)) + pad); y1 = min(H, int(max(b[0][3] for b in boxes)) + pad)
                img = img[y0:y1, x0:x1]
            cv2.imwrite(p, img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        self.n += 1
        return os.path.join(self.rel, fn)


RED, YEL, BLU, GRN, MAG = (0, 0, 255), (0, 220, 255), (255, 140, 0), (0, 200, 0), (255, 0, 255)


def write_check(ctx, critic, checks, checked, extra=None):
    labels = ebio.required_checks(critic)
    extra = dict(extra or {}, video=os.path.relpath(ctx.video, ctx.out), checked_sha1_16=file_hash(ctx.video))
    if ctx.project:
        piece = "final"   # this skill always judges a render (final or proxy) -> 40_checks/<critic>__final.json
        return ctx.project.check(critic, checked, checks, piece=piece, extra=extra), ctx.project.path(ebio.check_rel(critic, piece))
    for k in checks:
        if k.get("result") == "PASS" and not str(k.get("evidence", "")).strip(): k["result"], k["evidence"] = "FAIL", "no evidence given"
    verdict = "FAIL" if any(k["result"] == "FAIL" for k in checks) else "PASS"
    p = os.path.join(ctx.out, ebio.check_rel(critic, "final")); os.makedirs(os.path.dirname(p), exist_ok=True)   # CONTRACTS v2 name
    json.dump({"critic": critic, "checked": checked, "at": datetime.datetime.now().isoformat(timespec="seconds"), "brain_version": ebio.brain_version(),
               "verdict": verdict, "checks": checks, "schema": "check/1", "made_by": critic, "saved": datetime.datetime.now().isoformat(timespec="seconds")},
              open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return verdict, p


def chk(cid, label, items, evidence_default, fail_if_items=True, extra=None):
    fails = [i for i in items if i.get("severity", "fail") == "fail"]
    res = "FAIL" if (fails and fail_if_items) else "PASS"
    ev = "; ".join(i["evidence"] for i in fails[:6] if i.get("evidence")) if fails else evidence_default
    d = {"id": cid, "label": label, "result": res, "evidence": ev, "items": items}
    if extra: d.update(extra)
    return d


# ---------------- c_onetext
def onetext(ctx, S, rows, band, objs, W, H, lay=None):
    ev = Evidence(ctx.video, os.path.join(ctx.out, "40_checks/evidence_c_onetext"), "40_checks/evidence_c_onetext")
    frames = S["frames"]; byf = collections.defaultdict(list)
    for r in rows: byf[r["fi"]].append(r)
    cues, cue_src = ctx.expected_cues()
    stale_subs = bool(lay is not None and any(x.startswith("subs:") for x in lay.stale))
    if lay is not None and lay.subs:   # exact cue spans of the composited subtitle layer (frames of subs.mov), not word times
        cues, cue_src = [(q["s"], q["e"], q["text"]) for q in lay.subs], "subs.mov layer (subs/render.json frames)"
    k0, k1, k2, kx, km = [], [], [], [], []

    def cue_at(t):
        if not cues: return None
        for c in cues:
            if c[0] - 0.05 <= t <= c[1] + 0.05: return c
        return None

    def near_boundary(t):
        return cues and any(abs(t - c[0]) < 0.2 or abs(t - c[1]) < 0.2 for c in cues)

    def band_reocr(t):
        import cv2, vision
        if not band: return []
        y0, y1 = max(0, int(band["y0"] - 20)), min(H, int(band["y1"] + 20))
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.3f" % t, "-i", ctx.video, "-frames:v", "1", "-vf", "crop=iw:%d:0:%d" % (y1 - y0, y0),
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
        if img is None: return []
        out = []
        for x in vision.detect(img, faces=False, people=False, hands=False, salient=False)["text"]:
            if x["c"] < MIN_CONF: continue
            b = [x["b"][0], x["b"][1] + y0, x["b"][2], x["b"][3] + y0]; h = b[3] - b[1]
            row = {"t": t, "txt": x["t"], "b": b, "c": x["c"], "h": h, "cx": (b[0] + b[2]) / 2, "cy": (b[1] + b[3]) / 2, "fi": -1}
            classify_rows([row], band, W, H)
            if row["cls"] == "sub": out.append(row)
        return out

    f_ghost, f_left, f_jump, f_cover, f_cue = [], [], [], [], []
    for fi, f in enumerate(frames):
        t = f["t"]; L = byf.get(fi, [])
        subs_ = sorted([r for r in L if r["cls"] == "sub"], key=lambda r: r["cy"])
        # (a) two subtitle lines that overlap each other = two texts on top of each other
        for a, b in zip(subs_, subs_[1:]):
            ov = min(a["b"][3], b["b"][3]) - max(a["b"][1], b["b"][1])
            if ov > 0.3 * min(a["h"], b["h"]):
                f_ghost.append((t, {"key": "overlap", "t": t, "why": "two subtitle lines drawn over each other", "texts": [a["txt"], b["txt"]], "boxes": [a["b"], b["b"]]}))
        if len(subs_) > 2:
            f_ghost.append((t, {"key": "3lines", "t": t, "why": "%d subtitle-like lines at once (max 2)" % len(subs_), "texts": [r["txt"] for r in subs_], "boxes": [r["b"] for r in subs_]}))
        # (b) a second subtitle-like line outside the band = leftover / second band
        for r in L:
            if r.get("ocls") == "subish":
                f_left.append((t, {"key": "2band", "t": t, "why": "subtitle-like line outside the subtitle band (second band / old subtitle?) '%s'" % r["txt"], "texts": [r["txt"]], "boxes": [r["b"]], "severity": "warn"}))
        # (c) garbled subtitle text = two texts merged by the reader (ghost under the new subtitle)
        if subs_:
            toks = [t_ for r in subs_ for t_ in re.findall(r"[A-Za-z']+", r["txt"])]
            bad = misspelled(toks) if toks else []
            expected_words = set(norm(cue_at(t)[2])) if cue_at(t) else set()
            bad = [b for b in bad if b.lower() not in expected_words]
            if bad and (len(bad) >= 2 or any(len(b) >= 7 for b in bad)) and (cues is None or not cue_at(t)):
                f_ghost.append((t, {"key": "garbled", "t": t, "why": "subtitle reads as garbage %s - two texts on top of each other?" % bad, "texts": [r["txt"] for r in subs_], "boxes": [r["b"] for r in subs_], "severity": "fail"}))
        # (d) position jump vs the band
        if band:
            for r in subs_:
                if len(subs_) == 1 and abs(r["cy"] - band["cy"]) > 0.6 * band["h"]:
                    f_jump.append((t, {"key": "jump", "t": t, "why": "subtitle line %.0f px off its usual place" % (r["cy"] - band["cy"]), "texts": [r["txt"]], "boxes": [r["b"]]}))
                if abs(((r["b"][0] + r["b"][2]) / 2) - W / 2) > 0.04 * W:
                    f_jump.append((t, {"key": "xshift", "t": t, "why": "subtitle not centred (%.0f px)" % ((r["b"][0] + r["b"][2]) / 2 - W / 2), "texts": [r["txt"]], "boxes": [r["b"]], "severity": "warn"}))
        # (e) a graphic in the subtitle band while subtitles are (or should be) on screen (OCR guess; with layers the
        # rendered alpha decides instead - layer_onetext())
        if band and lay is None:
            for r in L:
                if r.get("ocls") in ("gfx",) and r["b"][3] > band["y0"] and r["b"][1] < band["y1"] and r["b"][2] > band.get("x0", 0.25 * W) and r["b"][0] < band.get("x1", 0.75 * W):
                    if subs_ or cue_at(t):
                        f_cover.append((t, {"key": "cover", "t": t, "why": "graphic text '%s' inside the subtitle band" % r["txt"], "texts": [r["txt"]], "boxes": [r["b"]] + [s["b"] for s in subs_]}))
        # (f) compare with the expected cue
        if cues is not None:
            c = cue_at(t)
            if near_boundary(t): continue
            if c and not subs_:
                subs_ = band_reocr(t)          # Vision sometimes drops a whole line on a busy frame: second look at the band crop
            got = " ".join(r["txt"] for r in subs_)
            if c and not subs_:
                gfx_in_band = [r for r in L if band and r.get("ocls") == "gfx" and r["b"][3] > band["y0"] and r["b"][1] < band["y1"]]
                if gfx_in_band: f_cover.append((t, {"key": "hidden", "t": t, "why": "expected cue '%s' not readable, graphic in the band" % c[2], "texts": [r["txt"] for r in gfx_in_band], "boxes": [r["b"] for r in gfx_in_band]}))
                else: f_cue.append((t, {"key": "missing", "t": t, "why": "expected cue not on screen (even on a band re-read): '%s'" % c[2], "texts": [], "boxes": []}))
            elif not c and subs_:
                f_left.append((t, {"key": "nocue", "t": t, "why": "subtitle text on screen but no cue at this time: '%s'" % got, "texts": [got], "boxes": [r["b"] for r in subs_]}))
            elif c and subs_:
                e_, g_ = " ".join(norm(c[2])), " ".join(norm(got))
                ratio = difflib.SequenceMatcher(None, e_, g_).ratio()
                if ratio < CUE_OK and not (e_.startswith(g_) and len(g_) > 3):
                    other = [q for q in cues if q is not c and difflib.SequenceMatcher(None, " ".join(norm(q[2])), g_).ratio() > 0.85]
                    garbage = [x for x in misspelled(re.findall(r"[A-Za-z']+", got)) if x.lower() not in set(norm(c[2]))]
                    if other: key, why = "timing", "shows the neighbour cue '%s' (expected '%s') - cue timing off" % (other[0][2], c[2])
                    elif garbage: key, why = "ghost_vs_cue", "reads '%s' vs expected '%s' (%.2f), garbage %s - text over text" % (got, c[2], ratio, garbage)
                    else: key, why = "wrong_word", "reads '%s' vs expected '%s' (%.2f)" % (got, c[2], ratio)
                    tgt = f_ghost if key == "ghost_vs_cue" else f_cue
                    tgt.append((t, {"key": key, "t": t, "why": why, "texts": [got, c[2]], "boxes": [r["b"] for r in subs_]}))

    def emit(found, dest, name, col=RED):
        for sp in spans(found):
            t, it = sp["all"][len(sp["all"]) // 2]
            if it["key"] in ("missing", "nocue", "timing", "wrong_word") and sp["n"] < 2:
                it = dict(it, severity="warn", why=it["why"] + " [1 sample only - OCR miss or <0.5 s timing drift; look at the crop]")
            elif it["key"] in ("missing", "nocue", "timing", "wrong_word") and stale_subs:
                it = dict(it, severity="warn", why=it["why"] + " [subtitle element changed after this FINAL was assembled - cue times are the NEW ones; re-assemble, then re-check]")
            boxes = [(b, col, None) for b in it["boxes"]]
            if band: boxes.append(([band.get("x0", 0.2 * W), band["y0"], band.get("x1", 0.8 * W), band["y1"]], BLU, "band"))
            e = ev.save(t, name, boxes, pad=120) if it["boxes"] else ev.save(t, name, [], full=True)
            dest.append({"atom": "tl", "tl": round(sp["s"], 2), "tl_end": round(sp["e"], 2), "tc": "%s-%s" % (tc(sp["s"]), tc(sp["e"])), "frames": sp["n"],
                         "problem": it["why"], "texts": it["texts"][:3], "severity": it.get("severity", "fail"), "rule": "r21" if "cover" in name else "r52", "evidence": e})

    emit(f_ghost, k0, "ghost"); emit(f_left, k1, "leftover"); emit(f_jump, k2, "position"); emit(f_cover, kx, "cover", MAG); emit(f_cue, km, "cue")
    k29, k1g, lsrc = [], [], None
    if lay is not None:
        lx, k29, k1g, lsrc = layer_onetext(lay, ev, W, H, rows)
        kx += lx
        for st_ in lay.stale:
            km.append({"atom": st_.split(":")[0], "tl": 0.0, "tc": "0:00.0", "problem": "STALE FINAL: " + st_, "severity": "warn", "rule": "x_0", "route": "eb-assembler",
                       "fix": "re-assemble the final from the current elements, then re-run c_onetext/c_spatial", "evidence": "timeline.json layers vs element render.json"})
    # second band check (persistent centred lines elsewhere) -> k2
    sb = [o for o in objs if o["cls"] == "subish" and o["e"] - o["s"] >= 1.0]
    for o in sb:
        mid = o["obs"][len(o["obs"]) // 2]
        k2.append({"atom": o["id"], "tl": o["s"], "tl_end": o["e"], "tc": "%s-%s" % (tc(o["s"]), tc(o["e"])), "problem": "second subtitle-like band at y=%.0f: '%s'" % (mid["cy"], o["text"]),
                   "severity": "warn", "rule": "r52", "evidence": ev.save(mid["t"], "band2", [(mid["b"], RED, None)])})
    labels = ebio.required_checks("c_onetext")
    lab = lambda i, d: labels[i] if i < len(labels) else d
    n = len(frames); bandtxt = ("band y %.0f-%.0f px (%s)" % (band["y0"], band["y1"], band["src"])) if band else "no subtitle band found"
    base = "%d frames OCR'd (%s .. %s), %s" % (n, tc(S["start"]), tc(S["end"]), bandtxt)
    checks = [chk("k_onetext_0", lab(0, "No double subtitles"), k0, base + ", no overlapping/garbled subtitle lines"),
              chk("k_onetext_1", lab(1, "No leftover old text"), k1, base + ", no text in band without a cue / no second band"),
              chk("k_onetext_2", lab(2, "Subtitles in one place"), k2, base + ", every subtitle line within 0.6 line-heights of the band centre"),
              chk("k_onetext_x0", lab(3, "Card does not cover subtitles"), kx, base + (", rendered graphic alpha never touches a shown subtitle (%s)" % lsrc if lsrc else ", no graphic text inside the subtitle band"))]
    if lay is not None:
        checks.append(chk("k_ref_29", lab(4, "Step label or fact not in the subtitle zone at the same moment"), k29,
                          "%s; no graphic ink inside the subtitle band y %.0f-%.0f px while a cue is shown" % (lsrc, (lay.band or [0, 0, 0, 0])[1], (lay.band or [0, 0, 0, 0])[3])))
        checks.append(chk("k_onetext_one_gfx", "One graphic text idea at a time besides the running subtitle", k1g,
                          "%s; never two graphics with visible ink at the same moment" % lsrc))
    else:
        checks.append({"id": "k_ref_29", "label": lab(4, "Step label or fact not in the subtitle zone at the same moment"), "result": "NA",
                       "evidence": "no rendered layers (timeline.layers + gfx render.mov) - covered only by the OCR check k_onetext_x0", "items": []})
    if cues is not None:
        checks.append(chk("k_onetext_cue", "OCR subtitle = expected cue (%s)" % cue_src, km, base + ", every sampled cue matches (ratio >= %.2f)" % CUE_OK))
    else:
        checks.append({"id": "k_onetext_cue", "label": "OCR subtitle = expected cue", "result": "NA", "evidence": "no subs.json+timeline.json and no --srt", "items": []})
    return checks


# ---------------- layers (what was really composited: subs.mov cue rects + gfx render.mov alpha) - 2026-11-22
def apply_layers(rows, objs, L, W, H):
    """Re-label OCR rows/objects with layer truth. Row 'sub' = inside the drawn rect of the cue shown at that time;
    'gfx' = inside the rendered alpha box of a graphic visible at that time (r['layer'] = G id); steady text that belongs
    to no layer = in-scene text ('scene', r['unlayered']=True) - signs, prints, packaging. Returns counts."""
    padc = 0.012 * H; n = collections.Counter()
    for r in rows:
        q = L.cue_at(r["t"], tol=0.05)
        if q and q.get("rect"):
            rc = [q["rect"][0] - padc, q["rect"][1] - padc, q["rect"][2] + padc, q["rect"][3] + padc]
            if inter_frac(r["b"], rc) >= 0.5:
                r["cls"] = "sub"; r["layer"] = q["id"]; r.pop("ocls", None); n["sub"] += 1; continue
        hit = None
        for g in L.gfx_at(r["t"]):
            gb = L.box_at(g, r["t"])
            if gb and inter_frac(r["b"], [gb[0] - padc, gb[1] - padc, gb[2] + padc, gb[3] + padc]) >= 0.5: hit = g; break
        if hit:
            if r["cls"] == "sub": r["cls"] = "other"
            r["ocls"] = "gfx"; r["layer"] = hit["id"]; r.setdefault("obj", hit["id"]); n["gfx"] += 1
        elif not L.subs and L.band and L.band[1] <= r["cy"] <= L.band[3] and abs(r["cx"] - W / 2) < 0.12 * W and len(re.findall(r"[A-Za-z]", r["txt"])) >= 3:
            r["cls"] = "sub"; r.pop("ocls", None); n["sub_band"] += 1     # no current subtitle layer: centred Latin line in the style band
        elif r.get("ocls") == "gfx":
            r["ocls"] = "scene"; r["unlayered"] = True; n["scene"] += 1
        elif r["cls"] == "sub":
            n["sub_no_cue"] += 1      # text in the band with no cue shown = leftover / ghost candidate (onetext decides)
    for o in objs:
        lay = collections.Counter(x.get("layer") for x in o["obs"] if x.get("ocls") == "gfx")
        if all(x["cls"] == "sub" for x in o["obs"]): o["cls"] = "sub"
        elif lay: o["cls"] = "gfx"; o["layer"] = lay.most_common(1)[0][0]
        elif o["cls"] == "gfx": o["cls"] = "scene"; o["unlayered"] = True
        for x in o["obs"]:
            if x["cls"] != "sub": x["ocls"] = "gfx" if o["cls"] == "gfx" else ("subish" if o["cls"] == "subish" else x.get("ocls", "scene"))
    return dict(n)


MIN_INK_CELLS = 3   # graphic ink of >= 3 mask cells (8x8 px at 2160p each) inside a rect counts as touching it


def _pad(b, p): return [b[0] - p, b[1] - p, b[2] + p, b[3] + p]


def _emit_layer(found, dest, ev, name, W, H, min_span=0.2, rule="r21", route="eb-motion", fix=""):
    sc = H / 1080.0
    for sp in spans(found, gap=0.25):
        t, it = max(sp["all"], key=lambda x: x[1].get("score", 0))
        boxes = [(b, c, l) for b, c, l in it["boxes"] if b]
        e = ev.save(t, name + "_" + it["key"], boxes, pad=int(120 * sc)) if boxes else ev.save(t, name, [], full=True)
        dur = sp["e"] - sp["s"]
        sev = it.get("severity", "fail")
        if sev == "fail" and dur < min_span and sp["n"] < 2: sev = "warn"
        dest.append({"atom": it.get("atom", it["key"]), "tl": round(sp["s"], 2), "tl_end": round(sp["e"], 2), "tc": "%s-%s" % (tc(sp["s"]), tc(sp["e"])),
                     "frames": sp["n"], "problem": it["why"], "severity": sev, "rule": it.get("rule", rule), "route": route,
                     "fix": it.get("fix", fix), "evidence": e, "score": round(it.get("score", 0), 3), "frame_t": round(t, 3)})


def layer_onetext(L, ev, W, H, rows=None):
    """k_onetext_x0 (graphic ink over the drawn subtitle while it is shown), k_ref_29 (graphic ink inside the subtitle band
    while a cue is shown), one graphic idea at a time. Uses every alpha mask (10 per second). Subtitle rects come from the
    subtitle layer; when that layer is stale (changed after the assembly) from the OCR'd subtitle lines of the nearest
    scanned frame (<= 0.3 s away)."""
    cell = (W / 480.0) * (H / 270.0); f_cov, f_zone, f_one = [], [], []
    ocr = collections.defaultdict(list)
    for r in rows or []:
        if r["cls"] == "sub": ocr[r["t"]].append(r)
    ots = sorted(ocr)

    def cue(t):
        q = L.cue_at(t)
        if q or L.subs or not ots: return q
        tn = min(ots, key=lambda x: abs(x - t))
        if abs(tn - t) > 0.3: return None
        rs = ocr[tn]
        return {"id": "OCR@%s" % tc(tn), "rect": [min(r["b"][0] for r in rs), min(r["b"][1] for r in rs), max(r["b"][2] for r in rs), max(r["b"][3] for r in rs)],
                "text": " ".join(r["txt"] for r in sorted(rs, key=lambda r: r["cy"]))}
    for g in L.gfx:
        for i, t in enumerate(g["mask_t"]):
            gb = g["boxes"][i]
            if not gb: continue
            q = cue(t)
            if not q or not q.get("rect"): continue
            moved = g["subs_moved"]
            px = L.ink_px(g, t, _pad(q["rect"], 0.01 * H))
            if px >= MIN_INK_CELLS * cell and not moved:
                f_cov.append((t, {"key": g["id"], "atom": g["id"], "score": px / cell,
                                  "why": "graphic %s (%s) draws over the subtitle %s '%s' (%.0f ink cells on the cue rect, phase %s)" % (g["id"], g["layer"], q["id"], q["text"][:40], px / cell, L.phase(g, t)),
                                  "boxes": [(gb, RED, g["id"]), (q["rect"], BLU, q["id"])], "fix": "r21: move/shrink %s off the subtitle; subtitles stay" % g["id"]}))
            if L.band:
                bpx = L.ink_px(g, t, L.band)
                if bpx >= MIN_INK_CELLS * cell and not moved:
                    f_zone.append((t, {"key": g["id"], "atom": g["id"], "score": bpx / cell,
                                       "why": "graphic %s in the subtitle band (y %.0f-%.0f) while cue %s is shown (%.0f ink cells, phase %s)" % (g["id"], L.band[1], L.band[3], q["id"], bpx / cell, L.phase(g, t)),
                                       "boxes": [(gb, RED, g["id"]), (L.band, BLU, "band")], "fix": "r21: keep %s above the band while subtitles run" % g["id"]}))
    ts = sorted({t for g in L.gfx for t in g["mask_t"]})
    for t in ts:
        vis = [g for g in L.gfx_at(t) if L.box_at(g, t)]
        if len(vis) >= 2:
            f_one.append((t, {"key": "+".join(g["id"] for g in vis), "atom": vis[0]["id"], "score": len(vis),
                              "why": "%d graphics visible at once: %s" % (len(vis), ", ".join("%s '%s'" % (g["id"], g["text"][:24]) for g in vis)),
                              "boxes": [(L.box_at(g, t), RED, g["id"]) for g in vis], "fix": "one graphic idea at a time: shift one of them in time"}))
    kx, k29, k1 = [], [], []
    _emit_layer(f_cov, kx, ev, "layer_cover", W, H); _emit_layer(f_zone, k29, ev, "layer_band", W, H); _emit_layer(f_one, k1, ev, "layer_two", W, H, rule="c_onetext")
    src = "rendered layers: %s%s" % ("; ".join(L.src), "" if L.subs else "; subtitle rects from OCR of the FINAL (subtitle layer stale/absent)")
    return kx, k29, k1, src


def spatial_layers(ctx, S, rows, objs, L, W, H, onetext_checks, dense):
    """c_spatial on the rendered alpha of every graphic + real face/hand/person boxes on the FINAL frames."""
    import cv2, vision
    ev = Evidence(ctx.video, os.path.join(ctx.out, "40_checks/evidence_c_spatial"), "40_checks/evidence_c_spatial")
    sc = H / 1080.0; cell = (W / 480.0) * (H / 270.0)
    byt = {}
    for f in list(S["frames"]) + list(dense): byt.setdefault(round(f["t"], 3), f)
    frames = [byt[t] for t in sorted(byt)]
    K = collections.defaultdict(list)
    f_face, f_hand, f_obj, f_edge, f_safe, f_ov = [], [], [], [], [], []
    n_face_frames = 0
    for f in frames:
        t = f["t"]; faces = [x for x in f.get("faces", []) if x["c"] >= 0.5]
        if faces: n_face_frames += 1
        q = L.cue_at(t)
        for fc in faces:   # the subtitle layer over a face (subs stay - r21 - so this routes to the cutter / framing)
            if q and q.get("rect") and inter_frac(fc["b"], q["rect"]) >= FACE_HARD:
                f_face.append((t, {"key": "sub_" + q["id"], "atom": q["id"], "score": inter_frac(fc["b"], q["rect"]), "rule": "r21",
                                   "why": "subtitle %s over a face (%.0f%% of face box)" % (q["id"], 100 * inter_frac(fc["b"], q["rect"])),
                                   "boxes": [(q["rect"], BLU, q["id"]), (fc["b"], YEL, "face")], "fix": "reframe/punch so her face is above the band"}))
        for g in L.gfx_at(t):
            gb = L.box_at(g, t)
            if not gb: continue
            if g["layer"] not in ("behind_model", "full"):
                for fc in faces:
                    c = L.cover(g, t, fc["b"])
                    if c >= FACE_HARD:
                        f_face.append((t, {"key": g["id"], "atom": g["id"], "score": c, "why": "graphic %s ink covers %.0f%% of a face box (phase %s)" % (g["id"], 100 * c, L.phase(g, t)),
                                           "boxes": [(gb, RED, g["id"]), (fc["b"], YEL, "face")], "fix": "r19: move %s to the free side" % g["id"]}))
                for hd in f.get("hands", []):
                    c = L.cover(g, t, hd["b"])
                    if c > HAND_HARD:
                        f_hand.append((t, {"key": g["id"], "atom": g["id"], "score": c, "why": "graphic %s ink covers %.0f%% of a hand box (phase %s)" % (g["id"], 100 * c, L.phase(g, t)),
                                           "boxes": [(gb, RED, g["id"]), (hd["b"], YEL, "hand")], "fix": "r19: move %s off her hand" % g["id"]}))
                for so in f.get("salient", []):
                    sb = so["b"]; area = (sb[2] - sb[0]) * (sb[3] - sb[1]) / (W * H)
                    if area > 0.45 or any(iou(sb, p["b"]) > 0.5 for p in f.get("people", [])) or inter_frac(sb, gb) > 0.8: continue
                    c = L.cover(g, t, sb)
                    if c > 0.30:
                        f_obj.append((t, {"key": g["id"], "atom": g["id"], "score": c, "severity": "warn", "why": "graphic %s ink covers %.0f%% of the main object box (salient)" % (g["id"], 100 * c),
                                          "boxes": [(gb, RED, g["id"]), (sb, YEL, "object")]}))
    # edges / safe area on the alpha box during the HOLD phase (slide-ins and fly-outs are allowed to cross the edge)
    e_px, tol = max(EDGE_PX * sc, W / 480.0), 5 * sc
    for g in L.gfx:
        for i, t in enumerate(g["mask_t"]):
            b = g["boxes"][i]
            if not b or L.phase(g, t) != "hold" or g["layer"] == "full": continue
            if not (b[0] < TITLE_SAFE * W - 2 * tol or b[1] < TITLE_SAFE * H - 2 * tol or b[2] > (1 - TITLE_SAFE) * W + 2 * tol or b[3] > (1 - TITLE_SAFE) * H + 2 * tol): continue
            b = L.exact_box(g, t) or b        # full-resolution alpha box before judging the margins (mask cells are 8 px)
            if b[0] <= e_px or b[1] <= e_px or b[2] >= W - e_px or b[3] >= H - e_px:
                f_edge.append((t, {"key": g["id"], "atom": g["id"], "score": 1, "why": "graphic %s ink touches the frame edge in its hold (box %s)" % (g["id"], b), "boxes": [(b, RED, g["id"])]}))
            elif b[0] < ACTION_SAFE * W - tol or b[1] < ACTION_SAFE * H - tol or b[2] > (1 - ACTION_SAFE) * W + tol or b[3] > (1 - ACTION_SAFE) * H + tol:
                f_safe.append((t, {"key": g["id"], "atom": g["id"], "score": 0.5, "why": "graphic %s outside action-safe 3.5%% in its hold (box %s)" % (g["id"], b), "boxes": [(b, YEL, g["id"])]}))
            elif b[0] < TITLE_SAFE * W - 2 * tol or b[1] < TITLE_SAFE * H - 2 * tol or b[2] > (1 - TITLE_SAFE) * W + 2 * tol or b[3] > (1 - TITLE_SAFE) * H + 2 * tol:
                f_safe.append((t, {"key": g["id"], "atom": g["id"], "score": 0.2, "severity": "warn", "why": "graphic %s outside title-safe 5%% in its hold (box %s)" % (g["id"], b), "boxes": [(b, YEL, g["id"])]}))
    # two graphics drawing over each other + OCR text lines of graphics overlapping (map labels)
    for t in sorted({t for g in L.gfx for t in g["mask_t"]}):
        vis = [g for g in L.gfx_at(t) if L.box_at(g, t)]
        for i in range(len(vis)):
            for j in range(i + 1, len(vis)):
                a, b = vis[i], vis[j]; ma, mb = L.mask_at(a, t), L.mask_at(b, t)
                if ma is None or mb is None: continue
                inter = float((ma * mb).sum())
                if inter >= MIN_INK_CELLS:
                    f_ov.append((t, {"key": a["id"] + "+" + b["id"], "atom": a["id"], "score": inter, "rule": "r19", "why": "graphics %s and %s draw over each other (%.0f cells)" % (a["id"], b["id"], inter),
                                     "boxes": [(L.box_at(a, t), RED, a["id"]), (L.box_at(b, t), MAG, b["id"])]}))
    byf = collections.defaultdict(list)
    for r in rows:
        if r.get("layer", "").startswith("G") and r.get("ocls") == "gfx": byf[r["fi"]].append(r)
    for fi, Lr in byf.items():
        for i in range(len(Lr)):
            for j in range(i + 1, len(Lr)):
                a, b = Lr[i], Lr[j]
                o = max(inter_frac(a["b"], b["b"]), inter_frac(b["b"], a["b"]))
                vy = min(a["b"][3], b["b"][3]) - max(a["b"][1], b["b"][1]); vx = min(a["b"][2], b["b"][2]) - max(a["b"][0], b["b"][0])
                if o > 0.10 and vy > 0.4 * min(a["h"], b["h"]) and vx > 0.3 * min(a["b"][2] - a["b"][0], b["b"][2] - b["b"][0]):
                    f_ov.append((a["t"], {"key": "%s:%s+%s" % (a["layer"], a["txt"][:10], b["txt"][:10]), "atom": a["layer"], "score": o, "rule": "r19",
                                          "why": "text lines of %s overlap: '%s' x '%s' (%.0f%%)" % (a["layer"], a["txt"], b["txt"], 100 * o), "boxes": [(a["b"], RED, "A"), (b["b"], MAG, "B")]}))
    # body: share of a graphic's ink on her person matte (<= 4 frames per graphic, hold phase)
    mcache = os.path.join(ctx.cache, "masks"); os.makedirs(mcache, exist_ok=True)
    body_share, body_items = {}, []
    for g in L.gfx:
        if g["layer"] in ("behind_model", "full"): continue
        ts = [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i] and L.phase(g, t) == "hold"] or [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i]]
        pick = ts if len(ts) <= 4 else [ts[int(k * (len(ts) - 1) / 3)] for k in range(4)]
        best = (0.0, None)
        for t in pick:
            mp = os.path.join(mcache, "%s_%07.3f.png" % (SC.video_key(ctx.video), t))
            if os.path.exists(mp): m = cv2.imread(mp, cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0
            else:
                rr = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % t, "-i", ctx.video, "-frames:v", "1", "-vf", "scale=960:-2",
                                     "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, stdin=subprocess.DEVNULL)
                img = cv2.imdecode(np.frombuffer(rr.stdout, np.uint8), cv2.IMREAD_COLOR)
                if img is None: continue
                m = vision.person_mask(img, 1); cv2.imwrite(mp, (m * 255).astype(np.uint8))
            ink = L.mask_at(g, t)
            if ink is None or ink.sum() == 0: continue
            mm = cv2.resize(m, (ink.shape[1], ink.shape[0]), interpolation=cv2.INTER_AREA) > 0.5
            share = float((ink * mm).sum() / ink.sum())
            if share > best[0]: best = (share, t)
        body_share[g["id"]] = best
        if best[0] > BODY_WARN:
            t = best[1]
            body_items.append({"atom": g["id"], "tl": round(t, 2), "tc": tc(t), "problem": "graphic %s: %.0f%% of its ink sits on her silhouette (person matte)" % (g["id"], 100 * best[0]),
                               "severity": "warn", "rule": "r19", "route": "eb-motion", "evidence": ev.save(t, "body_" + g["id"], [(L.box_at(g, t), RED, g["id"])], pad=int(100 * sc)), "score": round(best[0], 2)})
    _emit_layer(f_face, K["face"], ev, "face", W, H, rule="r19"); _emit_layer(f_hand, K["hand"], ev, "hand", W, H, rule="r19")
    _emit_layer(f_obj, K["object"], ev, "object", W, H, rule="r19"); _emit_layer(f_edge, K["clip"], ev, "edge", W, H, min_span=0.9, rule="r19")
    _emit_layer(f_safe, K["unsafe"], ev, "safe", W, H, min_span=0.9, rule="r19"); _emit_layer(f_ov, K["labels"], ev, "labels", W, H, min_span=0.5, rule="r19")
    # behind-model words (k4 matte clean = manual look; k5 readable = OCR of that layer vs its spec text)
    k4, k5 = [], []
    for g in [g for g in L.gfx if g["layer"] == "behind_model"]:
        mids = [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i] and L.phase(g, t) == "hold"]
        t = mids[len(mids) // 2] if mids else (g["s"] + g["e"]) / 2
        e = ev.save(t, "behind_" + g["id"], [(L.box_at(g, t), MAG, g["id"])], pad=int(160 * sc))
        k4.append({"atom": g["id"], "tl": round(t, 2), "tc": tc(t), "problem": "behind-model graphic %s -> MANUAL halo/fringe/flicker look at the crop and 3 neighbour frames" % g["id"], "severity": "warn", "rule": "r80", "evidence": e})
        reads = [r["txt"] for r in rows if r.get("layer") == g["id"]]
        want = " ".join(norm(g["text"]))
        best = max((difflib.SequenceMatcher(None, want, " ".join(norm(x))).ratio() for x in reads), default=0.0)
        if want and best < 0.8:
            k5.append({"atom": g["id"], "tl": round(t, 2), "tc": tc(t), "problem": "word behind the model not readable: best OCR '%s' vs '%s' (%.2f)" % ((max(reads, key=len) if reads else ""), g["text"], best), "severity": "fail", "rule": "x_12", "evidence": e})
    k7 = [dict(i) for c in (onetext_checks or []) if c["id"] == "k_onetext_x0" for i in c["items"]]
    # k_ref_49: name / place / card on the side opposite her face, never crossing face or body
    k49 = []
    for g in L.gfx:
        if g["layer"] in ("behind_model", "full") or not g["text"].strip(): continue
        hold = [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i] and L.phase(g, t) == "hold"]
        if not hold: continue
        tm = hold[len(hold) // 2]
        fr = min((f for f in frames if f.get("faces")), key=lambda f: abs(f["t"] - tm), default=None)
        gb = L.box_at(g, tm)
        crossed = [i for i in K["face"] if i["atom"] == g["id"]]
        if crossed: k49.append(dict(crossed[0], problem="card %s crosses her face: " % g["id"] + crossed[0]["problem"])); continue
        if body_share.get(g["id"], (0, None))[0] > BODY_WARN:
            t = body_share[g["id"]][1]
            k49.append({"atom": g["id"], "tl": round(t, 2), "tc": tc(t), "problem": "card %s crosses her body (%.0f%% of its ink on her matte)" % (g["id"], 100 * body_share[g["id"]][0]), "severity": "fail", "rule": "k_ref_49 / r19",
                        "route": "eb-motion", "evidence": ev.save(t, "body_" + g["id"], [(L.box_at(g, t), RED, g["id"])], pad=int(100 * sc))}); continue
        if fr and abs(fr["t"] - tm) <= 1.0 and gb:
            fc = max(fr["faces"], key=lambda x: (x["b"][2] - x["b"][0]) * (x["b"][3] - x["b"][1]))
            fx = (fc["b"][0] + fc["b"][2]) / 2; gx = (gb[0] + gb[2]) / 2
            if abs(fx - W / 2) > 0.10 * W and (fx - W / 2) * (gx - W / 2) > 0:
                k49.append({"atom": g["id"], "tl": round(tm, 2), "tc": tc(tm), "problem": "card %s sits on the same side as her face (face x %.0f, card x %.0f)" % (g["id"], fx, gx), "severity": "warn", "rule": "k_ref_49",
                            "route": "eb-motion", "evidence": ev.save(tm, "side_" + g["id"], [(gb, RED, g["id"]), (fc["b"], YEL, "face")], pad=int(100 * sc))})
    # contact frame of every graphic at hold middle (manual k2 object-of-talk look)
    sheet = []
    for g in L.gfx:
        hold = [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i] and L.phase(g, t) == "hold"] or [t for i, t in enumerate(g["mask_t"]) if g["boxes"][i]]
        if hold: t = hold[len(hold) // 2]; sheet.append(ev.save(t, "gfx_%s" % g["id"], [(L.box_at(g, t), GRN, g["id"])], full=True))
    labels = ebio.required_checks("c_spatial")
    lab = lambda i, d: labels[i] if i < len(labels) else d
    unl = len({o["id"] for o in objs if o.get("unlayered")})
    base = "%s; %d FINAL frames with face/hand/person boxes (%d with a face; scan 2 fps + cuts + 4 fps over every graphic), %d graphics, %d cues; %d steady OCR texts belong to no layer = in-scene text, ignored" % (
        "; ".join(L.src), len(frames), n_face_frames, len(L.gfx), len(L.subs), unl)
    tl = ctx.timeline or {}
    ins = ((tl.get("layers") or {}).get("placed") or {}).get("inserts", []) or (tl.get("layers") or {}).get("inserts", [])
    pip = [g for g in L.gfx if re.search(r"pip|circle|window|round", json.dumps(g.get("text", "")) + g["id"], re.I)]
    checks = [chk("k_spatial_0", lab(0, "Text not on the face"), K["face"], base + "; no graphic ink >= %.0f%% of a face box, no subtitle on a face" % (100 * FACE_HARD)),
              chk("k_spatial_1", lab(1, "Not over body or hand"), K["hand"] + body_items, base + "; no graphic ink > %.0f%% of a hand box; body share > %.0f%% = warn" % (100 * HAND_HARD, 100 * BODY_WARN)),
              chk("k_spatial_2", lab(2, "Not over the object of talk"), K["object"], base + "; no graphic ink over > 30% of a salient object (proxy). MANUAL: open gfx_G## frames",
                  extra={"manual": "for every gfx_G## frame in evidence_c_spatial: is the thing she talks about fully visible? if not -> r19/r20"}),
              chk("k_spatial_3", lab(3, "Not cut by the frame edge"), K["clip"] + K["unsafe"], base + "; every graphic's alpha box inside action-safe in its hold; title-safe misses = warn"),
              chk("k_spatial_4", lab(4, "Behind-model text: clean matte"), k4, (base + "; no behind-model graphic in timeline.layers") if not k4 else base,
                  extra={"manual": "open each behind_* crop at 200%: halo/colour fringe on her hair edge, text showing through her, flicker over 3 neighbouring frames"}),
              chk("k_spatial_5", lab(5, "Word behind the model readable"), k5, base + ("; behind-model words read back by OCR" if any(g["layer"] == "behind_model" for g in L.gfx) else "; no behind-model graphic")),
              chk("k_spatial_6", lab(6, "Map labels do not overlap"), K["labels"], base + "; no two graphics' ink overlaps and no two text lines of one graphic overlap"),
              chk("k_spatial_7", lab(7, "Graphics not on subtitles"), k7, base + "; see c_onetext k_onetext_x0 (rendered alpha vs drawn cue rect)"),
              chk("k_ref_49", lab(8, "Card opposite her face, not crossing face/body"), k49, base + "; every text graphic clear of face and body; side vs face checked at hold middle")]
    checks.append({"id": "k_ref_50", "label": lab(9, "Round face window"), "result": "NA" if not pip else "PASS", "pending": bool(pip), "items": [],
                   "evidence": ("no round picture-in-picture window in timeline.layers (graphics %s)" % ", ".join(g["id"] for g in L.gfx)) if not pip else "PiP candidates %s - MANUAL look" % [g["id"] for g in pip]})
    checks.append({"id": "k_ref_51", "label": lab(10, "Foreign clips framed in the video style"), "result": "NA" if not ins else "PASS", "pending": bool(ins), "items": [],
                   "evidence": "no inserts / foreign clips in timeline.layers.inserts" if not ins else "%d inserts - MANUAL look: style frame, no white squares, no source watermark" % len(ins)})
    return checks, sheet


# ---------------- c_spatial
def spatial(ctx, S, rows, band, objs, W, H, onetext_checks=None):
    import cv2, vision
    ev = Evidence(ctx.video, os.path.join(ctx.out, "40_checks/evidence_c_spatial"), "40_checks/evidence_c_spatial")
    frames = S["frames"]
    K = collections.defaultdict(list)
    gfx_objs = [o for o in objs if o["cls"] in ("gfx", "subish")]
    faces_at = {fi: [x for x in f.get("faces", []) if x["c"] >= 0.5] for fi, f in enumerate(frames)}
    # planned boxes (spec.json) become pseudo-observations at every sampled frame inside their time window
    planned = ctx.planned_gfx()
    pseudo = []
    for g in planned:
        b = [g["box_n"][0] * W, g["box_n"][1] * H, g["box_n"][2] * W, g["box_n"][3] * H]
        for fi, f in enumerate(frames):
            if g["s"] <= f["t"] <= g["e"]: pseudo.append({"fi": fi, "t": f["t"], "b": b, "h": b[3] - b[1], "txt": "[plan %s]" % g["id"], "obj": g["id"], "plan": g})

    def emit(key, found, name, cols=(RED, YEL)):
        for sp in spans(found, gap=1.1):
            t, it = max(sp["all"], key=lambda x: x[1].get("score", 0))
            e = ev.save(t, name, [(it["box"], cols[0], it.get("lab")), (it["other"], cols[1], it.get("olab"))] if it.get("other") else [(it["box"], cols[0], it.get("lab"))], pad=100)
            K[key].append({"atom": it["obj"], "tl": round(sp["s"], 2), "tl_end": round(sp["e"], 2), "tc": "%s-%s" % (tc(sp["s"]), tc(sp["e"])), "frames": sp["n"],
                           "problem": it["why"], "severity": it.get("severity", "fail"), "rule": it.get("rule", "r19"), "evidence": e, "score": round(it.get("score", 0), 2)})

    on_face, on_hand, on_body, on_obj, clip, unsafe, labels_ov, behind = [], [], [], [], [], [], [], []
    gfx_rows_at = collections.defaultdict(list)
    for r in rows:
        if r.get("ocls") in ("gfx", "subish"): gfx_rows_at[r["fi"]].append(r)
    obs = [r for r in rows if r.get("ocls") in ("gfx", "subish") or r["cls"] == "sub"] + pseudo
    for r in obs:
        f = frames[r["fi"]]; kind = "subtitle" if r.get("cls") == "sub" else ("planned" if r.get("plan") else "graphic")
        key = r.get("obj") or "sub"
        for fc in faces_at[r["fi"]]:
            a, bfrac = inter_frac(r["b"], fc["b"]), inter_frac(fc["b"], r["b"])
            if bfrac >= FACE_HARD:
                on_face.append((r["t"], {"key": key, "obj": key, "why": "%s '%s' over a face (%.0f%% of face)" % (kind, r["txt"], 100 * bfrac), "box": r["b"], "other": fc["b"], "lab": kind, "olab": "face", "score": bfrac, "rule": "r19"}))
        if kind != "subtitle":
            for hd in f.get("hands", []):
                hf = inter_frac(hd["b"], r["b"])
                if hf > HAND_HARD:
                    on_hand.append((r["t"], {"key": key, "obj": key, "why": "graphic '%s' over a hand (%.0f%% of hand box)" % (r["txt"], 100 * hf), "box": r["b"], "other": hd["b"], "lab": "gfx", "olab": "hand", "score": hf}))
            for so in f.get("salient", []):
                sb = so["b"]; area = (sb[2] - sb[0]) * (sb[3] - sb[1]) / (W * H)
                if area > 0.45 or any(iou(sb, p["b"]) > 0.5 for p in f.get("people", [])): continue
                if sum(inter_frac(sb, g["b"]) for g in gfx_rows_at.get(r["fi"], [])) > 0.15: continue   # the "object" is the card itself
                sf = inter_frac(sb, r["b"])
                if sf > 0.30:
                    on_obj.append((r["t"], {"key": key, "obj": key, "why": "graphic '%s' covers %.0f%% of the main object in frame (salient box)" % (r["txt"], 100 * sf), "box": r["b"], "other": sb, "lab": "gfx", "olab": "object", "score": sf, "severity": "warn"}))
        b = r["b"]
        if b[0] <= EDGE_PX or b[1] <= EDGE_PX or b[2] >= W - EDGE_PX or b[3] >= H - EDGE_PX:
            clip.append((r["t"], {"key": key, "obj": key, "why": "%s '%s' touches the frame edge (cut off)" % (kind, r["txt"]), "box": b, "lab": kind, "score": 1}))
        elif b[0] < ACTION_SAFE * W - 5 or b[1] < ACTION_SAFE * H - 5 or b[2] > (1 - ACTION_SAFE) * W + 5 or b[3] > (1 - ACTION_SAFE) * H + 5:
            unsafe.append((r["t"], {"key": key, "obj": key, "why": "%s '%s' outside action-safe (3.5%% margin)" % (kind, r["txt"]), "box": b, "lab": kind, "score": 0.5}))
        elif kind != "subtitle" and (b[0] < TITLE_SAFE * W - 10 or b[1] < TITLE_SAFE * H - 10 or b[2] > (1 - TITLE_SAFE) * W + 10 or b[3] > (1 - TITLE_SAFE) * H + 10):
            unsafe.append((r["t"], {"key": key, "obj": key, "why": "%s '%s' outside title-safe (5%% margin)" % (kind, r["txt"]), "box": b, "lab": kind, "score": 0.2, "severity": "warn"}))
    # an edge touch only counts if it is not a slide-in/out: the object must touch the edge in >= 2 samples and >= 30 % of its life
    life = collections.Counter(r.get("obj") for r in obs)
    cnt = collections.Counter(it["key"] for _, it in clip)
    span_of = lambda L, k: (max(t for t, it in L if it["key"] == k) - min(t for t, it in L if it["key"] == k)) if any(it["key"] == k for _, it in L) else 0
    clip = [(t, it) for t, it in clip if cnt[it["key"]] >= 2 and cnt[it["key"]] >= 0.3 * life[it["key"]] and span_of(clip, it["key"]) >= 0.9]
    ucnt = collections.Counter(it["key"] for _, it in unsafe)
    unsafe = [(t, it) for t, it in unsafe if ucnt[it["key"]] >= 2 and ucnt[it["key"]] >= 0.3 * life[it["key"]] and span_of(unsafe, it["key"]) >= 0.9]
    # map labels / graphic texts overlapping each other
    byf = collections.defaultdict(list)
    for r in obs:
        if r.get("cls") != "sub": byf[r["fi"]].append(r)
    for fi, L in byf.items():
        for i in range(len(L)):
            for j in range(i + 1, len(L)):
                a, b = L[i], L[j]
                if a.get("obj") == b.get("obj"): continue
                # e2e 2026-11-22: a "[plan G##]" pseudo row is the planned footprint of a graphic; its own OCR'd text lies inside
                # it by definition ('SAKURA' x '[plan G01]' 100 %). Only plan-vs-plan or text-vs-text overlaps are real.
                if (str(a.get("txt", "")).startswith("[plan ")) != (str(b.get("txt", "")).startswith("[plan ")): continue
                o = max(inter_frac(a["b"], b["b"]), inter_frac(b["b"], a["b"]))
                vy = min(a["b"][3], b["b"][3]) - max(a["b"][1], b["b"][1]); vx = min(a["b"][2], b["b"][2]) - max(a["b"][0], b["b"][0])
                if o > 0.10 and vy > 0.4 * min(a["h"], b["h"]) and vx > 0.3 * min(a["b"][2] - a["b"][0], b["b"][2] - b["b"][0]):
                    labels_ov.append((a["t"], {"key": "%s+%s" % (a.get("obj"), b.get("obj")), "obj": a.get("obj"), "why": "graphic texts overlap: '%s' x '%s' (%.0f%%)" % (a["txt"], b["txt"], 100 * o), "box": a["b"], "other": b["b"], "lab": "A", "olab": "B", "score": o}))
    # body + behind-the-model: person matte on the frames where a graphic meets a person box (max 4 frames per object)
    mask_frames = collections.defaultdict(list)
    for r in obs:
        if r.get("cls") == "sub": continue
        if any(inter_frac(r["b"], p["b"]) > 0.2 for p in frames[r["fi"]].get("people", [])): mask_frames[r.get("obj")].append(r)
    todo = {}
    for oid, L in mask_frames.items():
        pick = L if len(L) <= 4 else [L[int(i * (len(L) - 1) / 3)] for i in range(4)]
        for r in pick: todo.setdefault(r["t"], []).append(r)
    mcache = os.path.join(ctx.cache, "masks"); os.makedirs(mcache, exist_ok=True)
    cover = collections.defaultdict(list)
    for t, L in sorted(todo.items()):
        mp = os.path.join(mcache, "%s_%07.3f.png" % (SC.video_key(ctx.video), t))
        if os.path.exists(mp): m = cv2.imread(mp, cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0
        else:
            rr = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % t, "-i", ctx.video, "-frames:v", "1", "-vf", "scale=960:-2",
                                 "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
            img = cv2.imdecode(np.frombuffer(rr.stdout, np.uint8), cv2.IMREAD_COLOR)
            if img is None: continue
            m = vision.person_mask(img, 1); cv2.imwrite(mp, (m * 255).astype(np.uint8))
        s = m.shape[1] / W
        for r in L:
            b = [int(v * s) for v in r["b"]]
            sub = m[max(0, b[1]):b[3], max(0, b[0]):b[2]]
            if sub.size == 0: continue
            frac = float((sub > 0.5).mean())
            cover[r.get("obj")].append((t, frac, r))
    for oid, L in cover.items():
        fr = [x[1] for x in L]; t, frac, r = max(L, key=lambda x: x[1])
        if max(fr) > BODY_WARN:
            on_body.append((t, {"key": oid, "obj": oid, "why": "graphic '%s' sits %.0f%% on her silhouette (person matte)" % (r["txt"], 100 * frac), "box": r["b"], "lab": "gfx", "score": frac, "severity": "warn"}))
        plan = r.get("plan") or {}
        bad_read = sorted({x for (_, f_, rr) in L if f_ > 0.05 for x in misspelled(re.findall(r"[A-Za-z']+", rr["txt"]))})
        readings = collections.Counter(x["txt"] for o_ in objs if o_["id"] == oid for x in o_["obs"])
        if bad_read and len(readings) == 1: bad_read = []     # the same 'misspelled' reading every time = a foreign word (KNAFEH), not occlusion
        if bad_read: t, frac, r = max(((t_, f_, rr) for (t_, f_, rr) in L if f_ > 0.05 and misspelled(re.findall(r"[A-Za-z']+", rr["txt"]))), key=lambda x: x[1])
        is_behind = plan.get("layer") == "behind_model" or (max(fr) > 0.05 and bool(bad_read) and r["h"] > 0.04 * H)
        if is_behind:
            want = " ".join(v for v in (plan.get("text") or {}).values() if isinstance(v, str)) or None
            readable = not bad_read and max(fr) <= BEHIND_UNREADABLE
            if want:
                ratio = difflib.SequenceMatcher(None, " ".join(norm(want)), " ".join(norm(r["txt"]))).ratio(); readable = ratio >= 0.8
            jitter = float(np.std(fr)) if len(fr) > 1 else 0.0
            behind.append({"obj": oid, "t": t, "frac": max(fr), "jitter": jitter, "txt": r["txt"], "box": r["b"], "readable": readable, "bad": bad_read})
    emit("face", on_face, "face"); emit("hand", on_hand, "hand"); emit("body", on_body, "body"); emit("object", on_obj, "object")
    lsp = collections.defaultdict(list)
    for t, it in labels_ov: lsp[it["key"]].append(t)
    labels_ov = [(t, it) for t, it in labels_ov if len(lsp[it["key"]]) >= 2 and max(lsp[it["key"]]) - min(lsp[it["key"]]) >= 0.5]
    emit("clip", clip, "edge"); emit("unsafe", unsafe, "safe", (YEL, YEL)); emit("labels", labels_ov, "labels", (RED, MAG))
    k4, k5 = [], []
    for b in behind:
        e = ev.save(b["t"], "behind", [(b["box"], MAG, None)], pad=160)
        if not b["readable"]:
            k5.append({"atom": b["obj"], "tl": b["t"], "tc": tc(b["t"]), "problem": "word behind the model reads '%s' (broken: %s), %.0f%% of its box under her matte" % (b["txt"], b["bad"], 100 * b["frac"]), "severity": "fail", "rule": "x_12", "evidence": e})
        k4.append({"atom": b["obj"], "tl": b["t"], "tc": tc(b["t"]), "problem": "behind-model text: cover %.0f%%, cover jitter between samples %.2f -> MANUAL halo/fringe look at the crop" % (100 * b["frac"], b["jitter"]),
                   "severity": "warn", "rule": "r80", "evidence": e})
    # gfx over subtitles: reuse c_onetext's result if it ran
    k7 = []
    if onetext_checks:
        k7 = [dict(i) for c in onetext_checks if c["id"] == "k_onetext_x0" for i in c["items"]]
    # contact sheet of every graphic object at mid-life (for the manual 'object of talk' and 'matte' looks)
    sheet = []
    for o in gfx_objs[:60]:
        mid = o["obs"][len(o["obs"]) // 2]
        sheet.append(ev.save(mid["t"], "gfx_%s" % o["id"], [(mid["b"], GRN, o["id"])], full=True))
    labels = ebio.required_checks("c_spatial")
    lab = lambda i, d: labels[i] if i < len(labels) else d
    nf = len(frames); base = "%d sampled frames, %d graphic text objects, %d planned gfx" % (nf, len(gfx_objs), len(planned))
    nfaces = sum(1 for f in frames if f.get("faces"))
    checks = [chk("k_spatial_0", lab(0, "Text not on the face"), K["face"], base + ", faces found in %d frames, none under text" % nfaces),
              chk("k_spatial_1", lab(1, "Not over body or hand"), K["hand"] + K["body"], base + ", no graphic over a hand; body overlaps listed as warn"),
              chk("k_spatial_2", lab(2, "Not over the object of talk"), K["object"], base + ", no graphic over a salient object (proxy). MANUAL: open gfx_* frames in evidence_c_spatial and check the dish/object she names is visible",
                  extra={"manual": "for every gfx_T### frame: is the thing she talks about at that moment fully visible? if not -> r19/r20"}),
              chk("k_spatial_3", lab(3, "Not cut by the frame edge"), K["clip"] + K["unsafe"], base + ", no text touching the edge or outside action-safe; title-safe misses = warn"),
              chk("k_spatial_4", lab(4, "Behind-model text: clean matte"), k4, (base + ", no behind-model text found") if not k4 else base,
                  extra={"manual": "open each behind_* crop at 200%: halo/colour fringe on her hair edge, text showing through her, flicker of the cut-out over 3 neighbouring frames (extract them: ffmpeg -ss t-0.033 -frames:v 3)"}),
              chk("k_spatial_5", lab(5, "Word behind the model readable"), k5, (base + ", no behind-model word over %.0f%% hidden" % (100 * BEHIND_UNREADABLE))),
              chk("k_spatial_6", lab(6, "Map labels do not overlap"), K["labels"], base + ", no two graphic texts overlap by >10%"),
              chk("k_spatial_7", lab(7, "Graphics not on subtitles"), k7, base + ", see c_onetext k_onetext_x0" if onetext_checks else "c_onetext not run")]
    if not onetext_checks: checks[-1]["result"] = "NA"
    return checks, sheet


# ---------------- free zones
def free_zones(a):
    import cv2, vision
    ctx = Ctx(a)
    video = ctx.video
    if a.clip and ctx.project:
        src = {f["id"]: f for f in ctx.project.load("10_analysis/sources.json")["files"]}[a.clip]
        px = ctx.project.path("50_build/cache/proxy/%s.mp4" % a.clip)
        video = px if os.path.exists(px) else ctx.project.path(src["path"])
    meta = SC.probe(video); W, H = meta["w"], meta["h"]
    gw, gh = 32, 18
    hard = np.zeros((gh, gw), np.float32); soft = np.zeros((gh, gw), np.float32)

    def paint(grid, b, val, sx, sy, pad=0.0):
        bw, bh = b[2] - b[0], b[3] - b[1]
        x0, y0, x1, y1 = (b[0] - pad * bw) * sx, (b[1] - pad * bh) * sy, (b[2] + pad * bw) * sx, (b[3] + pad * bh) * sy
        grid[max(0, int(y0 * gh)):min(gh, int(np.ceil(y1 * gh))), max(0, int(x0 * gw)):min(gw, int(np.ceil(x1 * gw)))] += val

    n = 0; t = a.start
    while t <= a.end:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % t, "-i", video, "-frames:v", "1", "-vf", "scale=960:-2",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
        t += 1.0 / a.fps
        if img is None: continue
        h_, w_ = img.shape[:2]; d = vision.detect(img, fast_ocr=True); n += 1
        sx, sy = 1.0 / w_, 1.0 / h_
        for o in d["faces"]: paint(hard, o["b"], 1, sx, sy, pad=0.25)       # face + hair margin
        for o in d["hands"]: paint(hard, o["b"], 1, sx, sy, pad=0.10)
        for o in d["text"]:
            if o["c"] >= MIN_CONF: paint(hard, o["b"], 1, sx, sy, pad=0.10)   # signs / existing text
        for o in d["people"]: paint(soft, o["b"], 1, sx, sy)
        for o in d["salient"]:
            b = o["b"]
            if (b[2] - b[0]) * (b[3] - b[1]) * sx * sy < 0.45: paint(soft, b, 1, sx, sy)
    if not n: raise SystemExit("no frames read")
    blocked = hard > 0
    # subtitle band (style.json, --band, or default measured on Sakura v20: y 0.885-0.95)
    if a.band: y0, y1 = [float(v) for v in a.band.split(",")]
    elif ctx.style and isinstance(ctx.style.get("position"), dict) and "y0" in ctx.style["position"]: y0, y1 = ctx.style["position"]["y0"], ctx.style["position"]["y1"]
    else: y0, y1 = 0.87, 0.96
    blocked[int(y0 * gh):int(np.ceil(y1 * gh)), :] = True
    m = int(np.ceil(TITLE_SAFE * gw)), int(np.ceil(TITLE_SAFE * gh))
    blocked[:m[1], :] = blocked[-m[1]:, :] = True; blocked[:, :m[0]] = blocked[:, -m[0]:] = True
    softf = soft / n
    # maximal free rectangles (brute force on the 32x18 grid), score = area * (1 - soft occupancy)
    rects = []
    free = ~blocked
    for y0_ in range(gh):
        for x0_ in range(gw):
            if not free[y0_, x0_]: continue
            for y1_ in range(y0_ + 1, gh + 1):
                if not free[y0_:y1_, x0_].all(): break
                x1_ = x0_ + 1
                while x1_ < gw and free[y0_:y1_, x1_].all(): x1_ += 1
                area = (x1_ - x0_) * (y1_ - y0_) / (gw * gh)
                if area < 0.02: continue
                occ = float(softf[y0_:y1_, x0_:x1_].mean())
                rects.append((area * (1 - 0.7 * occ), [x0_ / gw, y0_ / gh, x1_ / gw, y1_ / gh], area, occ))
    rects.sort(key=lambda r: -r[0]); pick = []
    for r in rects:
        if all(iou(r[1], p[1]) < 0.3 for p in pick): pick.append(r)
        if len(pick) >= 6: break

    def zname(b):
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return min(ZONES, key=lambda z: (cx - (ZONES[z][0] + ZONES[z][2]) / 2) ** 2 + (cy - (ZONES[z][1] + ZONES[z][3]) / 2) ** 2)
    zfree = {z: round(float(free[int(b[1] * gh):int(np.ceil(b[3] * gh)), int(b[0] * gw):int(np.ceil(b[2] * gw))].mean()), 2) for z, b in ZONES.items()}
    out = {"schema": "free_zones/1", "made_by": "eb-screen-critics", "video": video, "clip": a.clip, "range": [a.start, a.end], "frames": n,
           "band": [y0, y1], "safe_margin": TITLE_SAFE,
           "free": [{"zone": zname(r[1]), "box": [round(v, 3) for v in r[1]], "box_1080p": [int(r[1][0] * 1920), int(r[1][1] * 1080), int(r[1][2] * 1920), int(r[1][3] * 1080)],
                     "area": round(r[2], 3), "on_person_or_object": round(r[3], 2)} for r in pick],
           "zone_free_fraction": zfree,
           "note": "boxes are normalised 0..1 of the CLIP frame; if the cutter reframes/crops the clip, map them through that crop"}
    if a.save:   # picture for the motion designer: mid frame, blocked cells dark, free boxes green
        tm = (a.start + a.end) / 2
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.3f" % tm, "-i", video, "-frames:v", "1", "-vf", "scale=960:-2", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            h_, w_ = img.shape[:2]; ov = img.copy()
            for yy in range(gh):
                for xx in range(gw):
                    if blocked[yy, xx]: cv2.rectangle(ov, (int(xx * w_ / gw), int(yy * h_ / gh)), (int((xx + 1) * w_ / gw), int((yy + 1) * h_ / gh)), (0, 0, 160), -1)
            img = cv2.addWeighted(ov, 0.45, img, 0.55, 0)
            for i, f in enumerate(out["free"]):
                b = f["box"]; cv2.rectangle(img, (int(b[0] * w_), int(b[1] * h_)), (int(b[2] * w_), int(b[3] * h_)), (0, 220, 0), 2)
                cv2.putText(img, "%d %s" % (i + 1, f["zone"]), (int(b[0] * w_) + 4, int(b[1] * h_) + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
            out["picture"] = os.path.splitext(a.save)[0] + ".jpg"; cv2.imwrite(out["picture"], img)
    return out


# ---------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "zones"]); ap.add_argument("target")
    ap.add_argument("--video"); ap.add_argument("--out"); ap.add_argument("--srt")
    ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float)
    ap.add_argument("--fps", type=float); ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--only", choices=["onetext", "spatial"]); ap.add_argument("--clip"); ap.add_argument("--band")
    ap.add_argument("--save"); ap.add_argument("--no-layers", action="store_true", help="ignore rendered layers (OCR + planned boxes only, old behaviour)")
    a = ap.parse_args()
    if a.cmd == "zones":
        a.fps = a.fps or 4.0
        if a.end is None: raise SystemExit("zones needs --start and --end")
        o = free_zones(a); s = json.dumps(o, ensure_ascii=False, indent=1)
        if a.save: open(a.save, "w").write(s)
        print(s); return
    ctx = Ctx(a); t0 = time.time()
    cuts = ctx.project.path("50_build/timeline.json") if (ctx.project and ctx.timeline) else "auto"
    S = SC.scan(ctx.video, ctx.cache, a.fps or 2.0, cuts, a.start, a.end, a.workers)
    t_scan = time.time() - t0
    if not S["frames"] or S["missing"] > 0.05 * S["planned"]:
        raise SystemExit("SCAN INCOMPLETE: %d of %d planned frames missing - no verdict written (a critic without frames must not PASS)" % (S["missing"], S["planned"]))
    W, H = S["meta"]["w"], S["meta"]["h"]
    rows = text_rows(S["frames"], W, H); band = learn_band(rows, W, H, ctx.style); classify_rows(rows, band, W, H); objs = track(rows, W)
    checked = "final" if "FINAL" in os.path.basename(ctx.video).upper() else os.path.basename(ctx.video)
    # layer truth (2026-11-22): the composited subtitle cues + rendered graphic alpha, when the project has them and the
    # video IS the assembled timeline (same frame count); an old final / proxy falls back to the OCR + planned-box guesses
    L, dense, lay_n = None, [], {}
    if ctx.project and ctx.timeline and not a.no_layers:
        import layers as LY
        if abs(S["meta"]["dur"] - float(ctx.timeline.get("dur") or 0)) < 0.1:
            L = LY.load(ctx.project, W, H, ctx.cache, log=print)
            if L is not None and not (L.subs or L.gfx): L = None
        else: print("layers skipped: video %.2f s != timeline %.2f s" % (S["meta"]["dur"], float(ctx.timeline.get("dur") or 0)))
    if L is not None:
        lay_n = apply_layers(rows, objs, L, W, H)
        for g in L.gfx:   # denser face/hand/person boxes while each graphic is on screen (4 fps on the FINAL)
            dense += SC.scan(ctx.video, ctx.cache, 4.0, "none", max(0.0, g["s"]), min(S["meta"]["dur"], g["e"]), a.workers)["frames"]
        print("layers:", "; ".join(L.src), "| OCR rows re-labelled:", lay_n, "| dense frames:", len(dense))
    res = {}
    ot = None
    if a.only != "spatial":
        ot = onetext(ctx, S, rows, band, objs, W, H, L); res["c_onetext"] = write_check(ctx, "c_onetext", ot, checked, {"layers": L.src if L else None})
    if a.only != "onetext":
        if L is not None: sp, sheet = spatial_layers(ctx, S, rows, objs, L, W, H, ot, dense)
        else: sp, sheet = spatial(ctx, S, rows, band, objs, W, H, ot)
        res["c_spatial"] = write_check(ctx, "c_spatial", sp, checked, {"layers": L.src if L else None})
    for e_ in EVIDENCE: e_.prune()
    span = S["end"] - S["start"]; tot = time.time() - t0
    print("video %s  %s-%s  frames %d (cuts %d)  scan %.0fs (new frames %d)  total %.0fs = %.0f s per minute of video" % (
        os.path.basename(ctx.video), tc(S["start"]), tc(S["end"]), len(S["frames"]), len(S["cuts"]), t_scan, S["new_frames"], tot, tot / (span / 60)))
    print("band:", {k: (round(v) if isinstance(v, float) else v) for k, v in (band or {}).items()})
    print("text objects: %s" % collections.Counter(o["cls"] for o in objs))
    for c, (v, p) in res.items():
        print("%s %s -> %s" % (v, c, p))
        for k in json.load(open(p))["checks"]:
            print("  %-4s %-13s %s  (%d items)" % (k["result"], k["id"], k["label"], len(k["items"])))
            for i in k["items"][:40]:
                print("       %-4s %-15s %s" % (i.get("severity", "fail"), i.get("tc", ""), i["problem"][:150]))


if __name__ == "__main__":
    main()
