#!/usr/bin/env python3
"""plan.py - the conductor's map of one editor-brain project.

    plan.py <project>                              what is done / ready NOW (parallel agents) / critics due / blocked
    plan.py <project> --changed <piece> [--atom C014]   minimal set to redo and re-check after one change
    plan.py <project> --brief <piece>              ready-to-paste maker brief for the piece's role (filled)
    plan.py <project> --brief-critic <critic> --for <piece>   ready-to-paste critic brief (filled)
    plan.py --skills                               which eb-* skills exist / are missing in ~/.claude/skills/

Reads only: brain.json (dep / make / check links), the project folder (ebio.Project), 40_checks/*.json.
Writes only: /Volumes/CLAUDE/3_Work/scratch/eb-conductor/<project-name>/edl_<sha8>.json (EDL snapshots for --changed edl diff).
Run with ~/Apps/_venvs/engine/bin/python (plain python3 also works - stdlib only).
"""
import glob, hashlib, json, os, subprocess, sys

HOME = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(HOME, "tools"))
import ebio  # noqa: E402

SKILLS_DIR = os.path.expanduser("~/.claude/skills")
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-conductor"
BRIEFS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "briefs")

# ---------- who makes what (role id from brain.json -> skill)
ROLE_SKILL = {"analyst": "eb-analyst", "storyed": "eb-story", "cutter": "eb-cutter", "sound": "eb-sound",
              "colorist": "eb-colorist", "privacy": "eb-privacy", "subber": "eb-subber", "motion": "eb-motion",
              "assembler": "eb-assembler", "coverart": "oftv-cover", "librarian": "eb-librarian"}
# CONTRACTS v2 + brain 0.30: style_pack.json is made by motion (graph fixed). Override kept as a guard for older brain.json.
MAKER_OVERRIDE = {"style": "motion"}

# ---------- which skill runs which critic (first installed wins; later entries = fallback existing skills). CONTRACTS v2, 2026-11-22:
# each critic skill writes 40_checks/<critic>__<piece>.json. Maker != critic: the critic skill is run by a DIFFERENT agent.
CRITIC_SKILL = {
    "c_child": ["eb-child-guard"], "c_sync": ["eb-sync"], "c_oftv": ["eb-acceptance", "oftv-check"],   # B32: eb-acceptance scripts/c_oftv.py wraps oftv-check + looking agent,
    "c_seam": ["eb-cut-critics"], "c_dup": ["eb-cut-critics"], "c_picword": ["eb-cut-critics"], "c_contin": ["eb-cut-critics"],
    "c_story": ["eb-story"],                                   # c_story.py, separate agent
    "c_text": ["eb-sub-critics"], "c_split": ["eb-sub-critics"], "c_hl": ["eb-sub-critics"],
    "c_onetext": ["eb-screen-critics"], "c_spatial": ["eb-screen-critics"],
    "c_stylec": ["eb-gfx-critics", "c_basic"], "c_motion": ["eb-gfx-critics"], "c_accent": ["eb-gfx-critics"],
    "c_fresh": ["eb-gfx-critics", "video-critic"], "c_cover": ["eb-gfx-critics", "oftv-cover"],
    "c_vfx": ["eb-vfx"],                                       # c_vfx.py + a looking agent's c_vfx_look.json
    "c_brand": ["eb-privacy"], "c_face": ["eb-privacy"], "c_private": ["eb-privacy"],
    "c_quality": ["eb-colorist"], "c_flicker": ["eb-colorist"], "c_skin": ["eb-colorist", "oftv-color"],
    "c_even": ["eb-colorist", "oftv-color"], "c_look": ["eb-colorist"],
    "c_purity": ["eb-sound", "video-listen"], "c_balance": ["eb-sound", "oftv-sound"], "c_sfx": ["eb-sound", "video-listen"],
    "c_accept": ["eb-acceptance"],
    "c_words": ["c_basic"], "c_profile": ["c_basic"],          # ~/Editor/tools/c_basic.py (shared tool, not a skill folder)
}
PIECE_SKILL = {"vfx": "eb-vfx"}   # role motion owns vfx in the graph, but the in-frame VFX maker is its own skill
TOOL_CRITICS = {"c_basic": "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools/c_basic.py"}
ALL_EB = sorted(set(ROLE_SKILL.values()) | set(PIECE_SKILL.values()) | {"eb-sync", "eb-child-guard", "eb-screen-critics", "eb-cut-critics",
                                            "eb-sub-critics", "eb-gfx-critics", "eb-acceptance", "eb-conductor", "eb-references"})

# ---------- contract files per piece (CONTRACTS.md). "_none.json" in an element folder = "checked, nothing needed".
FILES = {
    "raw": ["10_analysis/sources.json"], "words": ["10_analysis/words.json"], "shots": ["10_analysis/shots.json"],
    "profile": ["10_analysis/profile.json"], "style": ["10_analysis/style_pack.json"], "story": ["20_plan/story.json"],
    "edl": ["20_plan/edl.json"], "voice": ["30_elements/voice/voice.json"],
    "color": ["30_elements/color/K*.json"], "stab": ["30_elements/stab/T*.json"], "look": ["30_elements/look/L*.json"],
    "blur": ["30_elements/blur/B*.json"], "subs": ["30_elements/subs/subs.json", "30_elements/subs/style.json"],
    "gfx": ["30_elements/gfx/G*/spec.json"], "vfx": ["30_elements/vfx/V*/spec.json"],
    "inserts": ["30_elements/inserts/I*.json"], "music": ["30_elements/music/music.json"],
    "sfx": ["30_elements/sfx/sfx.json"], "final": ["50_build/FINAL.mp4"],
    "cover": ["30_elements/cover/cover.json", "30_elements/cover/meta.json"],
}
OPTIONAL_DIR = {"color": "color", "stab": "stab", "look": "look", "blur": "blur", "gfx": "gfx", "vfx": "vfx", "inserts": "inserts"}
PER_CLIP = {"voice", "color", "stab", "look", "blur"}
# e2e 2026-11-22: brain graph links c_accent->story and c_quality->shots, but eb-gfx-critics writes c_accent__gfx (it needs the
# graphics) and eb-colorist writes c_quality__stab (it needs stab files) -> plan.py listed both as "due" forever.
CRITIC_PIECE_ALIAS = {("c_accent", "story"): "gfx", ("c_quality", "shots"): "stab"}           # one file / row per EDL clip
HEAVY = {"words", "shots", "voice", "stab", "look", "blur", "vfx", "final"}   # long CPU/GPU jobs: game guard + urgency
ORDER = ["raw", "words", "shots", "profile", "style", "story", "edl", "voice", "color", "stab", "look", "blur", "subs",
         "gfx", "vfx", "inserts", "music", "sfx", "cover", "final"]

# Edge kinds for invalidation. "remake": the downstream content is derived from the upstream content.
# Everything else is "follow": anchored by id, moves by itself; only its critics re-run (remake an item only if they FAIL).
REMAKE = {("raw", "words"), ("raw", "shots"), ("words", "profile"), ("shots", "profile"), ("shots", "style"),
          ("profile", "style"), ("profile", "story"), ("words", "story"), ("shots", "story"), ("style", "story"),
          ("story", "edl"), ("edl", "voice"), ("edl", "color"), ("edl", "stab"), ("edl", "blur"), ("edl", "look"),
          ("shots", "blur"), ("color", "look"), ("profile", "look"), ("profile", "vfx"), ("style", "gfx"),
          ("style", "vfx"), ("style", "inserts"), ("style", "music"), ("style", "sfx"), ("style", "cover")}
ATOM_PIECE = {"C": "edl", "Q": "subs", "G": "gfx", "V": "vfx", "I": "inserts", "X": "sfx", "M": "music", "B": "blur",
              "K": "color", "T": "stab", "L": "look", "W": "words", "P": "words", "R": "shots", "S": "story", "F": "raw"}


# ================================================================ graph
class Brain:
    def __init__(self):
        b = json.load(open(os.path.join(HOME, "brain.json"), encoding="utf-8"))
        self.version = b.get("version", "?")
        self.N = {n["id"]: n for n in b["nodes"]}
        self.pieces = [n["id"] for n in b["nodes"] if n["g"] == "piece"]
        self.deps = {p: set() for p in self.pieces}
        self.down = {p: set() for p in self.pieces}
        self.maker, self.critics, self.trig = {}, {p: [] for p in self.pieces}, {p: [] for p in self.pieces}
        self.stops = [n["id"] for n in b["nodes"] if n["g"] == "stop"]
        for l in b["links"]:
            s, t, k = l["source"], l["target"], l["t"]
            gs, gt = self.N.get(s, {}).get("g"), self.N.get(t, {}).get("g")
            if k == "dep" and gs == "piece" and gt == "piece":
                self.deps[t].add(s); self.down[s].add(t)
            elif k == "make" and gt == "piece":
                self.maker[t] = s
            elif k == "check":
                if gs in ("crit", "stop") and gt == "piece" and s not in self.critics[t]: self.critics[t].append(s)
                if gs == "piece" and gt in ("crit", "stop") and t not in self.critics[s]: self.critics[s].append(t)
            elif k == "trig" and gs == "piece" and gt == "rule":
                self.trig[s].append(t)
        for p in self.critics:  # hard stops first
            self.critics[p].sort(key=lambda c: (c not in self.stops, c))
        self.maker_graph = dict(self.maker)
        self.maker.update(MAKER_OVERRIDE)

    def label(self, i): return self.N.get(i, {}).get("label", i)

    def closure_down(self, p):
        seen, todo = set(), [p]
        while todo:
            for q in self.down[todo.pop()]:
                if q not in seen: seen.add(q); todo.append(q)
        return seen


def coverage_problem(P, d, piece, hard_stop):
    """B35 - same judgement as eb-acceptance accept.py (one implementation): report 'coverage' smaller than the project's atoms."""
    try:
        sys.path.insert(0, os.path.join(SKILLS_DIR, "eb-acceptance", "scripts"))
        import accept  # noqa: E402
        return accept.coverage_problem(P, d, piece, hard_stop)
    except Exception:
        return None


def skill_state(name):
    if name in TOOL_CRITICS: return "ok" if os.path.exists(TOOL_CRITICS[name]) else "missing"
    d = os.path.join(SKILLS_DIR, name)
    if os.path.exists(os.path.join(d, "SKILL.md")): return "ok"
    return "in-progress" if os.path.isdir(d) else "missing"


CRITIC_PIECE_SKILL = {("c_stylec", "style"): ["c_basic"]}   # style-pack half of c_stylec = tools/c_basic.py; gfx half = eb-gfx-critics


def critic_skill(c, piece=None):
    cands = CRITIC_PIECE_SKILL.get((c, piece)) or CRITIC_SKILL.get(c, ["?"])
    for s in cands:
        if skill_state(s) == "ok": return s, cands
    return cands[0], cands


# ================================================================ project state
class State:
    def __init__(self, root, brain):
        self.P, self.B = ebio.Project(root), brain
        self.root = self.P.root

    def files(self, piece):
        out = []
        for pat in FILES[piece]:
            out += [f for f in glob.glob(os.path.join(self.root, pat)) if not f.endswith(".tmp")]
        return out

    def none_marker(self, piece):
        d = OPTIONAL_DIR.get(piece)
        return d and os.path.exists(os.path.join(self.root, "30_elements", d, "_none.json"))

    def made(self, piece):
        if piece == "subs":
            return self.P.exists("30_elements/subs/subs.json")
        if piece == "cover":
            return self.P.exists("30_elements/cover/cover.json")
        return bool(self.files(piece)) or bool(self.none_marker(piece))

    def mtime(self, piece):
        fs = self.files(piece)
        if self.none_marker(piece): fs.append(os.path.join(self.root, "30_elements", OPTIONAL_DIR[piece], "_none.json"))
        return max([os.path.getmtime(f) for f in fs] or [0])

    def check_file(self, critic, piece):
        """CONTRACTS v2: 40_checks/<critic>__<piece>.json (v1 <critic>.json whose 'checked' names the piece still read) via ebio.
        Verdict PENDING (looking agent has not answered) is not PASS."""
        try: d = self.P.load_check(critic, piece)
        except SystemExit: d = None
        if not d and (critic, piece) in CRITIC_PIECE_ALIAS:   # e2e: the critic skill reports this check on another piece name
            try: d = self.P.load_check(critic, CRITIC_PIECE_ALIAS[(critic, piece)])
            except SystemExit: d = None
        if not d: return {"state": "NONE", "file": None, "fails": []}
        rel = d["_file"]; p = self.P.path(rel)
        st = d.get("verdict", "?")
        if os.path.getmtime(p) < self.check_after(piece): st = "STALE(" + st + ")"
        cp = coverage_problem(self.P, d, piece, critic in self.B.stops)   # B35: scoped re-run that replaced the full report
        if cp and not st.startswith("STALE"): st = "STALE(partial)"
        items = [i for k in d.get("checks", []) if k.get("result") == "FAIL" for i in (k.get("items") or [{"problem": k.get("label")}])]
        if critic == "c_child" and piece == "shots" and d.get("verdict") == "FAIL" and d.get("flagged_files") is not None:
            left = self.child_spans_unhandled(d)
            if not left and st == "FAIL":   # children found AND every flagged span is a dropped child shot in shots.json (r1)
                return {"state": "PASS", "file": rel, "fails": [], "note": "children found, all flagged spans dropped in shots.json"}
            items = left or items
        out = {"state": st, "file": rel, "fails": items}
        if cp: out["fails"] = [{"atom": "?", "problem": cp, "rule": "B35"}] + items
        return out

    def child_spans_unhandled(self, d):
        """c_child RAW report FAIL means 'children are in the raw'. The catalogue is clean when every flagged span overlaps a
        shot with child/child_like true and usable false (eb-analyst shots_build merges them per span). Returns what is left."""
        try: shots = self.P.load("10_analysis/shots.json")["shots"]
        except SystemExit: return [{"atom": x.get("f"), "problem": "shots.json missing"} for x in d.get("flagged_files", [])]
        left = []
        for x in d.get("flagged_files", []):
            for sp in (x.get("spans") or [[0, 1e9]]):
                a, b = (sp[0], sp[1]) if isinstance(sp, (list, tuple)) else (sp.get("s", sp.get("t0", 0)), sp.get("e", sp.get("t1", 1e9)))
                ok = any(s_["f"] == x.get("f") and s_["s"] <= b + 1 and s_["e"] >= a - 1 and not s_.get("usable", True)
                         and (s_.get("people", {}).get("child") or s_.get("people", {}).get("child_like")) for s_ in shots)
                if not ok: left.append({"atom": x.get("f"), "tl": None, "problem": "flagged child span %s-%s not dropped in shots.json" % (a, b), "rule": "r1/r133"})
        return left

    def piece_status(self, piece):
        if not self.made(piece): return "missing"
        if self.none_marker(piece) and not self.files(piece): return "passed"   # "_none.json": nothing needed, critics NA
        crit = self.B.critics[piece]
        res = [self.check_file(c, piece)["state"] for c in crit]
        if any(r == "FAIL" for r in res): return "failed"
        if piece == "edl" and self.P.exists("20_plan/edl.lock") and not self.P.edl_locked_ok(): return "lock-broken"
        if all(r == "PASS" for r in res):
            if piece == "edl" and not self.P.edl_locked_ok(): return "passed-unlocked"
            return "passed"
        return "unchecked"

    def stale_from(self, piece):
        """upstream pieces (remake edges) whose files are newer than this piece: it was made from an old version -> redo."""
        if not self.made(piece): return []   # e2e 2026-11-22: a missing piece is "missing", never "stale"
        m = self.mtime(piece)
        return [d for d in self.B.deps[piece] if (d, piece) in REMAKE and self.made(d) and self.mtime(d) > m + 1]

    def check_after(self, piece):
        """a critic file must be newer than the piece AND than follow-edge upstreams (anchors moved -> re-check)."""
        ups = [self.mtime(d) for d in self.B.deps[piece] if (d, piece) not in REMAKE and self.made(d)]
        return max([self.mtime(piece)] + ups)

    def dep_ok(self, d):
        if self.stale_from(d): return False
        st = self.piece_status(d)
        return st == "passed" or (st in ("unchecked",) and not self.B.critics[d])

    # ---- atoms
    def edl(self): return self.P.load("20_plan/edl.json", default={"clips": []})

    def clip_ids(self, track=None):
        return [c["id"] for c in self.edl().get("clips", []) if track is None or c.get("track", "A") == track]

    def words_of_clip(self, cid):
        try: W = self.P.words()
        except SystemExit: return set()
        c = next((c for c in self.edl().get("clips", []) if c["id"] == cid), None)
        if not c: return set()
        if c.get("w_in") and c.get("w_out"):
            return {w for w in W if W[w]["f"] == c["f"] and c["w_in"] <= w <= c["w_out"]}
        return {w for w in W if W[w]["f"] == c["f"] and c.get("s", 0) <= W[w]["s"] and W[w]["e"] <= c.get("e", 0)}

    def json_items(self, pattern):
        out = []
        for f in sorted(glob.glob(os.path.join(self.root, pattern))):
            try: out.append((os.path.relpath(f, self.root), json.load(open(f, encoding="utf-8"))))
            except Exception: pass
        return out


# ================================================================ helpers
def game_running():
    r = subprocess.run(["pgrep", "-ifl", "worldoftanks|world of tanks|wotlauncher|wgc|lesta|wargaming|tanki"],
                       capture_output=True, text=True)
    return [l for l in r.stdout.splitlines() if l.strip()]


def urgency(S):
    try: return S.P.load("project.json").get("urgency") or "ASK DUCK (urgent / overnight)"
    except SystemExit: return "ASK DUCK"


def fmt_piece(B, p): return "%s [%s]" % (B.label(p), p)


def snapshot_edl(S):
    if not S.P.exists("20_plan/edl.json") or not S.P.edl_locked_ok(): return
    raw = open(S.P.path("20_plan/edl.json"), "rb").read()
    d = os.path.join(SCRATCH, "_snapshots", os.path.basename(S.root)); os.makedirs(d, exist_ok=True)
    f = os.path.join(d, "edl_%s.json" % hashlib.sha1(raw).hexdigest()[:8])
    if not os.path.exists(f): open(f, "wb").write(raw)


def edl_diff(S):
    """clip ids that differ between the current edl.json and the newest snapshot with another sha."""
    d = os.path.join(SCRATCH, "_snapshots", os.path.basename(S.root))
    cur = hashlib.sha1(open(S.P.path("20_plan/edl.json"), "rb").read()).hexdigest()[:8]
    snaps = sorted([f for f in glob.glob(os.path.join(d, "edl_*.json")) if cur not in f], key=os.path.getmtime)
    if not snaps: return None
    old = {c["id"]: c for c in json.load(open(snaps[-1]))["clips"]}
    new = {c["id"]: c for c in S.edl()["clips"]}
    strip = lambda c: {k: v for k, v in c.items() if k != "note"}
    return sorted([i for i in set(old) | set(new) if strip(old.get(i, {})) != strip(new.get(i, {}))])


# ================================================================ report: plan
def plan(S):
    B = S.B
    snapshot_edl(S)
    print("# PLAN  %s   (brain v%s)" % (S.root, B.version))
    g = game_running()
    print("game guard: %s   |   urgency: %s" % (("WORLD OF TANKS RUNNING -> no heavy jobs: " + "; ".join(g)) if g else "no game running", urgency(S)))
    rows, _ = S.P.status()
    print("ebio status: " + "  ".join(("[x] " if m == "x" else "[ ] ") + r.split("/")[-1] for m, r in rows))
    st = {p: S.piece_status(p) for p in ORDER}

    print("\n## DONE")
    for p in ORDER:
        if S.none_marker(p) and not S.files(p): print("- %s  (_none.json: nothing needed)" % fmt_piece(B, p)); continue
        if st[p] in ("passed", "passed-unlocked") or (st[p] == "unchecked" and not B.critics[p]):
            extra = "  (no critic in graph)" if not B.critics[p] else ""
            if st[p] == "passed-unlocked": extra = "  -> critics PASS, cutter must LOCK (proxy review + edl.lock)"
            stale = S.stale_from(p)
            if stale: extra += "  !! STALE: %s changed after it -> run: plan.py <project> --changed %s  (clip-level redo list)" % (",".join(stale), stale[0])
            print("- %s%s" % (fmt_piece(B, p), extra))

    print("\n## CRITICS DUE NOW  (each = separate agent, never the maker)")
    any_c = False
    for p in ORDER:
        if st[p] in ("unchecked", "failed", "lock-broken") and B.critics[p]:
            for c in B.critics[p]:
                cf = S.check_file(c, p)
                if cf["state"] != "PASS":
                    sk, cands = critic_skill(c, p)
                    print("- %-10s on %-8s state=%-12s skill=%s%s%s" % (c, p, cf["state"], sk,
                          "" if skill_state(sk) == "ok" else " (%s)" % skill_state(sk),
                          "  STOP" if c in B.stops else ""))
                    for it in cf.get("fails", [])[:8]:
                        at = it.get("atom") or "?"
                        # e2e 2026-11-22: a clip atom (C###) found by a critic of a PER-CLIP piece (voice/color/stab/look/blur) belongs to
                        # THAT piece's maker (sound/colorist/...), not to the cutter - c_purity FAILs were routed to eb-cutter
                        ap = p if (p in PER_CLIP and at[:1] == "C") else ATOM_PIECE.get(at[:1], p)
                        owner = B.maker.get(ap) or B.maker.get(p, "?")   # raw-file atoms (F##) -> maker of the checked piece
                        print("      FAIL %s tl=%s %s [%s] -> owner %s (%s) fixes ONLY this atom; same critic re-runs; "
                              "2nd fail -> other method, 3rd -> remove + report (r125)" % (at, it.get("tl", "?"), it.get("problem", ""),
                              it.get("rule", ""), owner, PIECE_SKILL.get(ap) or ROLE_SKILL.get(owner, "?")))
                    any_c = True
    if not any_c: print("- none")

    ready, blocked = [], []
    for p in ORDER:
        if st[p] != "missing": continue
        unmet = [d for d in sorted(B.deps[p]) if not S.dep_ok(d)]
        if p in B.closure_down("edl") and not S.P.edl_locked_ok() and "edl" not in unmet: unmet.append("edl(lock)")
        (blocked if unmet else ready).append((p, unmet))

    print("\n## READY TO START NOW  -> launch in parallel, one subagent each (they write disjoint folders)")
    if not ready: print("- nothing (see BLOCKED / CRITICS DUE)")
    for p, _ in ready:
        role = B.maker.get(p, "?"); sk = PIECE_SKILL.get(p) or ROLE_SKILL.get(role, "?")
        heavy = "  HEAVY" + (" -> WAIT (game)" if game_running() else "") if p in HEAVY else ""
        print("- %-28s maker=%-9s skill=%s (%s)%s" % (fmt_piece(B, p), role, sk, skill_state(sk), heavy))
        print("      then critics: %s" % (", ".join("%s(%s)" % (c, critic_skill(c, p)[0]) for c in B.critics[p]) or "none in graph"))
    if len(ready) > 1:
        roles = {}
        for p, _ in ready: roles.setdefault(B.maker.get(p), []).append(p)
        print("  parallel groups: " + " | ".join("%s: %s" % (r, "+".join(ps)) for r, ps in roles.items()))
        print("  heavy at once: max 2 (conductor rule); light ones (json/plans) unlimited")

    print("\n## BLOCKED")
    if not blocked: print("- nothing")
    for p, unmet in blocked:
        print("- %-28s waits for: %s" % (fmt_piece(B, p), ", ".join("%s=%s" % (d, "stale" if d in st and S.stale_from(d) else st.get(d.split("(")[0], "?")) for d in unmet)))

    print("\n## SKILLS")
    miss = [s for s in ALL_EB if skill_state(s) != "ok"]
    print("missing/in-progress in ~/.claude/skills: " + (", ".join("%s(%s)" % (s, skill_state(s)) for s in miss) or "none"))
    if B.maker_graph.get("style") != "motion":
        print("note: graph says style is made by '%s', CONTRACTS.md says motion -> conductor uses motion" % B.maker_graph.get("style"))


# ================================================================ report: --changed
def changed(S, piece, atom=None):
    B = S.B
    if piece not in B.pieces: raise SystemExit("unknown piece %s; pieces: %s" % (piece, " ".join(ORDER)))
    if atom and ATOM_PIECE.get(atom[0]) != piece:
        print("warning: atom %s belongs to piece %s, not %s" % (atom, ATOM_PIECE.get(atom[0]), piece))
    print("# CHANGED %s%s   (brain v%s)   law: one fix = one element" % (piece, " atom " + atom if atom else "", B.version))
    # walk the graph: remake propagates, follow stops
    remake, follow, todo = {piece: "the change itself"}, {}, [piece]
    while todo:
        u = todo.pop(0)
        for v in sorted(B.down[u]):
            if v == "final": continue
            if (u, v) in REMAKE:
                if v not in remake: remake[v] = "derived from %s" % u; follow.pop(v, None); todo.append(v)
            elif v not in remake and v not in follow:
                follow[v] = "anchored to / placed against %s" % u
    clips = None
    if piece == "edl":
        clips = [atom] if atom else edl_diff(S)
        if clips is None: clips = ["ALL (no EDL snapshot to diff; pass --atom C###)"]
    elif atom and atom[0] == "C": clips = [atom]

    scoped = bool(clips or atom)
    print("\n## REDO (makers)")
    for p in [x for x in ORDER if x in remake]:
        role = B.maker.get(p, "?")
        scope = ""
        if p == piece and atom: scope = "only %s" % atom
        elif p in PER_CLIP and clips: scope = "only clip(s) " + ",".join(clips)
        items, _ = atom_items(S, p, clips, atom) if scoped else ([], True)
        print("- %-28s %-9s %s %s" % (fmt_piece(B, p), role, PIECE_SKILL.get(p) or ROLE_SKILL.get(role, "?"), scope))
        for it in items: print("      %s" % it)
        if p == "edl": print("      cutter re-runs edl critics on the changed seams, low-res proxy of that beat, then re-LOCK")
    if piece == "edl" and scoped:
        print("  note: per-clip remakes only if the clip's shot / raw range / speed changed; a pure reorder re-makes nothing (ARCHITECTURE s.4)")
    print("- %-28s %-9s %s  one assembly pass from cache (unchanged clips are not re-rendered)" % (fmt_piece(B, "final"), "assembler", "eb-assembler"))

    print("\n## FOLLOW (no remake; anchors move by themselves; re-check, remake an item only if its critic FAILs)")
    skipped = []
    for p in [x for x in ORDER if x in follow]:
        items, hit = atom_items(S, p, clips, atom, follow=True) if scoped else ([], True)
        if not hit: skipped.append(p); continue
        print("- %-28s %s" % (fmt_piece(B, p), follow[p]))
        for it in items: print("      %s" % it)
    if not [p for p in follow if p not in skipped]: print("- none")
    if skipped: print("  (downstream in graph but nothing anchored to the changed atom: %s -> no re-check)" % ", ".join(skipped))

    print("\n## RE-CHECK (critics, separate agents; hard stops first)")
    crit = []
    for p in [x for x in ORDER if (x in remake or x in follow) and x not in skipped]:
        for c in B.critics[p]:
            crit.append((c, p))
    for c, p in sorted(crit, key=lambda x: (x[0] not in B.stops, ORDER.index(x[1]))):
        sc = ""
        if scoped and c not in B.stops and p != "final":
            ids = " ".join(x for x in (clips or []) if x.startswith("C")) or (("C" + atom[1:]) if atom and atom[:1] in "KTL" else (atom or ""))
            sc = "  SCOPED -> run with --clips %s --merge: keep every other clip's rows from the current report, write coverage{atoms: ALL clips, scope: full}" % ids
        elif scoped and (c in B.stops or p == "final"):
            sc = "  FULL run (hard stop / final: never scoped)"
        print("- %-10s on %-8s skill=%s%s%s" % (c, p, critic_skill(c, p)[0], "  STOP" if c in B.stops else "", sc))
    if scoped:
        print("  B35 rule: a scoped re-check MERGES into the existing report (never replaces it). A report whose coverage is smaller than"
              " the project's clips is STALE for plan.py and acceptance -> re-run that critic on all clips.")
    print("- FINAL GATE (eb gate), hard stops first: %s, then: %s" % (
        ", ".join(c for c in B.critics["final"] if c in B.stops),
        ", ".join(c for c in B.critics["final"] if c not in B.stops)))
    if B.trig.get(piece):
        rs = B.trig[piece]
        print("\n## RULES this change triggers (%d; full text: eb piece %s)" % (len(rs), piece))
        for r in rs[:6]: print("- %s: %s" % (r, B.label(r)[:90]))
        if len(rs) > 6: print("- ... %d more: %s" % (len(rs) - 6, " ".join(rs[6:])))
    untouched = [p for p in ORDER if (p not in remake and p not in follow and p != "final") or p in skipped]
    print("\n## UNTOUCHED: " + ", ".join(untouched))


def atom_items(S, p, clips, atom, follow=False):
    """concrete files / ids inside piece p that are affected by the changed clips / atom."""
    found = []
    out, cl = [], set(c for c in (clips or []) if c.startswith("C") and c[1:].isdigit())
    words = set()
    for c in cl: words |= S.words_of_clip(c)
    if atom and atom[0] == "Q" and S.P.exists("30_elements/subs/subs.json"):
        q = next((q for q in S.P.load("30_elements/subs/subs.json")["cues"] if q["id"] == atom), None)
        if q: words |= set(q["w"]); cl |= {c for c in S.clip_ids() if set(q["w"]) & S.words_of_clip(c)}
    if p == "voice":
        out += ["30_elements/voice/%s.wav + voice.json row %s" % (c, c) for c in sorted(cl)]
    elif p in ("color", "stab", "look", "blur"):
        pat = {"color": "30_elements/color/K*.json", "stab": "30_elements/stab/T*.json", "look": "30_elements/look/L*.json", "blur": "30_elements/blur/B*.json"}[p]
        out += [f for f, d in S.json_items(pat) if d.get("clip") in cl]
        if not out and cl: out.append("(no %s file for %s yet - make it if the clip needs one)" % (p, ",".join(sorted(cl))))
    elif p == "subs" and S.P.exists("30_elements/subs/subs.json"):
        cues = [q["id"] for q in S.P.load("30_elements/subs/subs.json")["cues"] if set(q["w"]) & words or q["id"] == atom]
        found += cues
        out.append("cues: " + (", ".join(cues) or "none") + ("  (r12: if words were cut, re-split these cues)" if follow else ""))
    elif p in ("gfx", "vfx"):
        pat = "30_elements/%s/*/spec.json" % p
        hit = [d.get("id", f) for f, d in S.json_items(pat)
               if (d.get("anchor") or {}).get("word") in words or (d.get("anchor") or {}).get("clip") in cl or d.get("id") == atom]
        found += hit
        out.append("%s anchored in changed span: %s" % (p, ", ".join(hit) or "none"))
    elif p == "inserts":
        hit = [d.get("id") for f, d in S.json_items("30_elements/inserts/I*.json") if (d.get("anchor") or {}).get("word") in words or d.get("id") == atom]
        found += hit
        out.append("inserts anchored in changed span: " + (", ".join(hit) or "none"))
    elif p == "sfx" and S.P.exists("30_elements/sfx/sfx.json"):
        g = set()
        for f, d in S.json_items("30_elements/gfx/*/spec.json") + S.json_items("30_elements/vfx/*/spec.json"):
            a = d.get("anchor") or {}
            if a.get("word") in words or a.get("clip") in cl or d.get("id") == atom: g.add(d.get("id"))
        ev = [e["id"] for e in S.P.load("30_elements/sfx/sfx.json").get("events", [])
              if (e.get("anchor") or {}).get("gfx") in g or (e.get("anchor") or {}).get("clip") in cl or e.get("id") == atom]
        found += ev
        out.append("sfx events: " + (", ".join(ev) or "none"))
    elif p == "music" and S.P.exists("30_elements/music/music.json"):
        order = S.clip_ids("A")
        sp = []
        for m in S.P.load("30_elements/music/music.json").get("spans", []):
            try: a, b = order.index(m["from_clip"]), order.index(m["to_clip"])
            except ValueError: sp.append(m["id"] + "(anchor clip missing!)"); continue
            if any(c in order and a <= order.index(c) <= b for c in cl) or m["id"] == atom: sp.append(m["id"])
        found += sp
        out.append("music spans covering it: " + (", ".join(sp) or "none") + ("  (r11: re-fit span length only)" if follow else ""))
    elif p == "edl" and atom:
        out.append("edl row %s (cutter only, re-lock after)" % atom)
    if p in ("voice", "color", "stab", "look", "blur", "edl"): found = found or bool(cl or atom)
    return out, bool(found)


# ================================================================ briefs
def fill(template, **kw):
    t = open(os.path.join(BRIEFS, template), encoding="utf-8").read()
    for k, v in kw.items(): t = t.replace("{%s}" % k, str(v))
    return t


def brief(S, piece):
    B = S.B
    role = B.maker.get(piece); sk = PIECE_SKILL.get(piece) or ROLE_SKILL.get(role)
    mine = [p for p in ORDER if B.maker.get(p) == role]
    atoms = "all of " + piece
    if piece in PER_CLIP and S.P.exists("20_plan/edl.json"):
        atoms = "clips " + ",".join(S.clip_ids()) + " (one file per clip)"
    print(fill("maker.md", PROJECT=S.root, ROLE=role, SKILL=sk, PIECE=piece, PIECES=", ".join(mine), ATOMS=atoms,
               FILES=", ".join(FILES[piece]), CRITICS=", ".join(B.critics[piece]) or "none in graph",
               DEPS=", ".join(sorted(B.deps[piece])) or "-", EXTRA=role_extra(role)))


def role_extra(role):
    p = os.path.join(BRIEFS, "role_%s.md" % role)
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""


def brief_critic(S, critic, piece):
    sk, cands = critic_skill(critic, piece)
    print(fill("critic.md", PROJECT=S.root, CRITIC=critic, PIECE=piece, SKILL=sk, FALLBACK=", ".join(cands[1:]) or "-",
               FILE="40_checks/%s__%s.json" % (critic, piece), STOP="YES - HARD STOP" if critic in S.B.stops else "no",
               MAKER=S.B.maker.get(piece, "?"), SCOPE_RULE=scope_rule(critic, piece, S)))


def scope_rule(critic, piece, S):
    if critic in S.B.stops or piece == "final":
        return "This is a hard stop / final check: always the WHOLE video, scope full."
    return ("If you were asked to re-check only some clips (--clips), MERGE: load the current %s, replace only the rows/items of "
            "those clips, keep all others, and write coverage.atoms = the union (all clips) with scope full. Never write a "
            "report that covers only the re-checked clips." % ("40_checks/%s__%s.json" % (critic, piece)))


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"): print(__doc__); return
    if a[0] == "--skills":
        for s in ALL_EB: print("%-18s %s" % (s, skill_state(s)))
        return
    B = Brain(); S = State(a[0], B)
    opt = lambda k: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else None
    if "--changed" in a: changed(S, opt("--changed"), opt("--atom"))
    elif "--brief" in a: brief(S, opt("--brief"))
    elif "--brief-critic" in a: brief_critic(S, opt("--brief-critic"), opt("--for") or "final")
    else: plan(S)


if __name__ == "__main__":
    main()
