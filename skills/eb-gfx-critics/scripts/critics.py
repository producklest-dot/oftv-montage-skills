#!/usr/bin/env python3
"""critics.py - verdicts of c_stylec, c_motion, c_accent and the per-graphic half of c_fresh (c_fresh__gfx).

Reads 40_checks/gfx_measure/G##.json (measure.py), 40_checks/gfx_look/look.json (the LOOKING agent's answers, strips.py),
specs, style pack, and in project mode story.json / edl.json / timeline / words.json / profile.json.
Writes 40_checks/c_stylec.json, c_motion.json, c_accent.json, c_fresh__gfx.json (check/1; every item has atom = G## so the
conductor can route each FAIL to one graphic; route + fix + attempt; r125 escalation from look.json attempt counts).

  python critics.py <project> | --renders DIR --specs DIR --style FILE --project P --out DIR [--only ...] [--critic c_motion]
"""
import argparse, glob, json, os, re, sys
from urllib.parse import urlparse

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

# purpose of each recipe: one kind of graphic per purpose (k_stylec_0, DUCK "two kinds of graphic on SHABBAT")
PURPOSE = {
    "location-pin": "place", "location-burst": "place", "title-in-world": "place",
    "chapter-word": "section", "counter-roll": "section", "progress-journey": "section", "level-label": "section",
    "step-label": "section", "objective-box": "section",
    "fact-in-empty-space": "fact", "spec-number-behind": "fact", "key-number-in-space": "fact", "history-double-exposure": "fact",
    "credential-line": "fact",
    "event-caption": "price", "item-label": "label", "object-label": "label", "word-sticker": "label", "aside-caption": "label",
    "swing-card": "proof", "two-depth-photo": "proof", "card-on-surface": "proof", "pip-callback": "proof", "phone-screen-panel": "proof",
    "title-over-live": "title", "title-behind-person": "title", "title-hook-word": "title", "title-kinetic-stack": "title",
    "title-on-blur": "title", "title-material": "title",
    "name-tag": "name", "handle-oftv-mention": "name",
    "final-card": "final", "click-card-cursor": "final",
    "confetti-burst": "hearts", "route-line": "route", "map-explainer": "route", "diorama-map-3d": "route",
}
# longest on-screen span seen in the references for this device (RECIPES.md "Timing" lines; +10 % tolerance applied)
SPAN_MAX = {
    "location-pin": (5.0, "wAeKa 22-27 s"), "title-over-live": (5.0, "wAeKa 9.5-14.5 s"), "chapter-word": (3.5, "Durniev 19.72-23.2 s"),
    "name-tag": (3.3, "Tcdx3 21.2-24.5 s"), "fact-in-empty-space": (4.0, "wAeKa 64-68 s"), "final-card": (9.0, "Durniev 39:58.7-40:07"),
    "route-line": (3.0, "GpQSU 12:40-12:43"), "spec-number-behind": (6.0, "7pvZW 174-180 s"), "progress-journey": (5.0, "gTKS8 HUD 3-5 s"),
    "handle-oftv-mention": (5.5, "WadUU 0:02-0:07.5"), "item-label": (3.0, "wAeKa 115-118 s"), "title-behind-person": (2.0, "28SVv 18.0-19.8"),
}
CARD_RECIPES = {"swing-card", "two-depth-photo", "card-on-surface", "object-cutout-flyin", "pip-callback", "phone-screen-panel"}
PHOTO_RECIPES = CARD_RECIPES | {"history-double-exposure", "flanking-panels", "split-triptych"}
STRUCT_NUM = {"counter-roll", "progress-journey", "hud-instrument", "level-label", "step-label", "route-line"}
CPS = 17.0          # Netflix Timed Text Style Guide: 20 cps adult max, 17 cps children; graphics compete with subtitles + picture
WCAG_MIN = 3.0      # WCAG 2.x AA contrast for large text
FUNC = set("a an the in on at of to for and or with from by into onto as but".split())
BAN_TEXT = ["subscribe", "next episode", "to be continued", "coming up", "see u next", "see you next week", "like and"]


def load_names(S):
    names = []
    for l in open(os.path.join(C.SKILL, "names.txt"), encoding="utf-8"):
        l = l.strip()
        if l and not l.startswith("#"): names.append(l)
    if S.project:
        pj = S.project.load("project.json", default={})
        if pj.get("model"): names.append(str(pj["model"]))
        if S.project.exists("10_analysis/words.json"):
            for w in S.project.load("10_analysis/words.json")["words"]:
                if set(w.get("flags") or []) & {"place", "name", "brand"}: names.append(w.get("fix") or w["t"])
    return names


_SPELL = None
def misspelled(word, known):
    global _SPELL
    if word.lower() in known: return False
    if _SPELL is None:
        from AppKit import NSSpellChecker
        _SPELL = NSSpellChecker.sharedSpellChecker()
    w = word.capitalize() if word.isupper() else word
    return _SPELL.checkSpellingOfString_startingAt_(w, 0).length > 0


def toks(s):
    return [t for t in re.findall(r"[A-Za-z][A-Za-z']*", s)]


def multiword_names(names, texts):
    mw = {n.lower() for n in names if " " in n}
    for _, t in texts:
        for m in re.finditer(r"\b([A-Z][a-z]+(?:[ -][A-Z][a-z]+)+)\b", t): mw.add(m.group(1).lower().replace("-", " "))
    return mw


def item(g, problem, rule, fix, sev="fail", route="eb-motion", **kw):
    d = {"atom": g.id, "problem": problem, "rule": rule, "fix": fix, "route": route, "severity": sev}
    d.update(kw); return d


def escalate(items, look):
    """r125: add the attempt count; on the 3rd failure ask for another approach, after that remove the graphic."""
    for it in items:
        if it.get("severity") != "fail": continue
        n = ((look.get("items") or {}).get(it["atom"]) or {}).get("attempt", 0) + 1
        it["attempt"] = n
        if n == 3: it["fix"] = "3rd attempt by ANOTHER approach (other recipe / other zone / next shot, r20/r125): " + it["fix"]
        elif n > 3: it["fix"] = "REMOVE this graphic and report it (r125: failed %d times)" % (n - 1); it["route"] = "eb-motion+conductor"
    return items


class Run:
    def __init__(self, S):
        self.S = S
        self.M = {}
        md = os.path.join(S.out, "40_checks", "gfx_measure")
        for g in S.items:
            p = os.path.join(md, g.id + ".json")
            if os.path.exists(p): self.M[g.id] = json.load(open(p))
        lp = os.path.join(S.out, "40_checks", "gfx_look", "look.json")
        self.look = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else {}
        self.names = load_names(S)
        self.known = {t.lower() for n in self.names for t in toks(n)} | {n.lower() for n in self.names}
        self.story = S._load("20_plan/story.json")
        self.edl = S._load("20_plan/edl.json")
        self.tl = S.timeline
        self.profile = S._load("10_analysis/profile.json") or {}
        self.genre = self.profile.get("genre") or S.style.get("genre")

    def ans(self, gid, key):
        return (((self.look.get("items") or {}).get(gid) or {}).get("answers") or {}).get(key)

    def reason(self, gid, key):
        return (((self.look.get("items") or {}).get(gid) or {}).get("reasons") or {}).get(key, "")

    def g_time(self, g):
        """Timeline start/end of a graphic (project mode with timeline only)."""
        if not self.tl: return None
        w = (g.spec.get("anchor") or {}).get("word")
        if w and w in self.tl.get("words", {}):
            s = self.tl["words"][w][0] + float((g.spec.get("anchor") or {}).get("offset", 0))
            return s, s + float(g.spec.get("dur") or (self.M.get(g.id) or {}).get("dur") or 0)
        return None

    def beat_span(self, bid):
        if not (self.tl and self.edl): return None
        ids = {c["id"] for c in self.edl["clips"] if c.get("beat") == bid}
        sp = [(c["tl_s"], c["tl_e"]) for c in self.tl["clips"] if c["id"] in ids and c.get("track", "A") == "A"]
        return (min(s for s, _ in sp), max(e for _, e in sp)) if sp else None

    # ------------------------------------------------------------ c_motion
    def c_motion(self):
        S, rows = self.S, []
        K = {k: [] for k in ["k_motion_0", "k_motion_1", "k_motion_2", "k_motion_3", "k_ref_47", "k_ref_48"]}
        ev = {k: [] for k in K}
        for g in S.items:
            M = self.M.get(g.id)
            if not M or M.get("empty"):
                K["k_motion_0"].append(item(g, "no measurement / empty render", "-", "run measure.py; re-render")); continue
            e, x, fl, j = M["entry"], M["exit"], M["flicker"], M["hold_jitter"]
            # flicker
            bad = fl.get("dropouts") or []
            if bad: K["k_motion_0"].append(item(g, "single-frame dropout/flash at frames %s" % bad[:6], "k_motion_0",
                                                "find the element that blinks at those frames (z-order / visibility test) and re-render"))
            if fl.get("mass_alt_frames", 0) >= 3 or fl.get("luma_alt_frames", 0) >= 3:
                K["k_motion_0"].append(item(g, "alternating alpha/luma during hold (%s / %s frames)" % (fl.get("mass_alt_frames"), fl.get("luma_alt_frames")),
                                            "k_motion_0", "remove per-frame randomness (noise seed per frame, sub-pixel snapping) in the template"))
            ev["k_motion_0"].append("%s dropouts=%d alt=%s/%s resid99=%s/%s" % (g.id, len(bad), fl.get("mass_alt_frames"), fl.get("luma_alt_frames"),
                                    fl.get("mass_resid_p99"), fl.get("luma_resid_p99")))
            # jerk / pop / jitter
            hard_in = e["pop_ratio"] >= 0.5 and e["travel_px"] < 20 and abs(e["scale_from"] - 1) < 0.05 and e["fade_frames"] <= 1
            if hard_in: K["k_motion_1"].append(item(g, "appears in one frame with no motion (pop %.2f)" % e["pop_ratio"], "RECIPES title-over-live 'cheap if hard cut in'",
                                                    "give it an entry from the style pack (in_ms %s, %s) with motion blur" % ((S.style.get("motion") or {}).get("in_ms"), (S.style.get("motion") or {}).get("ease_in"))))
            if e["reversals"] > 2:
                K["k_motion_1"].append(item(g, "entry changes direction %d times (ricochet)" % e["reversals"], "k_motion_1",
                                            "one overshoot max (pack overshoot %s)" % (S.style.get("motion") or {}).get("overshoot"), sev="warn"))
            rt = M.get("rel_tremble") or {}
            if "rms_px_4k" in rt and not rt.get("tracked") and "own_rms_px_4k" in rt:
                # round 2: locked graphic (static shot, no track) -> its own motion in the frame is the tremble
                rt = dict(rt, rms_px_4k=rt["own_rms_px_4k"], p95_px_4k=rt["own_rms_px_4k"], judged="own motion (locked to the frame)")
            if "rms_px_4k" in rt:
                # decision 2026-11-22: tremble = residual RELATIVE TO THE PLATE at the anchor, RMS <= 0.5 px at 4K
                if rt["rms_px_4k"] > 0.5:
                    K["k_motion_1"].append(item(g, "graphic trembles against the plate: residual RMS %.2f px @4K (p95 %.2f; limit 0.5)" % (rt["rms_px_4k"], rt["p95_px_4k"]),
                                                "k_motion_1 (relative-to-plate residual)", "track interpolated to the render fps, reference-anchored, no per-frame rounding"))
                elif rt["rms_px_4k"] > 0.35:
                    K["k_motion_1"].append(item(g, "slight tremble vs plate %.2f px RMS @4K" % rt["rms_px_4k"], "k_motion_1", "check track noise", sev="warn"))
                if rt.get("tracked") and abs(rt.get("slide_px_4k", 0)) > 8:
                    K["k_motion_1"].append(item(g, "graphic slides %.1f px @4K against the plate over the hold" % rt["slide_px_4k"], "k_motion_1 (stuck to the surface)",
                                                "reference-anchored track (no drift)", sev="warn"))
            elif "na" not in j:
                if j["step_max_px"] > 1.0 or j["dev_max_px"] > 1.0:
                    K["k_motion_1"].append(item(g, "graphic trembles during hold: step %.2f px, dev %.2f px (1080p)" % (j["step_max_px"], j["dev_max_px"]),
                                                "k_motion_1 (DUCK: labels on the map tremble)", "position must be a smooth function of t; no integer rounding per frame"))
                elif j["step_max_px"] > 0.5:
                    K["k_motion_1"].append(item(g, "slight tremble %.2f px" % j["step_max_px"], "k_motion_1", "check rounding of positions", sev="warn"))
            if x["cut_ratio"] >= 0.5 and g.recipe not in CARD_RECIPES | {"chapter-word"}:
                K["k_motion_1"].append(item(g, "disappears in one frame (exit cut %.2f)" % x["cut_ratio"], "RECIPES 'hard cut out'",
                                            "add out_ms %s exit or end on a cut of the plate" % (S.style.get("motion") or {}).get("out_ms"), sev="warn"))
            ev["k_motion_1"].append("%s pop=%.2f travel=%.0fpx scale_from=%.2f fade_f=%d rev=%d rel_tremble=%s jitter=%s exit_cut=%.2f" % (
                g.id, e["pop_ratio"], e["travel_px"], e["scale_from"], e["fade_frames"], e["reversals"], rt.get("rms_px_4k", rt.get("na")),
                j.get("step_max_px", j.get("na", "")), x["cut_ratio"]))
            # too long
            vis = M["visible_s"]; mx = SPAN_MAX.get(g.recipe)
            tt = self.g_time(g)
            if mx and vis > mx[0] * 1.1:
                K["k_motion_2"].append(item(g, "on screen %.1f s, references hold this device <= %.1f s (%s)" % (vis, mx[0], mx[1]), "k_motion_2 / RECIPES timing",
                                            "shorten dur to <= %.1f s" % mx[0]))
            ev["k_motion_2"].append("%s visible %.2fs (ref max %s)" % (g.id, vis, mx[0] if mx else "none measured"))
            # on time (needs timeline)
            if tt:
                w = (g.spec.get("anchor") or {}).get("word"); ws = self.tl["words"][w][0]
                if abs(tt[0] - ws) > 1.0:
                    K["k_motion_3"].append(item(g, "starts %.2f s away from its word %s" % (tt[0] - ws, w), "k_motion_3 (eb-vfx: within 1.0 s)", "set anchor.offset so it starts with the word"))
                ev["k_motion_3"].append("%s start %.2f word %.2f" % (g.id, tt[0], ws))
                cuts = [c for c in self.tl.get("cuts", []) if tt[0] + 0.1 < c < tt[1] - 0.1]
                for c in cuts:   # punch-in = next clip from the same raw file
                    a_ = [k for k in self.tl["clips"] if abs(k["tl_e"] - c) < 0.02 and k.get("track", "A") == "A"]
                    b_ = [k for k in self.tl["clips"] if abs(k["tl_s"] - c) < 0.02 and k.get("track", "A") == "A"]
                    oend = tt[0] + x["start_frame"] / M["fps"]
                    if a_ and b_ and a_[0].get("f") == b_[0].get("f") and abs(oend - c) < 0.1:
                        K["k_ref_47"].append(item(g, "card leaves exactly at a punch-in cut %.2f" % c, "k_ref_47 (cards survive punch-ins)", "keep it through the reframe"))
            # cards: 8-10 frames + blur
            b = e.get("blur")
            if g.recipe in CARD_RECIPES:
                if not (0.25 <= e["s"] <= 0.45):
                    K["k_ref_47"].append(item(g, "card entry %.2f s (%d f @%g) - Durniev lands in 8-10 frames = 0.27-0.40 s" % (e["s"], e["frames"], M["fps"]), "k_ref_47", "entry 0.3 s"))
                if b and b["sharp_ratio"] > 0.8:
                    K["k_ref_47"].append(item(g, "no motion blur at %.0f px/frame (edge sharpness %.2f of hold)" % (b["speed_px_f"], b["sharp_ratio"]), "k_ref_47 / RECIPES 48", "shutter >= 180 deg"))
            elif b and b["sharp_ratio"] > 0.85:
                K["k_ref_47"].append(item(g, "moves %.0f px/frame without motion blur (sharpness %.2f)" % (b["speed_px_f"], b["sharp_ratio"]), "k_ref_47", "enable motion blur on the moving layer", sev="warn"))
            ev["k_ref_47"].append("%s entry %.2fs %df blur=%s" % (g.id, e["s"], e["frames"], (b or {}).get("sharp_ratio")))
            # counters
            if g.recipe in ("counter-roll", "hud-instrument"):
                d = g.spec.get("data") or {}; r = M.get("roll")
                if d.get("from") is None or d.get("from") == d.get("to"):
                    K["k_ref_48"].append(item(g, "counter has no previous value (data.from)", "k_ref_48", "set data.from = previous stop/day number"))
                if r and (r["changing"] < 6 or r["changing"] < 0.6 * max(1, r["frames"])):
                    K["k_ref_48"].append(item(g, "roll changes on %d of %d frames - reads as a jump" % (r["changing"], r["frames"]), "k_ref_48", "roll the digit over >= 0.2 s"))
                ev["k_ref_48"].append("%s from=%s to=%s roll=%s" % (g.id, d.get("from"), d.get("to"), r))
        L = dict(C.brain_checks("c_motion"))
        for k in K:
            na = None
            if k == "k_motion_3" and not ev[k]: na = "no timeline/anchor words yet (directory test or EDL not locked) - re-run after the assembler"
            if k == "k_ref_48" and not ev[k]: na = "no counter in the checked set"
            rows.append(C.check_row(k, L.get(k, k), escalate(K[k], self.look), "; ".join(ev[k]), na=na))
        # extra: reading time
        R, evr = [], []
        for g in S.items:
            M = self.M.get(g.id)
            if not M or M.get("empty"): continue
            chars = sum(len(t) for _, t in g.texts()); need = chars / CPS
            if chars and M["readable_s"] < need:
                R.append(item(g, "%d chars need %.1f s at %d cps, readable only %.1f s" % (chars, need, CPS, M["readable_s"]), "k_gfx_read (Netflix TTSG 17 cps)",
                              "hold >= %.1f s or cut the text" % need))
            evr.append("%s %dch / %.2fs = %.1f cps" % (g.id, chars, M["readable_s"], chars / max(0.01, M["readable_s"])))
        rows.append(C.check_row("k_gfx_read", "Текст графіки встигаєш прочитати (<= 17 символів/с)", escalate(R, self.look), "; ".join(evr)))
        return C.write_check(S.out, "c_motion", S.checked_label(), rows)

    # ------------------------------------------------------------ c_stylec
    def c_stylec(self):
        S, st, rows = self.S, self.S.style, []
        L = dict(C.brain_checks("c_stylec"))
        # k_stylec_0 one kind per purpose
        by = {}
        for g in S.items: by.setdefault(PURPOSE.get(g.recipe, g.recipe), set()).add(g.recipe)
        it0 = []
        for p, rs in by.items():
            if len(rs) > 1:
                for g in S.items:
                    if PURPOSE.get(g.recipe, g.recipe) == p:
                        it0.append(item(g, "purpose '%s' is served by %d different devices: %s" % (p, len(rs), ", ".join(sorted(rs))), "k_stylec_0 (DUCK: two kinds of graphic on SHABBAT)",
                                        "pick ONE device for '%s' and rebuild the others with it" % p, sev="fail" if g.recipe != sorted(rs)[0] else "warn"))
        rows.append(C.check_row("k_stylec_0", L["k_stylec_0"], escalate(it0, self.look), "purposes: " + "; ".join("%s=%s" % (p, ",".join(sorted(r))) for p, r in by.items())))
        # k_stylec_1 one style: palette pixels, spec overrides, look 'consistent'
        it1, ev1 = [], []
        for g in S.items:
            M = self.M.get(g.id) or {}; col = (M.get("hold") or {}).get("colours") or {}
            off = col.get("off_palette", [])
            for o in off:
                sev = "doubt" if g.recipe in PHOTO_RECIPES else "fail"
                it1.append(item(g, "rendered colour %s (%.0f%% of flat pixels) is %.0f dE00 from the nearest pack colour '%s'" % (o["hex"], 100 * o["w"], o["dE00"], o["nearest"]),
                                "k_stylec_1 / G1", "use palette colours only (or tints of them)", sev=sev))
            ov = [k for k in ("font", "fonts", "colour", "color", "fill", "palette", "motion", "ease") if k in g.spec]
            if ov: it1.append(item(g, "spec overrides the style pack: %s" % ov, "k_stylec_1", "remove overrides; change the pack if the video needs it"))
            if self.ans(g.id, "consistent") is False:
                it1.append(item(g, "looking agent: not the same family - " + self.reason(g.id, "consistent"), "k_stylec_1", (self.look["items"][g.id].get("fix") or "")))
            ev1.append("%s colours=%s distinct=%s" % (g.id, [c["hex"] + "/" + str(c["nearest"]) for c in col.get("clusters", [])], col.get("distinct")))
        rows.append(C.check_row("k_stylec_1", L["k_stylec_1"], escalate(it1, self.look), "; ".join(ev1)))
        # k_stylec_2 / k_ref_45 plates
        it2, ev2 = [], []
        for g in S.items:
            H = (self.M.get(g.id) or {}).get("hold") or {}
            for tb in H.get("text_boxes", []):
                if tb["cov"] >= 0.85:
                    photo = tb["fill_std"] >= 20
                    it2.append(item(g, "text '%s' sits on a %s fill (alpha cover %.0f%%)" % (tb["text"], "textured (photo/card)" if photo else "FLAT", 100 * tb["cov"]),
                                    "G6 no filled plates", "text with shadow/outline/glow in space, or a physical object (card in perspective)", sev="doubt" if photo else "fail"))
            sc = H.get("scrim") or {}
            if sc.get("fill", 0) >= 0.6 and sc.get("alpha_median", 0) >= 0.3 and sc.get("hard_edge", 1.0) >= 0.5:
                it2.append(item(g, "semi-transparent darkening reads as a box (fill %.2f, alpha %.2f)" % (sc["fill"], sc["alpha_median"]), "RECIPES 30 'grey box'", "feather it to an irregular vignette or drop it"))
            ev2.append("%s boxes=%s scrim=%s" % (g.id, [(t["text"][:14], t["cov"]) for t in H.get("text_boxes", [])], sc))
        r2 = C.check_row("k_stylec_2", L["k_stylec_2"], escalate(it2, self.look), "; ".join(ev2))
        rows.append(r2); rows.append(dict(r2, id="k_ref_45", label=L.get("k_ref_45", "k_ref_45")))
        # k_stylec_3 text without mistakes: spelling + OCR vs spec + line breaks
        it3, ev3 = [], []
        for g in S.items:
            tx = g.texts(); mw = multiword_names(self.names, tx)
            for k, t in tx:
                if t.startswith("@"): continue
                bad = [w for w in toks(t) if len(w) > 1 and misspelled(w, self.known)]
                if bad: it3.append(item(g, "spelling: %s in '%s'" % (bad, t), "k_stylec_3", "fix the text (names list: names.txt)"))
                if "  " in t: it3.append(item(g, "double space in '%s'" % t, "k_stylec_3", "single spaces"))
            H = (self.M.get(g.id) or {}).get("hold") or {}
            lines = sorted(H.get("ocr_grey", []), key=lambda r: (round(r["b"][1] / 20), r["b"][0]))
            spec_words = {w.lower() for _, t in tx for w in toks(t) if len(w) > 2}
            ocr_words = {w.lower() for l in H.get("ocr_grey", []) for w in toks(l["t"])}   # graphic's own layer only (no plate signs)
            miss = sorted(spec_words - ocr_words)
            if miss and len(miss) >= max(1, len(spec_words) // 3):
                it3.append(item(g, "words not found by OCR on the render: %s" % miss[:8], "k_stylec_3", "check the render for missing/garbled words", sev="doubt"))
            ocr_join = " ".join(l["t"] for l in H.get("ocr_grey", []))
            for num in sorted({n for _, t in tx for n in re.findall(r"\d{2,}", t)}):
                if num not in ocr_join:
                    it3.append(item(g, "number %s reads as %r on the render (part hidden / broken)" % (num, [l["t"] for l in H.get("ocr_grey", []) if re.search(r"\d", l["t"])]),
                                    "k_stylec_3 + recipe 1/92 'cheap if letters hidden so the word is unreadable'", "no digit may be crossed by her matte: move the number to a free zone"))
            for a_, b_ in zip(lines, lines[1:]):
                la, fb = toks(a_["t"]), toks(b_["t"])
                if not la or not fb: continue
                if "%s %s" % (la[-1].lower(), fb[0].lower()) in mw or any(n.endswith(la[-1].lower()) and n.split()[0] == la[-1].lower() and n.split()[1] == fb[0].lower() for n in mw if " " in n):
                    it3.append(item(g, "line break splits a name: '%s / %s'" % (la[-1], fb[0]), "k_stylec_3 (break by meaning)", "keep '%s %s' on one line" % (la[-1], fb[0])))
                elif la[-1].lower() in FUNC and len(la) > 1:
                    it3.append(item(g, "line ends with '%s' ('%s / %s')" % (la[-1], a_["t"], b_["t"]), "k_stylec_3 (break by meaning)", "move '%s' to the next line" % la[-1], sev="warn"))
            ev3.append("%s ocr=%s" % (g.id, [l["t"] for l in lines]))
            # facts: two independent sources (r49); numbers need facts or her word (r88)
            facts = g.spec.get("facts") or []
            for f in facts:
                doms = {urlparse(u).netloc.replace("www.", "").split(".")[-2] if urlparse(u).netloc.count(".") else urlparse(u).netloc for u in f.get("sources", [])}
                if len(doms) < 2: it3.append(item(g, "fact '%s' has %d independent source(s)" % (f.get("claim"), len(doms)), "r49", "two independent sources or drop the fact"))
            nums = [t for _, t in tx if re.search(r"\d", t)]
            if nums and not facts and g.recipe not in STRUCT_NUM and not (g.spec.get("data") or {}).get("source"):
                it3.append(item(g, "number %s with no facts[] and no data.source word" % nums, "r49 / r88", "add 2 sources or the word id she says it in"))
            if facts: ev3.append("%s facts=%s" % (g.id, [(f.get("claim"), len(f.get("sources", []))) for f in facts]))
        rows.append(C.check_row("k_stylec_3", L["k_stylec_3"], escalate(it3, self.look), "; ".join(ev3),
                                manual="facts are not re-verified by this critic: c_text owns truth; here only 'two sources recorded'"))
        # k_stylec_y0 / k_ref_44 style made for this video
        ity, evy = [], []
        mine = os.path.realpath(S.style_path) if S.style_path else None
        others = [p for p in glob.glob("/Volumes/CLAUDE/3_Work/montage/*/10_analysis/style_pack.json") if os.path.realpath(p) != mine]
        myf = {v.get("family") for v in (st.get("fonts") or {}).values() if isinstance(v, dict)}
        mysha = set()
        if S.project and S.project.exists("10_analysis/sources.json"):
            mysha = {f.get("sha1_16") for f in S.project.load("10_analysis/sources.json")["files"]} - {None}
        for p in others:
            try: o = json.load(open(p, encoding="utf-8"))
            except Exception: continue
            osrc = os.path.join(os.path.dirname(p), "sources.json")
            if mysha and os.path.exists(osrc):
                try:
                    if mysha & {f.get("sha1_16") for f in json.load(open(osrc))["files"]}:
                        evy.append("skipped %s (same footage = same video, test copy)" % p); continue
                except Exception: pass
            of = {v.get("family") for v in (o.get("fonts") or {}).values() if isinstance(v, dict)}
            same = myf & of - {None}
            if o.get("name") == st.get("name") or (o.get("palette") == st.get("palette")):
                ity.append({"atom": "style_pack", "problem": "same name/palette as %s" % p, "rule": "r91", "fix": "new pack from this video's footage", "route": "eb-motion", "severity": "fail"})
            elif same and len(same) >= 2:
                ity.append({"atom": "style_pack", "problem": "fonts %s already used by %s" % (sorted(same), p), "rule": "r91", "fix": "pick other fonts", "route": "eb-motion", "severity": "fail"})
        if not st.get("palette_source"): ity.append({"atom": "style_pack", "problem": "no palette_source (colours not sampled from this footage)", "rule": "r91", "fix": "style_pack.py --talk ...", "route": "eb-motion", "severity": "fail"})
        evy.append("pack '%s' saved %s, palette_source=%s, fonts=%s, compared with %d other packs" % (st.get("name"), st.get("saved"), bool(st.get("palette_source")), sorted(f for f in myf if f), len(others)))
        r = C.check_row("k_stylec_y0", L["k_stylec_y0"], ity, "; ".join(evy)); rows.append(r)
        rows.append(dict(r, id="k_ref_44", label=L.get("k_ref_44", "k_ref_44")))
        # k_stylec_y1 no editor-side comments
        ity1, evy1 = [], []
        first = re.compile(r"\b(i|i'm|me|my|mine|we|us|our)\b", re.I)
        third = re.compile(r"\b(she|she's|her|hers|herself)\b", re.I)
        for g in S.items:
            voice = g.spec.get("voice") or g.spec.get("text_voice")
            for k, t in g.texts():
                if third.search(t) and voice not in ("object_label",):
                    ity1.append(item(g, "'%s' talks ABOUT her in 3rd person = narrator/editor voice" % t, "k_stylec_y1 (RECIPES conflicts: narrator captions dropped)",
                                     "say it in her voice ('my order') or as a label on the object ('falafel 25 ILS'), or drop the line")); continue
                jokey = k in ("react", "joke", "aside", "comment", "gag", "label_joke") or (t.strip().endswith(("!", "?!")) and k not in ("title",))
                if not jokey: continue
                if voice in ("her_inner", "her_words", "object_label", "flirt") or first.search(t): evy1.append("%s '%s' voice=%s ok" % (g.id, t, voice or "1st person")); continue
                ity1.append(item(g, "'%s' reads as an editor comment (no voice marker, not 1st person)" % t, "k_stylec_y1 (only her inner voice / object labels / light flirt)",
                                 "rewrite as her inner voice ('I ...') anchored to her reaction, or as a label on the object, or remove"))
        rows.append(C.check_row("k_stylec_y1", L["k_stylec_y1"], escalate(ity1, self.look), "; ".join(evy1) or "%d graphics scanned for joke/aside texts" % len(S.items)))
        # k_ref_43 fonts: template source analysis (engine draws only pack font files) + subs font
        tdir = os.path.join(C.EDITOR, "library/graphics/templates")
        roles, lit = {}, []
        for g in S.items:
            tp = os.path.join(tdir, g.recipe or "", "template.py")
            if not os.path.exists(tp): continue
            src = open(tp, encoding="utf-8").read()
            roles[g.id] = sorted(set(re.findall(r'C\.fonts(?:\[|\.get\()"(\w+)"', src)))
            if re.search(r"\.(ttf|otf)['\"]", src): lit.append(g.id)
        fam = {r: (st.get("fonts") or {}).get(r, {}).get("family") for rs in roles.values() for r in rs}
        it43 = [item(g, "template has a hard-coded font file", "k_ref_43", "use C.fonts[...] from the pack") for g in S.items if g.id in lit]
        subs_font = (st.get("subs") or {}).get("family")
        if S.project and S.project.exists("30_elements/subs/style.json"):
            sf = S.project.load("30_elements/subs/style.json").get("font", "")
            if subs_font and subs_font.lower().replace(" ", "") not in str(sf).lower().replace(" ", ""):
                it43.append({"atom": "subs/style.json", "problem": "subtitle font %s differs from pack subs %s" % (sf, subs_font), "rule": "k_ref_43", "fix": "one subtitle font", "route": "subber", "severity": "fail"})
        if len({f for f in fam.values() if f}) > 3:
            it43.append({"atom": "style_pack", "problem": "%d font families rendered" % len(set(fam.values())), "rule": "k_ref_43", "fix": "title + body (+ one hand font)", "route": "eb-motion", "severity": "fail"})
        rows.append(C.check_row("k_ref_43", L.get("k_ref_43", "k_ref_43"), it43,
                                "roles per graphic %s -> families %s; subs font %s; literal font files in templates: %s" % (roles, fam, subs_font, lit or "none"),
                                manual="pixel-level font identity is not measured; the looking agent confirms on family.jpg"))
        # k_ref_46 accent from this footage
        ps = (st.get("palette_source") or {}).get("accent")
        it46 = []; ev46 = "no palette_source.accent"
        if ps and isinstance(ps, list) and len(ps) >= 2 and str(ps[1]).startswith("#"):
            la, ls = C.rgb2lab(C.hex2rgb(st["palette"]["accent"])[None])[0], C.rgb2lab(C.hex2rgb(ps[1])[None])[0]
            _, ca, ha = C.lch(la[None]); _, cs, hs = C.lch(ls[None])
            dh = float(abs((ha[0] - hs[0] + 180) % 360 - 180))
            ev46 = "accent %s vs sampled %s (%s, weight %s): hue diff %.1f deg, dE00 %.1f" % (st["palette"]["accent"], ps[1], ps[0], ps[2] if len(ps) > 2 else "?", dh, float(C.de2000(la, ls)))
            if dh > 15: it46.append({"atom": "style_pack", "problem": "accent hue %.0f deg away from the sampled footage colour" % dh, "rule": "k_ref_46", "fix": "keep the sampled hue; change only lightness/chroma", "route": "eb-motion", "severity": "fail"})
        else:
            it46.append({"atom": "style_pack", "problem": "accent not traced to footage", "rule": "k_ref_46", "fix": "sample accent from the footage", "route": "eb-motion", "severity": "fail"})
        rows.append(C.check_row("k_ref_46", L.get("k_ref_46", "k_ref_46"), it46, ev46))
        # extra: readable (contrast WCAG + 480p OCR)
        itr, evr = [], []
        for g in S.items:
            H = (self.M.get(g.id) or {}).get("hold") or {}
            import difflib
            spec_t = {w.lower() for _, t in g.texts() for w in toks(t) if len(w) > 1}
            for c in H.get("contrast", []):
                ct = [w.lower() for w in toks(c["text"]) if len(w) > 1]
                if not any(difflib.SequenceMatcher(None, w, v).ratio() >= 0.75 for w in ct for v in spec_t) and not re.search(r"\d{2,}", c["text"]):
                    continue      # OCR line that is not the graphic's text (plate signs / garbage under a scrim)
                lim = c.get("limit", WCAG_MIN)
                if c["ratio"] < lim:
                    itr.append(item(g, "'%s' contrast %.1f:1 on the composite over the hold (worst %.1f; limit %.1f:1)" % (c["text"], c["ratio"], c.get("ratio_min", c["ratio"]), lim),
                                    "WCAG 2.x: 4.5:1 small, 3:1 display (legibility.py)", "re-ink / local shade / outline, or another zone", sev="fail"))
            full = {w.lower() for l in H.get("ocr_grey", []) for w in toks(l["t"])}; low = {w.lower() for l in H.get("ocr_alpha_480", H.get("ocr_480", [])) for w in toks(l["t"])}
            if full and len(low & full) < 0.7 * len(full):
                itr.append(item(g, "at 480p OCR keeps %d of %d words (%s lost)" % (len(low & full), len(full), sorted(full - low)[:6]), "readable at 480p", "bigger / bolder small lines", sev="fail"))
            if self.ans(g.id, "readable_480p") is False:
                itr.append(item(g, "looking agent: not readable at 480p - " + self.reason(g.id, "readable_480p"), "readable at 480p", self.look["items"][g.id].get("fix", "")))
            evr.append("%s contrast=%s 480p=%d/%d" % (g.id, [c["ratio"] for c in H.get("contrast", [])], len(low & full), len(full)))
        rows.append(C.check_row("k_gfx_read", "Текст графіки читається: контраст >= 4.5:1 (дрібний) / 3:1 (великий) на композиті, слова видно на 480p", escalate(itr, self.look), "; ".join(evr)))
        # DUCK hard rule 2026-11-22: no brand logo / mark / icon, no @handle in any graphic
        itb, evb = [], []
        for g in S.items:
            H = (self.M.get(g.id) or {}).get("hold") or {}; br = H.get("brand") or {}
            ats = [t for _, t in g.texts() if "@" in t] + br.get("at_sign", [])
            if ats: itb.append(item(g, "@handle on screen: %s" % ats, "DUCK 2026-11-22: no @handle (her handle is unknown)", "write 'OnlyFans' + her name, no handle"))
            keys = [k_ for k_ in ("logo", "icon", "brand_mark", "platform_logo", "badge") if k_ in g.spec or k_ in (g.spec.get("data") or {})]
            if keys: itb.append(item(g, "brand logo/icon field in spec: %s" % keys, "DUCK 2026-11-22: no brand logo", "plain text only"))
            for mk in br.get("mark_next_to_brand", []):
                itb.append(item(g, "a non-text shape sits %s of the 'OnlyFans' word (fill %.2f) - reads as a logo/icon" % (mk["side"], mk["fill"]),
                                "DUCK 2026-11-22: no OnlyFans logo / mark", "remove the mark; the word alone, in the video's type"))
            evb.append("%s at=%s marks=%s" % (g.id, ats, br.get("mark_next_to_brand")))
        rows.append(C.check_row("k_gfx_brand", "Без логотипів брендів, значків і @хендлів (лише слово OnlyFans + ім'я)", escalate(itb, self.look), "; ".join(evb)))
        return C.write_check(S.out, "c_stylec", S.checked_label(), rows)

    # ------------------------------------------------------------ c_accent
    def c_accent(self):
        S, rows = self.S, []
        L = dict(C.brain_checks("c_accent"))
        model = (S.project.load("project.json", default={}).get("model") if S.project else None) or ""
        beats = {b["role"]: b for b in (self.story or {}).get("beats", []) if b.get("role")}
        role_gfx = {"greeting": {"name-tag", "handle-oftv-mention", "title-behind-person"}, "fan_thanks": {"confetti-burst", "handle-oftv-mention", "gesture-trigger"},
                    "final": {"final-card", "handle-oftv-mention", "click-card-cursor"}}

        def beat_check(cid, role):
            if not self.story: return C.check_row(cid, L[cid], [], "", na="no 20_plan/story.json yet - beat accents are checked after eb-story + cutter (content of the role graphics is checked below)")
            b = beats.get(role)
            if not b: return C.check_row(cid, L[cid], [{"atom": "story", "problem": "no %s beat" % role, "rule": "mandatory beats", "fix": "missing_parts.md + graphic fallback (r77)", "route": "eb-story", "severity": "fail"}], "beats: %s" % list(beats))
            span = self.beat_span(b["id"])
            gs = [g for g in S.items if g.spec.get("beat") == b["id"] or (span and self.g_time(g) and span[0] <= self.g_time(g)[0] < span[1])]
            its = []
            if role in role_gfx and not [g for g in gs if g.recipe in role_gfx[role]]:
                its.append({"atom": b["id"], "problem": "%s beat has no accent graphic (%s)" % (role, sorted(role_gfx[role])), "rule": "mandatory beat accented", "fix": "add one, anchored inside the beat", "route": "eb-motion", "severity": "fail"})
            for g in gs:
                if span and self.g_time(g) and not (span[0] <= self.g_time(g)[0] < span[1]):
                    its.append(item(g, "anchored outside its beat %s" % b["id"], "accent inside the beat", "anchor to a word of the beat"))
            return C.check_row(cid, L[cid], escalate(its, self.look), "beat %s span %s, graphics %s" % (b["id"], span, [g.id for g in gs]))

        # teaser (form from the EDL)
        if self.story and self.edl and "teaser" in beats:
            cl = [c for c in self.edl["clips"] if c.get("beat") == beats["teaser"]["id"] and c.get("track", "A") == "A"]
            tlc = {c["id"]: c for c in (self.tl or {}).get("clips", [])}
            d = [tlc[c["id"]]["tl_e"] - tlc[c["id"]]["tl_s"] for c in cl if c["id"] in tlc]
            its = []
            if not (7 <= len(d) <= 15): its.append({"atom": beats["teaser"]["id"], "problem": "teaser has %d shots" % len(d), "rule": "rs8 / k_ref_15 (7-15)", "fix": "7-15 shots", "route": "cutter", "severity": "fail"})
            long_ = [round(x, 2) for x in d if x > 1.0 + 0.05 or x < 0.5 - 0.05]
            if long_: its.append({"atom": beats["teaser"]["id"], "problem": "teaser shots outside 0.5-1 s: %s" % long_, "rule": "rs8", "fix": "trim to 0.5-1 s", "route": "cutter", "severity": "fail"})
            r0 = C.check_row("k_accent_0", L["k_accent_0"], its, "teaser shots %s" % [round(x, 2) for x in d])
            rows += [r0, dict(r0, id="k_ref_15", label=L["k_ref_15"])]
        else:
            na = "no story.json / edl.json - teaser form is measured from the EDL after the cutter"
            rows += [C.check_row("k_accent_0", L["k_accent_0"], [], "", na=na), C.check_row("k_ref_15", L["k_ref_15"], [], "", na=na)]
        rows.append(beat_check("k_accent_1", "greeting"))
        # hearts
        ith, evh = [], []
        hearts = [g for g in S.items if g.recipe == "confetti-burst"]
        for g in hearts:
            pf = (self.M.get(g.id) or {}).get("plate_fit") or {}
            fr = pf.get("face", [])
            cover = max([f.get("face_cover", 0) for f in fr] or [0]); around = [f["around_share"] for f in fr if "around_share" in f]
            n = int((g.spec.get("data") or {}).get("count", 0))
            if cover > 0.005: ith.append(item(g, "hearts cover her face up to %.1f%% of the face box" % (100 * cover), "k_accent_2 (never on her face)", "spawn hearts outside the padded face box; keep the matte"))
            if around and np.median(around) < 0.5: ith.append(item(g, "only %.0f%% of hearts within 1.6x her body width (scattered, not around her)" % (100 * np.median(around)), "k_accent_2 (DUCK: many, around her)", "emit from her sides/hands", sev="fail"))
            if n and n < 12: ith.append(item(g, "%d hearts (DUCK: many; Durniev burst 12-20)" % n, "k_accent_2", "12-20 hearts", sev="warn"))
            if self.ans(g.id, "in_space") is False: ith.append(item(g, "looking agent: hearts stuck on top - " + self.reason(g.id, "in_space"), "k_accent_2 / r80", self.look["items"][g.id].get("fix", "")))
            evh.append("%s face_cover_max=%.4f around_median=%s count=%d frames=%d" % (g.id, cover, round(float(np.median(around)), 2) if around else None, n, len(fr)))
        rows.append(C.check_row("k_accent_2", L["k_accent_2"], escalate(ith, self.look), "; ".join(evh), na=None if hearts else "no hearts graphic in the checked set"))
        # final
        fin = beat_check("k_accent_3", "final")
        itf, evf = list(fin.get("items", [])), [fin.get("evidence", "")]
        for g in [g for g in S.items if g.recipe in ("final-card", "handle-oftv-mention", "click-card-cursor")]:
            alltext = " ".join(t for _, t in g.texts()).lower()
            if g.recipe == "final-card" and "onlyfans" not in alltext:
                itf.append(item(g, "final card without the OnlyFans mention", "mandatory final with OnlyFans", "add 'find me on OnlyFans' + handle"))
            if model and model.lower() not in alltext and "@" not in alltext:
                itf.append(item(g, "no name/handle of %s on the final card" % model, "r75", "her name or handle on the card"))
            for b in BAN_TEXT:
                if b in alltext: itf.append(item(g, "retention bait text '%s'" % b, "RECIPES conflicts (no subscribe / next episode)", "remove"))
            pl = ((self.M.get(g.id) or {}).get("plate_fit") or {}).get("plate_luma")
            if pl is not None and pl < 0.06: itf.append(item(g, "final card over a black frame (plate luma %.2f)" % pl, "rs4 (lands on a live shot)", "put it over the last live shot"))
            handle = re.findall(r"@\w+", alltext)
            for c in ((self.M.get(g.id) or {}).get("hold") or {}).get("contrast", []):
                if "onlyfans" in c["text"].lower().replace(" ", "") and c["ratio"] < WCAG_MIN:
                    itf.append(item(g, "the mandatory OnlyFans mention is the least visible line (contrast %.1f:1)" % c["ratio"], "mandatory final accented",
                                    "make the OnlyFans line the hero: biggest, text colour + accent icon, >= 3:1"))
            if "@sakura" in alltext or "@handle" in alltext:
                itf.append(item(g, "handle looks like a placeholder (%s)" % handle, "r75 / c_text", "use her real OnlyFans handle from project.json", sev="doubt"))
            evf.append("%s text=%r handle=%s plate_luma=%s" % (g.id, alltext[:90], handle, pl))
        fin_res = "FAIL" if [i for i in itf if i.get("severity") == "fail"] else ("NA" if fin["result"] == "NA" and len(evf) == 1 else "PASS")
        rows.append({"id": "k_accent_3", "label": L["k_accent_3"], "result": fin_res, "evidence": "; ".join(e for e in evf if e) or fin.get("evidence"), "items": escalate(itf, self.look)})
        # genre-dependent / story-dependent extras
        stunt = self.genre in ("g_extreme", "g_sport", "g_adventure")
        for k in ("k_ref_16", "k_ref_19"):
            rows.append(C.check_row(k, L[k], [], "", na="genre %s has no stunt peak" % self.genre) if not stunt else
                        C.check_row(k, L[k], [], "", na="stunt peak needs story.json beat 'peak' + EDL (not built yet)"))
        if self.story:
            # round 2: a recap beat (story flag recap: true) re-uses shots of earlier sections - not a main scene (brain b_sections
            # "Основні сцени відео"), so it is not a section change and gets no chapter marker
            secs = [b for b in self.story["beats"] if b.get("role") == "section" and not b.get("recap")]
            mk = [g for g in S.items if PURPOSE.get(g.recipe) == "section"]
            its = []
            if len(mk) != len(secs): its.append({"atom": "gfx", "problem": "%d section markers for %d sections" % (len(mk), len(secs)), "rule": "rs15", "fix": "one marker per section change", "route": "eb-motion", "severity": "fail"})
            if len({g.recipe for g in mk}) > 1: its.append({"atom": "gfx", "problem": "section markers use %s" % sorted({g.recipe for g in mk}), "rule": "rs15", "fix": "one device", "route": "eb-motion", "severity": "fail"})
            rows.append(C.check_row("k_ref_17", L["k_ref_17"], its, "sections %d, markers %s" % (len(secs), [g.id for g in mk])))
        else:
            mk = [g for g in S.items if PURPOSE.get(g.recipe) == "section"]
            rows.append(C.check_row("k_ref_17", L["k_ref_17"], [], "", na="no story.json (section count unknown); section devices in set: %s" % sorted({g.recipe for g in mk})))
        rows.append(C.check_row("k_ref_18", L["k_ref_18"], [], "", na="needs shots.json people.friend + speaker in words.json; MANUAL: for every other adult who speaks, look for a name graphic 2-3 s at first appearance"))
        return C.write_check(S.out, "c_accent", S.checked_label(), rows)

    # ------------------------------------------------------------ c_fresh, per graphic (look questionnaire + automatic evidence)
    def c_fresh_gfx(self):
        S, rows = self.S, []
        L = dict(C.brain_checks("c_fresh"))
        keys = {"k_fresh_x1": "designed", "k_fresh_x2": "in_space", "k_fresh_x0": "modern", "k_fresh_x4": "consistent"}
        auto_space = {}
        for g in S.items:
            pf = (self.M.get(g.id) or {}).get("plate_fit") or {}
            cam, gr = pf.get("camera") or {}, pf.get("grain") or {}
            notes = []
            if cam and not cam.get("tracked") and cam.get("px_per_s", 0) > 30 and g.spec.get("layer", "over") == "over":
                notes.append("camera moves %.0f px/s under an untracked graphic (drift %s px/s)" % (cam["px_per_s"], cam.get("graphic_drift_px_s")))
            if gr.get("plate_sigma") and gr.get("graphic_sigma") is not None and gr["plate_sigma"] >= 1.0 and gr["graphic_sigma"] < 0.4 * gr["plate_sigma"]:
                notes.append("no grain on the graphic (sigma %.2f vs plate %.2f)" % (gr["graphic_sigma"], gr["plate_sigma"]))
            auto_space[g.id] = notes
        missing = [g.id for g in S.items if not ((self.look.get("items") or {}).get(g.id) or {}).get("answers") or
                   any(v is None for v in self.look["items"][g.id]["answers"].values())]
        for k, q in keys.items():
            its, ev = [], []
            for g in S.items:
                a_ = self.ans(g.id, q); fx = ((self.look.get("items") or {}).get(g.id) or {}).get("fix", "")
                if a_ is False:
                    rule = {"designed": "k_fresh_x1 / l_expensive (template)", "in_space": "r80 (stuck on top)", "modern": "r79", "consistent": "G1"}[q]
                    its.append(item(g, "%s: %s" % (q, self.reason(g.id, q)), rule, fx))
                if q == "in_space" and auto_space.get(g.id):
                    its.append(item(g, "; ".join(auto_space[g.id]), "r80 evidence (measured)", fx or "track the plate / add grain + light wrap / put it behind her", sev="doubt"))
                ev.append("%s %s=%s" % (g.id, q, a_))
            rows.append(C.check_row(k, L[k], escalate(its, self.look), "; ".join(ev),
                                    na=("looking agent has not answered for %s - fill 40_checks/gfx_look/look.json (strips.py)" % missing) if missing else None))
        # k_fresh_3 graphics not raw = designed and in space and readable; k_fresh_2 $500 = all graphics pass; k_fresh_4 vs reference
        raw, dur = [], []
        for g in S.items:
            an = ((self.look.get("items") or {}).get(g.id) or {}).get("answers") or {}
            if an.get("designed") is False or an.get("in_space") is False or an.get("readable_480p") is False or an.get("motion_ok") is False:
                raw.append(item(g, "raw graphic: " + "; ".join("%s=no (%s)" % (q, self.reason(g.id, q)) for q in ("designed", "in_space", "readable_480p", "motion_ok") if an.get(q) is False),
                                "k_fresh_3 (DUCK: inner voice looks raw)", ((self.look.get("items") or {}).get(g.id) or {}).get("fix", "")))
            if an.get("durniev") is True:
                dur.append(item(g, "Durniev would do it better: " + self.reason(g.id, "durniev"), "k_fresh_4 / g_durnev", ((self.look.get("items") or {}).get(g.id) or {}).get("fix", ""), sev="fail"))
        na = ("looking agent answers missing for %s" % missing) if missing else None
        rows.append(C.check_row("k_fresh_3", L["k_fresh_3"], escalate(raw, self.look), "%d of %d graphics raw" % (len(raw), len(S.items)), na=na))
        rows.append(C.check_row("k_fresh_4", L["k_fresh_4"], escalate(dur, self.look), "%d of %d below the Durniev bar" % (len({i['atom'] for i in dur}), len(S.items)), na=na))
        bad = {i["atom"] for i in raw + dur}
        rows.append(C.check_row("k_fresh_2", L["k_fresh_2"], [dict(item(next(g for g in S.items if g.id == a), "graphic below the $500 bar", "l_expensive", "see k_fresh_3 / k_fresh_4 items"), severity="fail") for a in sorted(bad)],
                                "%d of %d graphics at the bar" % (len(S.items) - len(bad), len(S.items)), na=na))
        return C.write_check(S.out, "c_fresh", S.checked_label(), rows, piece="gfx")


def main():
    ap = C.add_common_args(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    ap.add_argument("--critic", help="only this critic (c_stylec|c_motion|c_accent|c_fresh_gfx)")
    a = ap.parse_args()
    S = C.GfxSet(a); R = Run(S)
    for name in ("c_motion", "c_stylec", "c_accent", "c_fresh_gfx"):
        if a.critic and a.critic != name: continue
        v, p = getattr(R, name)()
        d = json.load(open(p))
        print("%-12s %s  %s" % (name, v, p))
        for k in d["checks"]:
            n = len([i for i in k.get("items", []) if i.get("severity") == "fail"])
            print("   %-12s %-4s fails=%d  %s" % (k["id"], k["result"], n, (k["evidence"] or "")[:110]))


if __name__ == "__main__":
    main()
