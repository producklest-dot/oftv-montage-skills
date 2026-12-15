#!/usr/bin/env python3
"""storylib - shared helpers for eb-story (story_build.py, story_check.py, c_story.py).

Pure Python (stdlib only). Reads the analyst files (words/shots/profile), the brain (brain.json) and story.json.
Nothing here decides the story - it classifies, measures and validates. The story itself is the agent's judgement.
"""
import json, os, re, statistics, sys

EB_HOME = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EB_HOME, "tools"))
import ebio  # noqa: E402
import os as _os
_EBL = ("en", _os.environ.get("EB_LANG", "en"))  # 2026-11-26: speech language of the project (EB_LANG=es for Spanish-speaking models)

MANDATORY = ["teaser", "greeting", "fan_thanks", "final"]
ROLES = ["teaser", "greeting", "title", "section", "fan_thanks", "final"]
# phrase padding used for length estimates: CONTRACTS edl example pad_in 0.12 + pad_out 0.18
PAD_S = 0.30
# phrase-content detectors for the mandatory beats (ASR spells OFTV as AFTV/OFTB/... -> accept and warn)
RX_OFTV = re.compile(r"\b(o\.?\s?f\.?\s?t\.?\s?v|a\.?f\.?t\.?v|of tv|oftb|ofdv)\b", re.I)
RX_ONLYFANS = re.compile(r"only\s?fans", re.I)
RX_THANKS = re.compile(r"\b(thank|thanks|love you|grateful)\b", re.I)
RX_FANS = re.compile(r"\b(fans?|you guys|guys|everyone who|my subscribers|support)\b", re.I)
# r69: retention bait written by the editor (never allowed)
RX_BAIT = re.compile(r"(watch (till|to|until) the end|stay tuned|wait for it|coming up|don'?t miss|you won'?t believe|"
                     r"дивись до кінця|далі буде|не перемикай|залишайся|смотри до конца|далее)", re.I)
RX_NOT_HER = re.compile(r"(not her|person filming|background|vendor|noise|camera person)", re.I)
FALLBACK_WORDS = re.compile(r"(graphic|gfx|stock|insert|\bai\b|ai[- ]image|ai[- ]video|map|card|title|caption|subtitle|"
                            r"music montage|montage|archive|графік|сток|вставк|титр|карт)", re.I)


# ---------------------------------------------------------------- brain
def brain():
    return json.load(open(os.path.join(EB_HOME, "brain.json"), encoding="utf-8"))


def genre_info(genre_id):
    """Structure template, coverage, must-have kit, openings/endings and genre rules for one genre, straight from brain.json."""
    b = brain()
    N = {n["id"]: n for n in b["nodes"]}
    g = genre_id or "g_travel"
    kit = [l["target"] for l in b["links"] if l["source"] == g and l["t"] == "has" and l["target"].startswith("gk_")]
    rules = [l["target"] for l in b["links"] if l["source"] == g and l["t"] == "genre"
             and l["target"] in N and N[l["target"]].get("g") != "role" and l["target"][:1] == "r"]
    suffix = g[2:] if g.startswith("g_") else g
    refs_tag = suffix + "_"
    ops = [n for n in b["nodes"] if n["id"].startswith("op_")]
    ens = [n for n in b["nodes"] if n["id"].startswith("en_")]

    def pick(lst):  # genre-proven first (desc cites a reference of this genre)
        return sorted(lst, key=lambda n: (refs_tag not in n.get("desc", ""), n["id"]))
    return {
        "id": g, "label": N.get(g, {}).get("label", g),
        "template": N.get("tpl_" + g, {}).get("desc", ""),
        "coverage": N.get("cov_" + g, {}).get("desc", ""),
        "beat_refs": N.get("win_" + g, {}).get("desc", ""),
        "kit": [{"id": k, "label": N[k]["label"], "desc": N[k]["desc"]} for k in kit if k in N],
        "rules": [{"id": r, "label": N[r].get("label", ""), "desc": N[r].get("desc", "")} for r in rules],
        "openings": [{"id": n["id"], "label": n["label"], "desc": n["desc"], "genre_proven": refs_tag in n.get("desc", "")} for n in pick(ops)],
        "endings": [{"id": n["id"], "label": n["label"], "desc": n["desc"], "genre_proven": refs_tag in n.get("desc", "")} for n in pick(ens)],
        "brain_version": b.get("version", "?"),
    }


def critic_checks(critic="c_story"):
    """[(check_id, label)] the critic must report, in brain order."""
    b = brain()
    N = {n["id"]: n for n in b["nodes"]}
    return [(l["target"], N[l["target"]]["label"]) for l in b["links"]
            if l["source"] == critic and l["t"] == "has" and l["target"] in N]


# ---------------------------------------------------------------- analysis files
class Material:
    def __init__(self, project):
        self.P = ebio.Project(project)
        self.root = self.P.root
        W = self.P.load("10_analysis/words.json")
        self.words = {w["id"]: w for w in W["words"]}
        self.phrases = {p["id"]: p for p in W["phrases"]}
        self.shots = {s["id"]: s for s in self.P.load("10_analysis/shots.json")["shots"]}
        self.profile = self.P.load("10_analysis/profile.json", default={})
        self.project = self.P.load("project.json", default={})
        self.genre = self.profile.get("genre") or self.project.get("genre") or "g_travel"

    # ---- phrases
    def phrase_dur(self, pid):
        p = self.phrases[pid]
        return max(0.0, p["e"] - p["s"])

    def cut_reason(self, pid):
        """Hard reason a phrase may NOT be used (None = allowed). Order = most important first."""
        p = self.phrases[pid]
        q = p.get("quality") or {}
        if p.get("drop"):
            return "dropped_by_analyst"
        if p.get("lang", "en") not in _EBL or "foreign" in p.get("flags", []):
            return "foreign"
        if re.fullmatch(r"\W*(um+|uh+|er+)\W*", p.get("text", ""), re.I):
            return "filler"  # an 'um' is not speech
        if q.get("grammar_ok") is None:
            return "not_reviewed"  # English phrase the analyst did not judge -> cannot prove it is clean
        if "swear" in p.get("flags", []):
            return "swear"
        return None

    def warnings(self, pid):
        """Soft flags the story editor must consciously accept."""
        p = self.phrases[pid]
        q = p.get("quality") or {}
        out = []
        if q.get("grammar_ok") is False or "grammar_error" in p.get("flags", []):
            # r106 (DUCK 2026-11-22): keep the phrase; subtitles show correct English close to her words
            out.append("needs_sub_fix")
        if p.get("take_of"):
            out.append("dup_take_of:" + p["take_of"])
        cl = q.get("clarity")
        if (cl is not None and cl < 0.5) or (cl is None and "unclear" in p.get("flags", [])):
            out.append("unclear(clarity %s)" % q.get("clarity"))
        if RX_NOT_HER.search(p.get("note") or ""):
            out.append("maybe_not_her: " + (p.get("note") or "")[:60])
        if len(p.get("w", [])) <= 2:
            out.append("short(%d words)" % len(p.get("w", [])))
        if "edge" in p.get("flags", []):
            out.append("edge")
        return out

    def shot_of_phrase(self, pid):
        p = self.phrases[pid]
        best = None
        for s in self.shots.values():
            if s["f"] == p["f"] and s["s"] - 0.05 <= p["s"] < s["e"]:
                if best is None or (s["e"] - s["s"]) < (best["e"] - best["s"]):
                    best = s
        return best

    # ---- shots
    def shot_dur(self, rid):
        s = self.shots[rid]
        return max(0.0, s["e"] - s["s"])

    def shot_problem(self, rid):
        s = self.shots[rid]
        pe = s.get("people") or {}
        if pe.get("child") or pe.get("child_like") or s.get("drop_reason") == "child":
            return "child (hard stop)"
        if not s.get("usable", True):
            return "not usable: %s" % s.get("drop_reason")
        return None

    @staticmethod
    def look_key(s):
        lk = s.get("look") or {}
        outfit = re.sub(r"\(.*?\)", "", lk.get("outfit") or "").split(",")[0].strip().lower()
        hair = (lk.get("hair") or "").strip().lower()
        return outfit, hair, lk.get("daypart") or ""

    def with_model(self, rid):
        return bool((self.shots[rid].get("people") or {}).get("model"))

    # ---- budget
    def speech_budget(self):
        en = [p for p in self.phrases.values() if p.get("lang", "en") in _EBL]
        rows = {"all_en": (len(en), sum(self.phrase_dur(p["id"]) for p in en))}
        for reason in ["dropped_by_analyst", "filler", "not_reviewed", "swear"]:
            ps = [p for p in en if self.cut_reason(p["id"]) == reason]
            rows["cut:" + reason] = (len(ps), sum(self.phrase_dur(p["id"]) for p in ps))
        ok = [p for p in en if self.cut_reason(p["id"]) is None]
        ge = [p for p in ok if "needs_sub_fix" in self.warnings(p["id"])]
        rows["usable_en"] = (len(ok), sum(self.phrase_dur(p["id"]) for p in ok))
        rows["  of which needs_sub_fix (grammar slip, kept by r106)"] = (len(ge), sum(self.phrase_dur(p["id"]) for p in ge))
        clean = [p for p in ok if p not in ge]
        rows["  of which grammar-clean (= usable under the OLD rule)"] = (len(clean), sum(self.phrase_dur(p["id"]) for p in clean))
        okd = [p for p in ok if not p.get("take_of")]
        rows["usable_en_no_dup"] = (len(okd), sum(self.phrase_dur(p["id"]) for p in okd))
        fo = [p for p in self.phrases.values() if self.cut_reason(p["id"]) == "foreign"]
        rows["foreign"] = (len(fo), sum(self.phrase_dur(p["id"]) for p in fo))
        return rows


# ---------------------------------------------------------------- story
def load_story(M, path=None):
    p = path or M.P.path("20_plan/story.json")
    if not os.path.exists(p):
        raise SystemExit("missing story: %s" % p)
    return json.load(open(p, encoding="utf-8")), p


def beats_in_order(story):
    return sorted(story.get("beats", []), key=lambda b: (b.get("order", 999), b.get("id", "")))


def trimmed(M, b, pid):
    """(seconds, text) of a phrase after the beat's optional trim {"P142": {"w_in": "W..", "w_out": "W..", "why": ".."}}.
    Trims are cut points at word boundaries for the cutter (never inside a word)."""
    p = M.phrases[pid]
    t = (b.get("trims") or {}).get(pid) or {}
    ws = list(p.get("w", []))
    if t.get("w_in") in ws:
        ws = ws[ws.index(t["w_in"]):]
    if t.get("w_out") in ws:
        ws = ws[:ws.index(t["w_out"]) + 1]
    if not ws or not t or ws == list(p.get("w", [])):
        return M.phrase_dur(pid), p["text"].strip()
    W = M.words
    return max(0.0, W[ws[-1]]["e"] - W[ws[0]]["s"]), " ".join(W[w]["t"] for w in ws) + " [trimmed]"


def beat_estimate(M, b):
    """Estimated seconds of a beat.
    speech_s = sum(phrase durations + PAD_S) of the beat's phrases (raw word times, analyst says starts are 0.1-0.3 s early).
    picture_s = sum of the listed usable shots (upper bound of what can be shown).
    est_s = target_s if given and >= speech_s, else speech_s (a beat can never be shorter than its speech)."""
    ph = [x for x in b.get("phrases", []) if x in M.phrases]
    speech = sum(trimmed(M, b, x)[0] + PAD_S for x in ph)
    pic = sum(M.shot_dur(x) for x in b.get("shots", []) if x in M.shots and not M.shot_problem(x))
    tgt = b.get("target_s")
    est = max(speech, float(tgt)) if tgt is not None else speech
    return {"speech_s": round(speech, 1), "picture_s": round(pic, 1), "target_s": tgt, "est_s": round(est, 1),
            "voiceless": len(ph) == 0}


def timeline_estimate(M, story):
    t, rows = 0.0, []
    for b in beats_in_order(story):
        e = beat_estimate(M, b)
        rows.append(dict(e, id=b["id"], role=b.get("role"), name=b.get("name", ""), tl_s=round(t, 1), tl_e=round(t + e["est_s"], 1)))
        t += e["est_s"]
    return rows, round(t, 1)


def holes(M, b):
    """Phrases cut between two kept phrases of the same clip inside one beat (the sense may break there)."""
    out = []
    kept = [x for x in b.get("phrases", []) if x in M.phrases]
    for a, c in zip(kept, kept[1:]):
        pa, pc = M.phrases[a], M.phrases[c]
        if pa["f"] != pc["f"] or pc["s"] <= pa["s"]:
            continue
        between = [p for p in M.phrases.values() if p["f"] == pa["f"] and pa["e"] <= p["s"] < pc["s"]
                   and p["id"] not in kept and p.get("lang", "en") in _EBL and len(p.get("w", [])) > 2]
        if between:
            out.append({"after": a, "before": c, "cut": [(p["id"], M.cut_reason(p["id"]) or "not chosen", p["text"]) for p in between]})
    return out


def readthrough(M, story):
    """Plain text of the kept phrases of each beat, in order - for the 'does it still make sense alone' judgement."""
    lines = []
    for b in beats_in_order(story):
        txt = " ".join(trimmed(M, b, x)[1] for x in b.get("phrases", []) if x in M.phrases)
        lines.append("### %s [%s] %s\n%s\n" % (b["id"], b.get("role"), b.get("name", ""), txt or "(no voice - picture/music/graphics only)"))
        for g in b.get("gap_cover", []) or []:
            lines.append("    gap cover: %s\n" % json.dumps(g, ensure_ascii=False))
    return "\n".join(lines)


def story_sha1(path):
    import hashlib
    return hashlib.sha1(open(path, "rb").read()).hexdigest()[:16]


def missing_md(M):
    p = M.P.path("20_plan/missing_parts.md")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def parse_len_range(txt):
    """'6-8 min' -> (360, 480); None if not parseable."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)\s*(min|хв)", txt or "")
    if m:
        return float(m.group(1)) * 60, float(m.group(2)) * 60
    return None


def fmt_t(s):
    s = float(s)
    return "%d:%04.1f" % (int(s // 60), s % 60)


# ---- per-beat review hashes (e2e 2026-11-22 fix: one whole-story sha forced 6 full manual re-reviews for small edits)
def beat_sha1(M, b):
    """Hash of what the reader judges for ONE beat: the beat dict (phrases, trims, shots, gap_cover, roles...) + the kept text.
    A change in another beat does not change it, so that beat's manual 'sense' answer stays valid."""
    import hashlib
    keep = {k: v for k, v in b.items() if k not in ("order", "target_s", "attempt")}
    txt = " ".join(trimmed(M, b, x)[1] for x in b.get("phrases", []) if x in M.phrases)
    return hashlib.sha1(json.dumps([keep, txt], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def structure_sha1(story):
    """Hash of the story SHAPE for the whole-story manual answers (boring / weak_minutes): beat ids, roles, order.
    Text edits inside a beat keep it; adding/removing/reordering beats or changing a role changes it."""
    import hashlib
    sh = [(b["id"], b.get("role"), bool(b.get("recap"))) for b in beats_in_order(story)]
    return hashlib.sha1(json.dumps(sh).encode()).hexdigest()[:12]


def review_hashes(M, story):
    bs = beats_in_order(story)
    return {"beat_sha1": {b["id"]: beat_sha1(M, b) for b in bs}, "structure_sha1": structure_sha1(story),
            "first_beat": bs[0]["id"] if bs else None}
