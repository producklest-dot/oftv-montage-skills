"""eb-cut-critics shared helpers. Independent of eb-cutter's code on purpose (maker != critic): own energy measure,
own frame grabs from the 1080p proxies, own word placement by id range."""
import json, os, subprocess, sys, datetime
import numpy as np

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EDITOR, "tools"))
import ebio  # noqa: E402

CACHE = "50_build/cache/cut-critics"
SR, HOP = 16000, 0.005           # 5 ms hop (finer than the cutter's 10 ms; different window too)

# thresholds and their sources (see SKILL.md "Numbers")
FLASH_FRAMES = 3                  # brain k_seam_3: "flash of 1-3 frames"
MIN_PIECE = 0.35                  # rs13: shortest sanctioned piece 0.35 s (arrival micro-cut)
TAIL_MIN = HEAD_MIN = 0.08        # filler-removal: >= 0.1 s from a word (20 ms tolerance for frame quantisation)
SEAM_PAUSE_MIN = 0.25             # cutting-rhythm: snappiest target gap 0.25 s
PUNCH_MIN = 1.15                  # face-size change below 15 % is not a punch (dv_home_motion punches are 120-140 %)
PUNCH_HOLD_MIN = 3.0              # rs1: punch to ~140 % for 3-4 s and back -> shorter = ping-pong
STATIC_TALK_MAX = 12.0            # eb numbers glob_refs max_static_talk_s 12, pace_3, dv_home_pace + profile d_pace
PUNCH_VISIBLE = 1.24              # e2e 2026-11-22: a 1.0 -> 1.2 punch read as "barely visible" to the looking agent (0:09-0:23 was
                                  # judged one 14 s static shot); a framing change needs a scale ratio >= 1.25 (eb-cutter PUNCH 1.25)
EVENTS_PER_MIN = (2, 4)           # glob_refs gfx_per_min target 2-4 evenly; pace_3 angle/punch every 3-6 s
EVENT_GAP_MAX = 30.0              # "2 per minute evenly" -> no talk stretch of 30 s without any visual event
EXPLAIN_STATIC_MAX = 4.0          # k_ref_20 / rs31
DETAIL_EVERY = 40.0               # k_ref_24 / rs32


def project(argv):
    if len(argv) < 2: raise SystemExit("usage: %s <project>" % os.path.basename(argv[0]))
    P = ebio.Project(argv[1]); os.makedirs(P.path(CACHE), exist_ok=True); return P


def cache(P, *parts):
    p = P.path(os.path.join(CACHE, *parts)); os.makedirs(os.path.dirname(p), exist_ok=True); return p


def jload(p, d=None): return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d


def jsave(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True); json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


class Ctx:
    """Everything a critic needs about the cut: EDL, timeline (ebio), words by id range, sources, shots, story."""
    def __init__(self, P):
        self.P = P; self.edl = P.load("20_plan/edl.json"); self.W = P.words()
        self.S = {f["id"]: f for f in P.load("10_analysis/sources.json")["files"]}
        self.SH = {s["id"]: s for s in P.load("10_analysis/shots.json")["shots"]}
        wj = P.load("10_analysis/words.json"); self.PH = {p["id"]: p for p in wj["phrases"]}
        self.wph = {w: p["id"] for p in wj["phrases"] for w in p["w"]}
        self.story = P.load("20_plan/story.json", default={"beats": []})
        self.tl = P.timeline(write=False); self.fps = float(self.edl.get("fps") or 30)
        self.ec = {c["id"]: c for c in self.edl["clips"]}; self.pos = {c["id"]: c for c in self.tl["clips"]}
        self.A = [c for c in self.tl["clips"] if c["track"] == "A"]; self.B = [c for c in self.tl["clips"] if c["track"] != "A"]
        self.byf = {}
        for w in self.W.values(): self.byf.setdefault(w["f"], []).append(w)
        for f in self.byf: self.byf[f].sort(key=lambda w: w["s"])

    def clip_words(self, cid):
        """Words of an A clip by ID RANGE (w_in..w_out), with timeline times clamped to the clip (Whisper starts can be
        earlier than a refined cut; ebio.timeline() then drops them - see SKILL.md)."""
        c = self.ec[cid]; r = self.pos[cid]
        if not c.get("w_in"): return []
        out = []
        for w in self.byf[c["f"]]:
            if c["w_in"] <= w["id"] <= c["w_out"]:
                s = r["tl_s"] + max(0.0, w["s"] - r["raw"][0]); e = r["tl_s"] + min(r["raw"][1], w["e"]) - r["raw"][0]
                out.append(dict(w, tl=[round(s, 3), round(max(s, e), 3)]))
        return out

    def text_between(self, t0, t1):
        ws = [w for c in self.A for w in self.clip_words(c["id"]) if w["tl"][0] < t1 and w["tl"][1] > t0]
        return " ".join(w.get("fix") or w["t"] for w in ws)

    def shot_of(self, cid, raw_t=None):
        c = self.ec[cid]
        if c.get("shot") and c["shot"] in self.SH: return self.SH[c["shot"]]
        r = self.pos.get(cid, {}); t = raw_t if raw_t is not None else sum(r.get("raw", [0, 0])) / 2
        for s in self.SH.values():
            if s["f"] == c["f"] and s["s"] <= t <= s["e"]: return s
        return None

    def beat_of(self, cid): return self.ec[cid].get("beat")

    def covered(self, t, pad=0.08):
        return [b["id"] for b in self.B if b["tl_s"] <= t - pad and b["tl_e"] >= t + pad]

    def visible_segments(self):
        """Picture segments as the viewer sees them: A clips cut by B overlays. [(tl_s, tl_e, clip_id, track)]"""
        bounds = sorted(set([0.0, self.tl["dur"]] + [c["tl_s"] for c in self.tl["clips"]] + [c["tl_e"] for c in self.tl["clips"]]))
        segs = []
        for a, b in zip(bounds, bounds[1:]):
            if b - a < 1e-4: continue
            m = (a + b) / 2
            top = [c for c in self.B if c["tl_s"] <= m < c["tl_e"]] or [c for c in self.A if c["tl_s"] <= m < c["tl_e"]]
            if not top: continue
            cid = top[-1]["id"]
            if segs and segs[-1][2] == cid and abs(segs[-1][1] - a) < 1e-4: segs[-1] = (segs[-1][0], b, cid, segs[-1][3])
            else: segs.append((a, b, cid, top[-1]["track"]))
        return segs


_env = {}
def energy(P, S, fid):
    """Critic's own energy: 20 ms Hann window, 5 ms hop, 100-5000 Hz, dB. From RAW audio (16 kHz mono wav cached here)."""
    if fid in _env: return _env[fid]
    import soundfile as sf
    from scipy.signal import butter, sosfiltfilt
    p = cache(P, "wav", fid + ".wav")
    if not os.path.exists(p):
        src = P.path(S[fid]["path"])
        if not S[fid].get("audio"):   # e2e 2026-11-22: raw without audio (F83) -> silence of the clip length, not a crash
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-t", str(S[fid].get("dur") or 1), "-i",
                            "anullsrc=r=%d:cl=mono" % SR, p], check=True, stdin=subprocess.DEVNULL)
        else:
            subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-y", "-i", src, "-map", "0:a:0", "-ac", "1",
                            "-ar", str(SR), p], check=True, stdin=subprocess.DEVNULL)
    a, _ = sf.read(p, dtype="float32")
    a = sosfiltfilt(butter(4, [100, 5000], btype="band", fs=SR, output="sos"), a)
    win, hop = int(0.020 * SR), int(HOP * SR); n = max(1, (len(a) - win) // hop + 1)
    w = np.hanning(win).astype("float32")
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    e = 10 * np.log10(np.mean((a[idx] * w) ** 2, axis=1) + 1e-12); _env[fid] = e; return e


def levels(e, t, span=3.0):
    a, b = max(0, int((t - span) / HOP)), min(len(e), int((t + span) / HOP))
    seg = e[a:b]; return float(np.percentile(seg, 10)), float(np.percentile(seg, 97))


def seg_db(e, t0, t1):
    a, b = max(0, int(t0 / HOP)), max(int(t0 / HOP) + 1, int(t1 / HOP))
    return float(e[a:b].max()) if b <= len(e) and b > a else -120.0


def frame(P, S, fid, raw_t, punch=None):
    """BGR frame of the 1080p proxy at raw time, with the clip's punch crop applied (critic's own crop)."""
    import cv2
    f = S[fid]; px = P.path(f.get("proxy") or "50_build/cache/proxy/%s.mp4" % fid)
    cap = cv2.VideoCapture(px); cap.set(cv2.CAP_PROP_POS_MSEC, max(0, raw_t) * 1000); ok, img = cap.read(); cap.release()
    if not ok: return None
    if punch:
        H, Wd = img.shape[:2]; s = punch["scale"]; w, h = int(Wd / s), int(H / s)
        x = int(min(max(punch["cx"] * Wd - w / 2, 0), Wd - w)); y = int(min(max(punch["cy"] * H - h / 2, 0), H - h))
        img = cv2.resize(img[y:y + h, x:x + w], (Wd, H))
    return img


def faces(img):
    sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
    import ebvision as vision   # shared Apple Vision helper (CONTRACTS v2)
    return [f["b"] for f in vision.detect(img, ocr=False, faces=True, people=False, hands=False, salient=False).get("faces", []) if f["c"] > 0.5]


def hist_corr(a, b):
    import cv2
    ha = [cv2.calcHist([cv2.cvtColor(x, cv2.COLOR_BGR2HSV)], [0, 1], None, [30, 32], [0, 180, 0, 256]) for x in (a, b)]
    for h in ha: cv2.normalize(h, h)
    return float(cv2.compareHist(ha[0], ha[1], cv2.HISTCMP_CORREL))


def gfx_events(P, X):
    """Graphics on the timeline from 30_elements/gfx/G##/spec.json (read-only; maker eb-motion): [(tl_s, tl_e, id, full)].
    Position from the spec anchor (word -> ebio word_tl, clip -> clip start) + offset, dur from the spec. full = covers the
    A picture (layer full / fullscreen / pos.zone full - CONTRACTS gfx readers' rule)."""
    out, root = [], P.path("30_elements/gfx")
    if not os.path.isdir(root): return out
    for g in sorted(os.listdir(root)):
        sp = os.path.join(root, g, "spec.json")
        if not os.path.exists(sp): continue
        try: d = json.load(open(sp, encoding="utf-8"))
        except Exception: continue
        a = d.get("anchor") or {}; t = None
        if a.get("word"): t = P.word_tl(a["word"], tl=X.tl, W=X.W)
        elif a.get("clip") and a["clip"] in X.pos: t = X.pos[a["clip"]]["tl_s"]
        elif a.get("tl") is not None: t = float(a["tl"])
        if t is None: continue
        t += float(a.get("offset") or 0); dur = float(d.get("dur") or 0)
        full = d.get("layer") == "full" or bool(d.get("fullscreen")) or (d.get("pos") or {}).get("zone") == "full"
        out.append((round(t, 3), round(t + dur, 3), d.get("id") or g, full))
    return sorted(out)


def tc(t): return "%d:%05.2f" % (int(t // 60), t % 60)


def write(P, critic, checks):
    v = P.check(critic, "edl", checks)
    print("%s -> %s  %s" % (critic, ebio.check_rel(critic, "edl"), v))
    for k in checks:
        print("  %-12s %-4s %s" % (k["id"], k["result"], k["label"][:70]))
        for it in k.get("items", [])[:12]: print("      %s @%s %s" % (it.get("atom"), tc(it["tl"]) if it.get("tl") is not None else "-", it["problem"][:150]))
    return v
