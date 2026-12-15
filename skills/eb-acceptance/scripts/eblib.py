"""Shared helpers for eb-acceptance: brain graph lookups, defect classifier, timecodes, frames.
Brain = ~/Editor/brain.json (read-only here). Project files go through ~/Editor/tools/ebio.py."""
import datetime, glob, hashlib, json, os, re, subprocess, sys

HOME = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(HOME, "tools"))
import ebio  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = os.path.expanduser("~/.claude/skills")
HARD_STOPS = ["c_child", "c_sync", "c_oftv"]


# ---------------------------------------------------------------- brain
class Brain:
    def __init__(self, path=None):
        # EB_BRAIN lets eb-librarian point at the brain it just changed (e.g. a test copy)
        D = json.load(open(path or os.environ.get("EB_BRAIN") or os.path.join(HOME, "brain.json"), encoding="utf-8"))
        self.version = D["version"]
        self.N = {n["id"]: n for n in D["nodes"]}
        self.L = D["links"]

    def out(self, i, t): return [l["target"] for l in self.L if l["source"] == i and l["t"] == t]
    def inn(self, i, t): return [l["source"] for l in self.L if l["target"] == i and l["t"] == t]

    def critics(self):
        """All critics + hard stops, hard stops first (c_accept excluded: that is us)."""
        ids = [i for i, n in self.N.items() if n["g"] in ("crit", "stop") and i != "c_accept"]
        return sorted(ids, key=lambda i: (0 if i in HARD_STOPS else 1, HARD_STOPS.index(i) if i in HARD_STOPS else 0))

    def checks_of(self, critic):
        return [(k, self.N[k]["label"]) for k in self.out(critic, "has") if self.N.get(k, {}).get("g") == "check"]

    def critic_of_check(self, k):
        c = [x for x in self.inn(k, "has") if self.N[x]["g"] in ("crit", "stop")]
        return c[0] if c else None

    def pieces_of(self, critic):
        """Pieces a critic checks (links go both directions in build_brain.py)."""
        a = [x for x in self.out(critic, "check") if self.N[x]["g"] == "piece"]
        b = [x for x in self.inn(critic, "check") if self.N[x]["g"] == "piece"]
        return list(dict.fromkeys(a + b))

    def maker(self, piece):
        m = self.inn(piece, "make")
        return m[0] if m else None

    def owner_of_check(self, k):
        """Role that must fix a defect caught by check k. Catalog pieces (shots/words) are fixed in the EDL -> cutter."""
        c = self.critic_of_check(k)
        if not c: return None
        pieces = self.pieces_of(c)
        order = [p for p in pieces if p != "final"] or pieces
        p = order[0] if order else "final"
        if p in ("shots", "words", "raw"): return "cutter"
        return self.maker(p) or "assembler"

    def notes_caught_by(self, k):
        return [self.N[n]["label"] for n in self.inn(k, "caught")]


# ---------------------------------------------------------------- classifier
def load_keywords(full=False):
    d = json.load(open(os.path.join(HERE, "defect_keywords.json"), encoding="utf-8"))
    return d if full else d["checks"]


def classify(text, brain, kw=None, clarification=""):
    """Score each check by keyword hits (longer keyword = more specific). DUCK's clarification weighs x3 (it overrides the first wording).
    Returns ranked [(check_id, score, hits)]."""
    kw = kw or load_keywords()
    t = " " + text.lower().replace("’", "'") + " "
    cl = " " + clarification.lower().replace("’", "'") + " " if clarification else ""
    scores = []
    for k, words in kw.items():
        if k not in brain.N: continue
        hits = [w for w in words if w.lower() in t]
        chits = [w for w in words if cl and w.lower() in cl]
        if hits or chits: scores.append((k, sum(len(w) for w in hits) + 3 * sum(len(w) for w in chits), hits + ["(уточн.) " + w for w in chits]))
    # fallback: overlap with check labels and with DUCK notes already caught by a check (Ukrainian notes)
    if not scores:
        toks = set(re.findall(r"[\w']{4,}", t))
        for k, n in brain.N.items():
            if n["g"] != "check": continue
            lab = " ".join([n["label"]] + brain.notes_caught_by(k)).lower()
            ov = [w for w in toks if w[:5] in lab]
            if ov: scores.append((k, 2 * len(ov), ["~" + w for w in ov]))
    return sorted(scores, key=lambda x: -x[1])


# ---------------------------------------------------------------- time
TC = re.compile(r"(~)?\b(\d{1,2}):(\d{2})(?:\.(\d))?(?:\s*(?:-|->|–)\s*(\d{1,2}):(\d{2}))?")


def parse_tc(text):
    """First timecode in text -> (start_s, end_s or None, approx). None if no timecode."""
    m = TC.search(text)
    if not m: return None
    s = int(m.group(2)) * 60 + int(m.group(3)) + (int(m.group(4)) / 10 if m.group(4) else 0)
    e = int(m.group(5)) * 60 + int(m.group(6)) if m.group(5) else None
    return float(s), (float(e) if e is not None else None), bool(m.group(1))


def fmt_tc(s):
    if s is None: return "--:--"
    s = round(float(s), 1)   # round first: 59.95 printed as 0:60.0 before
    return "%d:%04.1f" % (int(s // 60), s % 60) if s % 1 else "%d:%02d" % (int(s // 60), int(s % 60))


def now(): return datetime.datetime.now().isoformat(timespec="seconds")


def iso_to_ts(s):
    try: return datetime.datetime.fromisoformat(s).timestamp()
    except Exception: return None


# ---------------------------------------------------------------- files
def sha1_16(path, limit=None):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 22)
            if not b: break
            h.update(b)
    return h.hexdigest()[:16]


def newest_mtime(path):
    """mtime of a file, or the newest file inside a folder (ignores .tmp and dot files). None if nothing there."""
    if os.path.isfile(path): return os.path.getmtime(path)
    if os.path.isdir(path):
        ts = [os.path.getmtime(p) for p in glob.glob(os.path.join(path, "**", "*"), recursive=True)
              if os.path.isfile(p) and not os.path.basename(p).startswith(".") and not p.endswith(".tmp")]
        return max(ts) if ts else None
    return None


# what file/folder a critic's "checked" value points at
CHECKED_TARGET = {
    "final": "50_build/FINAL.mp4", "edl": "20_plan/edl.json", "story": "20_plan/story.json",
    "words": "10_analysis/words.json", "shots": "10_analysis/shots.json", "profile": "10_analysis/profile.json",
    "style": "10_analysis/style_pack.json", "voice": "30_elements/voice", "music": "30_elements/music/music.json",
    "sfx": "30_elements/sfx/sfx.json", "subs": "30_elements/subs", "gfx": "30_elements/gfx", "vfx": "30_elements/vfx",
    "inserts": "30_elements/inserts", "color": "30_elements/color", "stab": "30_elements/stab", "look": "30_elements/look",
    "blur": "30_elements/blur", "cover": "30_elements/cover",
}


def frame(video, t, out, width=960):
    """Extract one frame at t seconds (accurate seek) -> jpg. Returns path or None."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "4", "-ss", "%.3f" % max(0, t), "-i", video,
                        "-frames:v", "1", "-vf", "scale=%d:-2" % width, "-q:v", "3", out], capture_output=True, text=True)
    return out if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0 else None


def side_by_side(a, b, out, label_a="BEFORE", label_b="AFTER"):
    font = "/System/Library/Fonts/Supplemental/Arial.ttf"
    dt = lambda l: "drawtext=fontfile=%s:text='%s':x=20:y=20:fontsize=36:fontcolor=white:borderw=3" % (font, l)
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", a, "-i", b, "-filter_complex",
                        "[0:v]%s[a];[1:v]%s[b];[a][b]scale2ref=iw:ih[a2][b2];[a2][b2]hstack" % (dt(label_a), dt(label_b)), "-frames:v", "1", "-q:v", "3", out],
                       capture_output=True, text=True)
    if r.returncode != 0:  # sizes differ -> scale both to 960 wide
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", a, "-i", b, "-filter_complex",
                            "[0:v]scale=960:540,%s[a];[1:v]scale=960:540,%s[b];[a][b]hstack" % (dt(label_a), dt(label_b)), "-frames:v", "1", "-q:v", "3", out],
                           capture_output=True, text=True)
    return out if r.returncode == 0 else None


def critic_skill_hint(critic):
    """Skill that must emit a critic's checks (eb-conductor plan.py CRITIC_SKILL is the one map) - for precise messages."""
    try:
        sys.path.insert(0, os.path.join(SKILLS, "eb-conductor", "scripts"))
        import plan  # noqa: E402
        return "/".join(plan.CRITIC_SKILL.get(critic, ["?"]))
    except Exception:
        return "?"
