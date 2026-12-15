#!/usr/bin/env python3
"""edl_tools.py <project> <command> [args]   - every change to 20_plan/edl.json goes through here (validated, history kept)

  show                                   table: id, track, beat, raw file, words, timeline in/out (ebio.timeline), text
  validate                               hard errors exit 2 (child shot, word outside file, speed on speech, ...); warnings printed
  add  --after C003|START --f F84 (--w-in W --w-out W | --s 1.0 --e 3.0) [--beat S01] [--shot R0001] [--pad-in .2 --pad-out .2]
  trim C003 [--in +1] [--out -1]         move the word bounds by N words inside the same raw file (+ = later)
  swap C011 --f F42 [--shot R0063] [--s 1.0 --e 4.0]      new picture source (B clips: new f/s/e; A clips: new take/shot)
  move C005 --after C002|START                reorder A clips
  cover C003 --at W01436 (--dur 3.0 | --to W01439) --f F30 --s 2.0 [--shot R0045] [--keep-audio]   B-roll over a span
  retire C011                            removes the clip from the cut; id kept in edl["retired"] (never reused)
  punch C002 [--scale 1.2] [--cx .5 --cy .4]   static reframe of an A clip (cx,cy auto = her face on the proxy); --scale 1 removes
  set C004 key=value [key=value ...]     plain fields (transition_in, transition_why, note, vertical, speed, ramp=json, audio_from=json)
  hide-jumps [--dry]                     punch-cut every visible jump cut in talk + break static talk runs > 12 s
  fix-static [--dry] [--first broll|punch]   break every same-framing talk stretch > 12 s by itself: B-roll matched to her words
                                         (shots.json, child spans excluded) or a static punch 1.25 at a phrase boundary, alternating
  lock | unlock | diff [--against FILE]  lock writes edl.lock + snapshot; diff = what changed vs locked snapshot + what it invalidates
  snapshot NAME                          save a named copy (for diff --against)
"""
import sys, os, json, copy, datetime, hashlib, argparse
from cutlib import *  # noqa

HARD, WARN = [], []


def load(P): return P.load("20_plan/edl.json")


def clips(edl, track=None): return [c for c in edl["clips"] if track is None or c.get("track", "A") == track]


def get(edl, cid):
    for c in edl["clips"]:
        if c["id"] == cid: return c
    raise SystemExit("no clip " + cid)


def all_ids(edl): return [c["id"] for c in edl["clips"]] + [c["id"] for c in edl.get("retired", [])]


def validate(P, edl):
    HARD.clear(); WARN.clear()
    W = P.words(); S = sources(P); SH = shots(P); byf = words_by_file(W)
    ph = {p["id"]: p for p in P.load("10_analysis/words.json")["phrases"]}
    wph = {w: p for p in ph.values() for w in p["w"]}
    ids = all_ids(edl)
    if len(ids) != len(set(ids)): HARD.append("duplicate clip ids")
    A = clips(edl, "A"); Aid = {c["id"]: c for c in A}
    for x, y in zip(A, A[1:]):   # CONTRACTS v2: consecutive clips of one raw file never repeat a source frame (frame-quantised ranges)
        if x.get("f") == y.get("f"):
            try:
                xs, xe = P.clip_raw_range(x, W); ys, ye = P.clip_raw_range(y, W)
                if xe > ys + 1e-6 and ye > xs: HARD.append("%s|%s: overlap %.1f ms of raw %s (same frames twice) -> cut_refine or trim" % (x["id"], y["id"], (xe - ys) * 1000, x["f"]))
            except Exception: pass
    for c in edl["clips"]:
        i = c["id"]; f = S.get(c.get("f"))
        if not f: HARD.append("%s: unknown raw file %s" % (i, c.get("f"))); continue
        sh = SH.get(c.get("shot")) if c.get("shot") else None
        if sh:
            if sh["f"] != c["f"]: HARD.append("%s: shot %s is in %s, clip uses %s" % (i, sh["id"], sh["f"], c["f"]))
            if sh["people"].get("child") or sh["people"].get("child_like"): HARD.append("%s: shot %s has a child -> drop (r1, no blur)" % (i, sh["id"]))
            elif not sh.get("usable", True): WARN.append("%s: shot %s marked unusable (%s)" % (i, sh["id"], sh.get("drop_reason")))
        if f.get("vertical") and not f.get("rotation_tag_wrong") and not c.get("vertical"):
            HARD.append("%s: vertical source needs \"vertical\": vt_frame|vt_outpaint|vt_multi|vt_crop (r40/r119)" % i)
        rs, re_ = P.clip_raw_range(c, W, exact=True) if c.get("track", "A") == "A" or c.get("w_in") else (c.get("s"), c.get("e"))
        if rs is None or re_ is None: HARD.append("%s: no range" % i); continue
        if rs < 0 or re_ > f["dur"] + 0.05 or re_ <= rs: HARD.append("%s: raw range %.3f-%.3f outside %s (dur %.2f)" % (i, rs, re_, c["f"], f["dur"]))
        if c.get("w_in"):
            for k in ("w_in", "w_out"):
                if c[k] not in W or W[c[k]]["f"] != c["f"]: HARD.append("%s: %s %s not a word of %s" % (i, k, c.get(k), c["f"]))
            if c["w_in"] in W and c["w_out"] in W and W[c["w_in"]]["s"] > W[c["w_out"]]["s"]: HARD.append("%s: w_in after w_out" % i)
            inside = [w for w in byf.get(c["f"], []) if c["w_in"] <= w["id"] <= c["w_out"]]
            for w in inside:
                p = wph.get(w["id"])
                if p and (p.get("drop") or "foreign" in (p.get("flags") or []) or "foreign" in w.get("flags", [])):
                    WARN.append("%s: contains phrase %s flagged %s (foreign/drop - check r120/voice)" % (i, p["id"], p.get("flags")))
                    break
        sp = c.get("speed", 1.0) or 1.0
        if (sp != 1.0 or c.get("ramp")) and c.get("track", "A") == "A":
            a, b = P.clip_raw_range(c, W, exact=True)
            if c.get("w_in") or any(w["s"] < b and w["e"] > a for w in byf.get(c["f"], []) if "foreign" not in w.get("flags", [])):
                HARD.append("%s: speed/ramp on a clip with speech (r95: never speed up her voice)" % i)
        if c.get("audio_from"):
            if sh and sh.get("lips_visible"): HARD.append("%s: voice from another take while lips are visible (r39/r100) -> cover the seam" % i)
        if c.get("track", "A") != "A":
            o = c.get("over") or {}
            base = Aid.get(o.get("clip"))
            if not base: HARD.append("%s: over.clip %s is not an A clip" % (i, o.get("clip"))); continue
            if o.get("at_word"):
                if o["at_word"] not in W or W[o["at_word"]]["f"] != base["f"] or (base.get("w_in") and not (base["w_in"] <= o["at_word"] <= base["w_out"])):
                    HARD.append("%s: at_word %s not inside %s" % (i, o.get("at_word"), base["id"]))
            if c.get("s") is not None and c.get("e") is not None and o.get("dur", 0) * sp > (c["e"] - c["s"]) + 0.02:
                HARD.append("%s: over.dur %.2f longer than source range %.2f" % (i, o["dur"], c["e"] - c["s"]))
            if c.get("keep_audio") is None: pass
    # same raw audio twice (overlapping ranges of one file in two A clips)
    for x in range(len(A)):
        for y in range(x + 1, len(A)):
            a, b = A[x], A[y]
            if a["f"] != b["f"]: continue
            ra, rb = P.clip_raw_range(a, W, exact=True), P.clip_raw_range(b, W, exact=True)
            ov = min(ra[1], rb[1]) - max(ra[0], rb[0])
            if ov > 0.04: WARN.append("%s/%s: same raw audio played twice (%.0f ms overlap in %s)" % (a["id"], b["id"], ov * 1000, a["f"]))
    # e2e 2026-11-22: B clips that overlap each other / run past their A clip (word anchors move after cut_refine)
    try:
        rows = [r for r in P.timeline(write=False)["clips"] if r.get("track") == "B"]
        rows.sort(key=lambda r: r["tl_f"])
        for x, y in zip(rows, rows[1:]):
            if x["tl_f"] + x["n"] > y["tl_f"]: WARN.append("%s|%s: B clips overlap %d frames on the timeline -> shorten %s" % (x["id"], y["id"], x["tl_f"] + x["n"] - y["tl_f"], x["id"]))
        arow = {r["id"]: r for r in P.timeline(write=False)["clips"] if r.get("track", "A") == "A"}
        for r in rows:
            a = arow.get(r.get("over"))
            if a and r["tl_f"] + r["n"] > a["tl_f"] + a["n"]: WARN.append("%s: B clip runs %d frames past the end of %s (covers the next clip)" % (r["id"], r["tl_f"] + r["n"] - a["tl_f"] - a["n"], a["id"]))
    except Exception as ex: WARN.append("B overlap check skipped: %s" % ex)
    return HARD, WARN


def history(P, edl, why):
    p = cache(P, "history", datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    jsave(p, {"why": why, "edl": edl})


def save(P, edl, why, force=False):
    if P.edl_locked_ok(): raise SystemExit("edl is LOCKED - run `edl_tools.py <p> unlock` first, then lock again")
    h, w = validate(P, edl)
    for x in w: print("WARN ", x)
    # e2e 2026-11-22: refuse only errors this change ADDS - otherwise an EDL that already has an error (e.g. a child clip)
    # can never be repaired (retire/cut_refine refused because of the very error they remove). Lock still refuses any error.
    try: old_h = set(validate(P, load(P))[0])
    except Exception: old_h = set()
    for x in h:
        if x in old_h: print("ERROR (already there, not blocking this edit)", x)
    h = [x for x in h if x not in old_h]
    if h and not force:
        for x in h: print("ERROR", x)
        raise SystemExit(2)
    history(P, load(P), "before: " + why)
    P.save("20_plan/edl.json", edl, schema="edl/1", made_by=MADE_BY); print("saved:", why)


def show(P, edl):
    W = P.words(); tl = P.timeline(write=False); pos = {c["id"]: c for c in tl["clips"]}
    print("%-5s %-2s %-4s %-4s %-14s %8s %8s %6s  %s" % ("id", "tr", "beat", "f", "words", "tl_in", "tl_out", "dur", "text / note"))
    for c in edl["clips"]:
        t = pos.get(c["id"], {}); txt = ""
        if c.get("w_in"):
            txt = " ".join(w["t"] for w in sorted(W.values(), key=lambda w: w["s"]) if w["f"] == c["f"] and c["w_in"] <= w["id"] <= c["w_out"])
        extra = (" punch=%.2f" % c["punch"]["scale"]) if c.get("punch") else ""
        if c.get("over"): extra += " over %s@%s" % (c["over"]["clip"], c["over"].get("at_word"))
        print("%-5s %-2s %-4s %-4s %-14s %8.3f %8.3f %6.2f  %s%s %s" % (c["id"], c.get("track", "A"), c.get("beat", ""), c["f"],
              ("%s-%s" % (c["w_in"][-5:], c["w_out"][-5:])) if c.get("w_in") else "s/e", t.get("tl_s", -1), t.get("tl_e", -1),
              t.get("tl_e", 0) - t.get("tl_s", 0), txt[:60], extra, c.get("note", "")[:40]))
    print("total %.2f s, %d cuts" % (tl["dur"], len(tl["cuts"])))


def shift_word(P, c, key, n):
    W = P.words(); ws = words_by_file(W)[c["f"]]; ids = [w["id"] for w in ws]
    i = ids.index(c[key]) + n
    if not 0 <= i < len(ids): raise SystemExit("cannot move %s by %d" % (key, n))
    c[key] = ids[i]; c.pop("refined", None)


def face_center(P, c):
    """Centre of her face on the 1080p proxy at the clip middle (Apple Vision) -> (cx, cy) normalised; None if no face."""
    import cv2
    S = sources(P); f = S[c["f"]]; W = P.words(); a, b = P.clip_raw_range(c, W)
    px = P.path(f.get("proxy") or "50_build/cache/proxy/%s.mp4" % c["f"])
    cap = cv2.VideoCapture(px); cap.set(cv2.CAP_PROP_POS_MSEC, (a + b) / 2 * 1000); ok, img = cap.read(); cap.release()
    if not ok: return None
    sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
    import ebvision as vision   # shared Apple Vision helper (CONTRACTS v2; origin eb-screen-critics/vision.py) - faces (opencv 5 in the venv ships no Haar files)
    fs = vision.detect(img, ocr=False, faces=True, people=False, hands=False, salient=False).get("faces", [])
    if not fs: return None
    x0, y0, x1, y1 = max(fs, key=lambda r: (r["b"][2] - r["b"][0]) * (r["b"][3] - r["b"][1]))["b"]
    H, Wd = img.shape[:2]; x, y, w, h = x0, y0, x1 - x0, y1 - y0
    return ((x + w / 2) / Wd, (y + h * 0.9) / H)   # a bit below the eyes so the chin/shoulders stay in


def set_punch(P, c, scale, cx=None, cy=None):
    if scale <= 1.0001: c.pop("punch", None); return
    if cx is None:
        fc = face_center(P, c); cx, cy = fc if fc else (0.5, 0.42)
    half = 0.5 / scale
    cx = min(max(cx, half), 1 - half); cy = min(max(cy, half), 1 - half)
    c["punch"] = {"scale": round(scale, 3), "cx": round(cx, 3), "cy": round(cy, 3)}


def talk_with_model(P, c):
    sh = shots(P).get(c.get("shot")) if c.get("shot") else None
    if sh: return sh["people"].get("model") and sh.get("kind") in ("talk", "walk_talk")
    S = shots(P); W = P.words(); a, b = P.clip_raw_range(c, W)
    for s in S.values():
        if s["f"] == c["f"] and s["s"] < b and s["e"] > a and s["people"].get("model") and s.get("kind") in ("talk", "walk_talk"): return True
    return False


def covered(tl, t, B):
    return any(b["tl_s"] <= t - 0.1 and b["tl_e"] >= t + 0.1 for b in B)


def hide_jumps(P, edl, dry=False):
    """Visible jump = consecutive A clips, same raw file, time removed between them, model talking, cut not under B-roll.
    Fix = punch-cut (alternate 1.0 <-> PUNCH). Static runs > STATIC_TALK_MAX get a punch at the phrase boundary nearest 8-10 s."""
    W = P.words(); fo, src = P._fps_info(); tl = P.timeline(write=False)
    pos = {c["id"]: c for c in tl["clips"]}; B = [c for c in tl["clips"] if c["track"] != "A"]
    A = [c for c in clips(edl, "A")]; acts = []
    for x, y in zip(A, A[1:]):
        if x["f"] != y["f"] or not (talk_with_model(P, x) and talk_with_model(P, y)): continue
        gap = pos[y["id"]]["raw"][0] - pos[x["id"]]["raw"][1]
        tol = 1.5 / (src.get(x["f"]) or 30)
        if abs(gap) <= tol: continue                      # continuous picture: not a jump
        if covered(tl, pos[x["id"]]["tl_e"], B): continue
        sx = (x.get("punch") or {}).get("scale", 1.0); sy = (y.get("punch") or {}).get("scale", 1.0)
        if max(sx, sy) / min(sx, sy) >= 1.15 - 1e-3: continue   # already a punch-cut (c_seam PUNCH_MIN: >= 15 % hides a jump)
        acts.append((y["id"], 1.0 if sx > 1.0001 else PUNCH, "jump %s|%s (%.2f s removed)" % (x["id"], y["id"], gap)))
        if not dry: set_punch(P, y, 1.0 if sx > 1.0001 else PUNCH)
    # continuous clips share the scale of the clip they continue (a scale change inside continuous picture = the jump itself)
    for x, y in zip(A, A[1:]):
        if x["f"] == y["f"] and abs(pos[y["id"]]["raw"][0] - pos[x["id"]]["raw"][1]) <= 1.5 / (src.get(x["f"]) or 30):
            if y.get("framing_change"): continue   # deliberate punch-cut placed by fix-static at a phrase boundary - keep it
            if (x.get("punch") or {}).get("scale", 1.0) != (y.get("punch") or {}).get("scale", 1.0) and not covered(tl, pos[x["id"]]["tl_e"], B):
                acts.append((y["id"], (x.get("punch") or {}).get("scale", 1.0), "continuous with %s -> same framing" % x["id"]))
                if not dry:
                    if x.get("punch"): y["punch"] = dict(x["punch"])
                    else: y.pop("punch", None)
    # static runs
    tl = P.timeline(write=False) if not dry else tl
    run, start = [], None
    for c in A:
        r = pos[c["id"]]
        if not talk_with_model(P, c): run = []; continue
        if run:
            prev = run[-1]; same = prev["f"] == c["f"] and (prev.get("punch") or {}).get("scale", 1.0) == (c.get("punch") or {}).get("scale", 1.0)
            if not same or covered(tl, pos[prev["id"]]["tl_e"], B): run = []
        run.append(c)
        t0 = pos[run[0]["id"]]["tl_s"]; dur = r["tl_e"] - t0
        bs = [b for b in B if t0 < b["tl_s"] < r["tl_e"]]
        if bs: continue
        if dur > STATIC_TALK_MAX: acts.append((c["id"], None, "static talk %.1f s > %.0f s from %s: needs a punch at a phrase boundary or B-roll (agent decides)" % (dur, STATIC_TALK_MAX, run[0]["id"])))
    for a in acts: print("hide-jumps:", a[0], "scale=%s" % a[1] if a[1] else "", a[2])
    if not acts: print("hide-jumps: no visible jump cuts")
    return acts


# ---------------------------------------------------------------- fix-static (e2e 2026-11-22)
STOP = set("""a an the i i'm im me my you your we our it its is are was were be been to of in on at for and or but so this that these
those with as do did does have has had will would can could just very really so guys oh okay ok like know get got go going here there
what when where who how all some lot little something thing things one first video today welcome hi hello also of course""".split())
SYN = {"flew": "plane flight takeoff wing", "fly": "plane flight wing", "flight": "plane wing", "plane": "plane wing", "airport": "plane",
       "city": "street streets towers city", "streets": "street", "street": "street", "food": "knafeh shakshuka sweets pancakes breakfast table",
       "eat": "knafeh shakshuka pancakes breakfast", "sweet": "sweets baklava knafeh", "israel": "tel aviv jaffa", "aviv": "tel aviv",
       "tel": "tel aviv", "night": "night", "sea": "sea beach", "beach": "beach sea", "garden": "garden pond", "graffiti": "graffiti mural"}


def _tok(text):
    import re as _re
    return [t for t in _re.findall(r"[a-z']+", (text or "").lower()) if t not in STOP and len(t) > 2]


def child_spans(P):
    """[(f, s, e)] raw spans flagged by the child guard (40_checks/c_child__shots.json items) - never used, +-1 s margin."""
    d = P.load_check("c_child", "shots") or {}
    out = []
    for k in d.get("checks", []):
        for it in k.get("items", []):
            if str(it.get("atom", "")).startswith("F") and it.get("raw_t") is not None:
                out.append((it["atom"], float(it["raw_t"]) - 1.0, float(it.get("end") or it["raw_t"]) + 1.0))
    return out


def gfx_spans(P, tl):
    """[(tl_s, tl_e, id, full)] from 30_elements/gfx/G##/spec.json anchors (read-only)."""
    out, root = [], P.path("30_elements/gfx")
    pos = {c["id"]: c for c in tl["clips"]}
    for g in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        sp = os.path.join(root, g, "spec.json")
        if not os.path.exists(sp): continue
        d = json.load(open(sp, encoding="utf-8")); a = d.get("anchor") or {}; t = None
        if a.get("word") and a["word"] in tl["words"]: t = P.word_tl(a["word"], tl=tl)
        elif a.get("clip") in pos: t = pos[a["clip"]]["tl_s"]
        if t is None: continue
        t += float(a.get("offset") or 0)
        full = d.get("layer") == "full" or bool(d.get("fullscreen")) or (d.get("pos") or {}).get("zone") == "full"
        out.append((t, t + float(d.get("dur") or 0), g, full))
    return out


def mem_project(P, edl):
    """A Project view whose 20_plan/edl.json is the in-memory edl (fix-static plans several edits before one save)."""
    P2 = ebio.Project(P.root); orig = P2.load
    P2.load = lambda rel, default=None: copy.deepcopy(edl) if os.path.normpath(rel) == "20_plan/edl.json" else orig(rel, default)
    return P2


def static_runs(P, edl):
    """Maker-side measure of same-framing talk stretches (the critic c_seam k_cut_static measures on its own).
    A run = consecutive visible A pieces of one raw file with speech, scale ratio < 1.25, no B-roll, no full-screen graphic."""
    P = mem_project(P, edl)
    tl = P.timeline(write=False); ec = {c["id"]: c for c in edl["clips"]}
    A = [c for c in tl["clips"] if c["track"] == "A"]; B = [c for c in tl["clips"] if c["track"] != "A"]
    gx = gfx_spans(P, tl); cutp = {0.0, tl["dur"]} | {x for c in tl["clips"] for x in (c["tl_s"], c["tl_e"])} | {x for a, b, _, f in gx if f for x in (a, b)}
    bounds = sorted(cutp); runs, run = [], None
    for a, b in zip(bounds, bounds[1:]):
        if b - a < 1e-4: continue
        m = (a + b) / 2
        top = [c for c in B if c["tl_s"] <= m < c["tl_e"]]
        base = [c for c in A if c["tl_s"] <= m < c["tl_e"]]
        full = any(x <= m < y for x, y, _, f in gx if f)
        c = ec[base[0]["id"]] if base else None
        talk = c is not None and not top and not full and bool(c.get("w_in")) and talk_with_model(P, c)
        sc = ((c or {}).get("punch") or {}).get("scale", 1.0) or 1.0
        if talk and run and run["f"] == c["f"] and abs(run["e"] - a) < 1e-3 and max(sc, run["sc"]) / min(sc, run["sc"]) < 1.24:
            run["e"] = b
            if c["id"] not in run["ids"]: run["ids"].append(c["id"])
        else:
            if run: runs.append(run)
            run = {"f": c["f"], "sc": sc, "s": a, "e": b, "ids": [c["id"]]} if talk else None
    if run: runs.append(run)
    return runs, tl, gx


def broll_candidates(P, edl, run, tl, gx):
    """(score, shot, anchor word, tl time, dur) - usable cutaway shots whose desc/place share words with what she says in the run."""
    P = mem_project(P, edl); W = P.words(); SH = shots(P); S = sources(P); kids = child_spans(P)
    used = {c.get("shot") for c in edl["clips"]}
    pos = {c["id"]: c for c in tl["clips"]}; ec = {c["id"]: c for c in edl["clips"]}
    out = []
    for cid in run["ids"]:
        r = pos[cid]
        for w in P.clip_words(cid, tl=tl, W=W):
            t = w["tl"][0]
            if not (run["s"] + 2.0 <= t <= run["e"] - 1.0): continue
            keys = set(_tok(w.get("fix") or w["t"]))
            for k in list(keys): keys |= set(SYN.get(k, "").split())
            if not keys: continue
            # whole frames; a tail of the A clip shorter than 0.5 s after the cutaway would flash (k_seam_3/4) -> end on the cut
            fo = float(tl.get("fps") or 60); fb = int(round(t * fo)); fa = int(round(r["tl_e"] * fo))
            nb = int(round(BROLL_DUR * fo))
            if fa - (fb + nb) < int(0.5 * fo): nb = fa - fb
            if nb > int(3.5 * fo): nb = int(BROLL_DUR * fo)
            dur = round(nb / fo, 3); t = fb / fo
            if dur < 1.5 or fb + nb > fa: continue
            if any(a < t + dur and b > t for a, b, _, _ in gx): continue          # never cover a graphic placed on her
            left, right = t - run["s"], run["e"] - (t + dur)
            if left > STATIC_TALK_MAX or right > STATIC_TALK_MAX: continue
            for sh in SH.values():
                if sh["id"] in used or sh.get("kind") not in ("broll", "detail", "wide") or not sh.get("usable", True): continue
                pp = sh.get("people") or {}
                if pp.get("child") or pp.get("child_like") or pp.get("stranger_faces_clear") or sh.get("brands") or sh.get("private"): continue
                if S.get(sh["f"], {}).get("vertical") and not S[sh["f"]].get("rotation_tag_wrong"): continue
                if sh["e"] - sh["s"] < dur + 0.6: continue
                src = round(sh["s"] + 0.3, 3)
                if any(f == sh["f"] and a < src + dur and b > src for f, a, b in kids): continue
                hit = keys & set(_tok(sh.get("desc", "") + " " + str(sh.get("place", ""))))
                if not hit: continue
                score = len(hit) * 10 - abs(left - right) * 0.5
                out.append((round(score, 2), sh["id"], sh["f"], src, w["id"], cid, round(t, 3), dur, sorted(hit)))
    return sorted(out, reverse=True)


def split_clip(P, edl, c, wid):
    """Split A clip c before word wid (a phrase boundary: the pause between the two words is shared). Returns the new clip."""
    W = P.words(); ws = words_by_file(W)[c["f"]]; ids = [w["id"] for w in ws]
    i = ids.index(wid); prev = ws[i - 1]
    gap = max(0.0, W[wid]["s"] - prev["e"])
    nid = ebio.new_id("C", all_ids(edl))
    n = dict(copy.deepcopy(c), id=nid, w_in=wid, pad_in=round(max(0.0, gap / 2 - 0.002), 3), transition_in="tr_cut",
             note="split by fix-static at a phrase boundary", transition_why="")
    c["w_out"] = prev["id"]; c["pad_out"] = round(max(0.0, gap / 2 - 0.002), 3)
    for k in ("refined",): c.pop(k, None); n.pop(k, None)
    edl["clips"].insert(edl["clips"].index(c) + 1, n)
    for b in clips(edl, "B"):                        # B-roll anchored on words of the second half follows them
        o = b.get("over") or {}
        if o.get("clip") == c["id"] and o.get("at_word") and o["at_word"] >= wid: o["clip"] = nid
    return n


def punch_at(P, edl, run, tl):
    """Static punch-cut (r136; profile: no ANIMATED zoom on her words) at the clip boundary or phrase boundary nearest the run
    middle (>= 3 s from both ends). Scale toggles 1.0 <-> PUNCH for every clip from there to the end of the run."""
    Pm = mem_project(P, edl); W = P.words(); pos = {c["id"]: c for c in tl["clips"]}; mid = (run["s"] + run["e"]) / 2
    cands = [(abs(pos[i]["tl_s"] - mid), i, None) for i in run["ids"][1:] if run["s"] + 3 <= pos[i]["tl_s"] <= run["e"] - 3]
    ph = {w: p for p in P.load("10_analysis/words.json")["phrases"] for w in p["w"]}
    for i in run["ids"]:
        for w in Pm.clip_words(i, tl=tl, W=W):
            p = ph.get(w["id"])
            if p and p["w"][0] == w["id"] and w["id"] != get(edl, i).get("w_in") and run["s"] + 3 <= w["tl"][0] <= run["e"] - 3:
                cands.append((abs(w["tl"][0] - mid) + 0.5, i, w["id"]))   # splitting costs a little: prefer existing boundaries
    if not cands: return None
    _, cid, wid = min(cands)
    c = get(edl, cid)
    if wid: c = split_clip(P, edl, c, wid)
    # every clip from the boundary to the run end flips its OWN scale (1.0 <-> PUNCH), so earlier jump-hiding alternation
    # between those clips is kept and the boundary itself becomes a visible framing change
    after = run["ids"][run["ids"].index(cid):] if not wid else [c["id"]] + run["ids"][run["ids"].index(cid) + 1:]
    for i in after:
        x = get(edl, i); cur = (x.get("punch") or {}).get("scale", 1.0) or 1.0
        set_punch(P, x, 1.0 if cur > 1.1 else PUNCH); x["framing_change" if i == c["id"] else "framing_follow"] = "fix-static"
    return c["id"], (c.get("punch") or {}).get("scale", 1.0), wid


def fix_static(P, edl, dry=False, first="broll", max_iter=8):
    acts, method = [], first
    for _ in range(max_iter):
        runs, tl, gx = static_runs(P, edl)
        bad = [r for r in runs if r["e"] - r["s"] > STATIC_TALK_MAX]
        if not bad: break
        r = bad[0]; done = False
        for m in ([method, "punch" if method == "broll" else "broll"]):
            if m == "broll":
                cs = broll_candidates(P, edl, r, tl, gx)
                if cs:
                    sc, shid, f, src, wid, cid, t, dur, hit = cs[0]
                    nid = ebio.new_id("C", all_ids(edl))
                    edl["clips"].append({"id": nid, "beat": get(edl, cid).get("beat"), "track": "B", "f": f, "shot": shid, "s": src, "e": round(src + dur, 3),
                                         "speed": 1.0, "over": {"clip": cid, "at_word": wid, "dur": dur}, "transition_in": "tr_cut",
                                         "transition_why": "fix-static: cutaway on her word (%s)" % ", ".join(hit),
                                         "note": "fix-static: static %.1f s run %s-%.1f s" % (r["e"] - r["s"], round(r["s"], 1), r["e"])})
                    acts.append(("broll", nid, shid, wid, t, dur, hit)); done = True
            else:
                res = punch_at(P, edl, r, tl)
                if res: acts.append(("punch",) + res + (round(r["s"], 2), round(r["e"], 2))); done = True
            if done: method = "punch" if m == "broll" else "broll"; break
        if not done:
            acts.append(("unfixed", r["ids"], round(r["s"], 2), round(r["e"], 2))); break
    runs, _, _ = static_runs(P, edl)
    worst = max([x["e"] - x["s"] for x in runs] or [0])
    for a in acts: print("fix-static:", a)
    print("fix-static: longest same-framing talk stretch now %.1f s (limit %.0f s)" % (worst, STATIC_TALK_MAX))
    return acts, worst


def snapshot_path(P, name): return cache(P, "snapshots", name + ".json")


def diff(P, old, new):
    """What changed between two EDLs, and what downstream atoms it moves (no remake) or invalidates (remake)."""
    W = P.words()
    def tl_of(e):
        tmp = P.path(CACHE + "/_diff_edl.json"); orig = P.path("20_plan/edl.json")
        # compute timeline for an arbitrary edl without touching the real file
        saved = P.load("20_plan/edl.json"); P_ = ebio.Project(P.root)
        P_.load = lambda rel, default=None, _e=e, _l=P.load: copy.deepcopy(_e) if rel == "20_plan/edl.json" else _l(rel, default)
        return P_.timeline(write=False)
    to, tn = tl_of(old), tl_of(new)
    oc = {c["id"]: c for c in old["clips"]}; nc = {c["id"]: c for c in new["clips"]}
    po = {c["id"]: c for c in to["clips"]}; pn = {c["id"]: c for c in tn["clips"]}
    keys = ("f", "w_in", "w_out", "pad_in", "pad_out", "s", "e", "speed", "ramp", "punch", "over", "audio_from", "vertical", "transition_in")
    remade, moved, out = [], [], {"changed": [], "added": [], "removed": [], "moved_only": [], "remake": [], "words_moved": 0, "words_gone": [], "anchors": []}
    for i in nc:
        if i not in oc: out["added"].append(i); continue
        ch = [k for k in keys if oc[i].get(k) != nc[i].get(k)]
        if ch: out["changed"].append((i, ch))
        elif i in po and i in pn and (abs(po[i]["tl_s"] - pn[i]["tl_s"]) > 1e-4 or abs(po[i]["tl_e"] - pn[i]["tl_e"]) > 1e-4):
            out["moved_only"].append((i, round(pn[i]["tl_s"] - po[i]["tl_s"], 3)))
    out["removed"] = [i for i in oc if i not in nc]
    for i, ch in out["changed"]:
        c = nc[i]; r = []
        if set(ch) & {"f", "w_in", "w_out", "pad_in", "pad_out", "s", "e", "speed", "ramp", "audio_from"}:
            r += ["voice/%s.wav (sound)" % i if c.get("track", "A") == "A" else "-", "stab/T(%s) trf on new range (colorist)" % i, "blur tracks on new raw range (privacy, keyed by raw time: only new frames)"]
            if "f" in ch: r += ["color/K(%s) grade (new source)" % i, "look/L(%s)" % i]
        if "punch" in ch: r += ["gfx/subs safe-zone check on %s (screen critics)" % i]
        out["remake"].append((i, [x for x in r if x != "-"]))
    out["words_gone"] = sorted(set(to["words"]) - set(tn["words"]))
    out["words_moved"] = sum(1 for w in tn["words"] if w in to["words"] and abs(tn["words"][w][0] - to["words"][w][0]) > 1e-4)
    # downstream anchors
    if P.exists("30_elements/subs/subs.json"):
        for q in P.load("30_elements/subs/subs.json")["cues"]:
            if any(w in out["words_gone"] for w in q["w"]): out["anchors"].append(("subs", q["id"], "REMAKE: cue loses a word -> re-split (r12)"))
    for d in ("gfx", "vfx"):
        root = P.path("30_elements/" + d)
        for g in (sorted(os.listdir(root)) if os.path.isdir(root) else []):
            sp = os.path.join(root, g, "spec.json")
            if os.path.exists(sp):
                aw = (json.load(open(sp)).get("anchor") or {}).get("word")
                if aw in out["words_gone"]: out["anchors"].append((d, g, "REMAKE: anchor word cut -> re-anchor to a neighbour word (r12)"))
    return out, to, tn


def main():
    a = sys.argv[1:]
    if len(a) < 2: print(__doc__); return
    P = project([sys.argv[0], a[0]]); cmd = a[1]; rest = a[2:]
    edl = load(P)
    ap = argparse.ArgumentParser(prog=cmd)
    if cmd == "show": return show(P, edl)
    if cmd == "validate":
        h, w = validate(P, edl)
        for x in w: print("WARN ", x)
        for x in h: print("ERROR", x)
        print("OK" if not h else "%d errors" % len(h)); sys.exit(2 if h else 0)
    if cmd in ("lock", "unlock", "snapshot"):
        if cmd == "lock":
            h, _ = validate(P, edl)
            if h: print("\n".join(h)); raise SystemExit("cannot lock with errors")
            sha = P.lock_edl(); jsave(snapshot_path(P, "locked"), edl); jsave(snapshot_path(P, "locked_" + sha[:12]), edl); print("locked", sha[:12])
        elif cmd == "unlock":
            if P.exists("20_plan/edl.lock"): os.replace(P.path("20_plan/edl.lock"), P.path(CACHE + "/edl.lock.prev")); print("unlocked (previous lock kept in cache)")
        else: jsave(snapshot_path(P, rest[0]), edl); print("snapshot", rest[0])
        return
    if cmd == "diff":
        ap.add_argument("--against", default=None); o = ap.parse_args(rest)
        ref = jload(o.against) if o.against else jload(snapshot_path(P, "locked"))
        if ref is None: raise SystemExit("no locked snapshot; use --against FILE")
        if "edl" in ref and "clips" not in ref: ref = ref["edl"]
        d, to, tn = diff(P, ref, edl)
        print("duration %.3f -> %.3f s (%+.3f)" % (to["dur"], tn["dur"], tn["dur"] - to["dur"]))
        for k in ("added", "removed"): print("%-8s %s" % (k, d[k] or "-"))
        for i, ch in d["changed"]: print("CHANGED  %s fields %s" % (i, ch))
        for i, r in d["remake"]: print("  REMAKE %s: %s" % (i, "; ".join(r) or "nothing heavy"))
        print("MOVED, NOT RE-MADE (timeline shift only, follow their anchors automatically):")
        for i, dt in d["moved_only"]: print("  %s %+.3f s" % (i, dt))
        print("  words: %d moved, %d cut: %s" % (d["words_moved"], len(d["words_gone"]), d["words_gone"]))
        for x in d["anchors"]: print("  %s %s %s" % x)
        return
    if cmd == "add":
        for k in ("--after", "--f", "--w-in", "--w-out", "--beat", "--shot"): ap.add_argument(k, default=None)
        for k in ("--s", "--e", "--pad-in", "--pad-out"): ap.add_argument(k, type=float, default=None)
        o = ap.parse_args(rest); nid = ebio.new_id("C", all_ids(edl))
        c = {"id": nid, "beat": o.beat, "track": "A", "f": o.f, "shot": o.shot, "w_in": o.w_in, "w_out": o.w_out,
             "pad_in": o.pad_in if o.pad_in is not None else MARGIN_PREF, "pad_out": o.pad_out if o.pad_out is not None else MARGIN_PREF,
             "s": o.s, "e": o.e, "speed": 1.0, "over": None, "transition_in": "tr_cut", "note": ""}
        i = 0 if o.after == "START" else (edl["clips"].index(get(edl, o.after)) + 1 if o.after else len(clips(edl, "A")))   # e2e: --after START = first
        edl["clips"].insert(i, c); return save(P, edl, "add %s" % nid)
    cid = rest[0]; rest = rest[1:]; c = get(edl, cid)
    if cmd == "trim":
        ap.add_argument("--in", dest="din", type=int, default=0); ap.add_argument("--out", dest="dout", type=int, default=0); o = ap.parse_args(rest)
        if o.din: shift_word(P, c, "w_in", o.din)
        if o.dout: shift_word(P, c, "w_out", o.dout)
        return save(P, edl, "trim %s in%+d out%+d (run cut_refine.py --only %s next)" % (cid, o.din, o.dout, cid))
    if cmd == "swap":
        for k in ("--f", "--shot"): ap.add_argument(k, default=None)
        for k in ("--s", "--e"): ap.add_argument(k, type=float, default=None)
        o = ap.parse_args(rest)
        if o.f: c["f"] = o.f
        if o.shot: c["shot"] = o.shot
        if o.s is not None: c["s"] = o.s
        if o.e is not None: c["e"] = o.e
        return save(P, edl, "swap %s" % cid)
    if cmd == "move":
        ap.add_argument("--after", required=True); o = ap.parse_args(rest)
        edl["clips"].remove(c); edl["clips"].insert(0 if o.after == "START" else edl["clips"].index(get(edl, o.after)) + 1, c); return save(P, edl, "move %s after %s" % (cid, o.after))
    if cmd == "cover":
        for k in ("--at", "--to", "--f", "--shot", "--beat"): ap.add_argument(k, default=None)
        for k in ("--dur", "--s"): ap.add_argument(k, type=float, default=None)
        ap.add_argument("--keep-audio", action="store_true"); o = ap.parse_args(rest)
        W = P.words(); dur = o.dur if o.dur else round(W[o.to]["e"] - W[o.at]["s"], 3)
        nid = ebio.new_id("C", all_ids(edl))
        b = {"id": nid, "beat": o.beat or c.get("beat"), "track": "B", "f": o.f, "shot": o.shot, "s": o.s, "e": round(o.s + dur, 3), "speed": 1.0,
             "over": {"clip": cid, "at_word": o.at, "dur": dur}, "transition_in": "tr_cut", "note": ""}
        if o.keep_audio: b["keep_audio"] = True
        edl["clips"].append(b); return save(P, edl, "cover %s with %s" % (cid, nid))
    if cmd == "retire":
        edl["clips"].remove(c); edl.setdefault("retired", []).append(c)
        for b in clips(edl, "B"):
            if (b.get("over") or {}).get("clip") == cid: print("WARN %s was over %s - retire or move it too" % (b["id"], cid))
        return save(P, edl, "retire %s" % cid)
    if cmd == "punch":
        ap.add_argument("--scale", type=float, default=PUNCH); ap.add_argument("--cx", type=float); ap.add_argument("--cy", type=float); o = ap.parse_args(rest)
        set_punch(P, c, o.scale, o.cx, o.cy); return save(P, edl, "punch %s %s" % (cid, c.get("punch")))
    if cmd == "set":
        for kv in rest:
            k, v = kv.split("=", 1)
            try: v = json.loads(v)
            except Exception: pass
            c[k] = v
        return save(P, edl, "set %s %s" % (cid, rest))
    raise SystemExit("unknown command " + cmd)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "fix-static":
        P = project(sys.argv[:2]); e = load(P); dry = "--dry" in sys.argv
        first = sys.argv[sys.argv.index("--first") + 1] if "--first" in sys.argv else "broll"
        if P.edl_locked_ok() and not dry: raise SystemExit("edl is LOCKED - `edl_tools.py <p> unlock`, fix-static, cut critics, then `lock` again")
        acts, worst = fix_static(P, e, dry, first)
        if not dry and any(a[0] != "unfixed" for a in acts): save(P, e, "fix-static: %s" % "; ".join(str(a[:3]) for a in acts))
    elif len(sys.argv) > 2 and sys.argv[2] == "hide-jumps":
        P = project(sys.argv[:2]); e = load(P); dry = "--dry" in sys.argv
        acts = hide_jumps(P, e, dry)
        if not dry and any(x[1] is not None for x in acts): save(P, e, "hide-jumps")
    else:
        main()
