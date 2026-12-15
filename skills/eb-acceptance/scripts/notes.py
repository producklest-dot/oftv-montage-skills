#!/usr/bin/env python3
"""DUCK notes intake + closure (eb-acceptance). Owns <project>/40_checks/duck_notes.json (list, see CONTRACTS.md).

  notes.py add      <project> --text "2:51 «73» без валюти" [--tl 2:51] [--shot path.png]   one note from DUCK
  notes.py import-md <project> <notes.md> [--version v26]     numbered notes "N. 0:38 text" + "- N: clarification" lines
  notes.py list     <project> [--open]
  notes.py sweep    <project>      r127: per open note, is there a whole-video run of the owning critic newer than the note?
  notes.py attempt  <project> N05 --method "re-split cues by phrase" --result fail|ok [--why "..."]   r125 bookkeeping
  notes.py close    <project> N05 --old OLD.mp4 --new NEW.mp4 --did "що зроблено" [--tl-new 2:49]   r130 before/after
  notes.py set      <project> N05 [--check k_text_4] [--owner subber] [--status open] [--new-check k_..]  manual correction
  notes.py ask      <project>      one short clarification question per ambiguous note (r129), Ukrainian, for DUCK
"""
import argparse, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eblib  # noqa: E402
from eblib import ebio  # noqa: E402

REL = "40_checks/duck_notes.json"
MAX_ATTEMPTS = 3


def load(P): return P.load(REL, default=[]) if P.exists(REL) else []


def save(P, notes):
    P.save(REL, notes)  # list -> ebio writes atomically, no schema keys (contract: plain list)


KW = eblib.load_keywords(full=True)


def owner(B, k):
    return KW.get("owner_override", {}).get(k) or B.owner_of_check(k)


def build_note(P, B, nid, text, tl=None, tl_end=None, approx=False, shot=None, src=None, clarification=""):
    ranked = eblib.classify(text, B, KW["checks"], clarification)
    top = ranked[0] if ranked else None
    # a DUCK note often names 2-3 defects at once: the strongest is the primary check, the rest go to "also"
    also = [k for k, s, _ in ranked[1:4] if top and s >= 0.4 * top[1]]
    ambiguous = not top
    if clarification: text = text + "  [уточнення DUCK: " + clarification + "]"
    note = {"id": nid, "tl": tl, "tl_end": tl_end, "tl_approx": approx, "text": text, "screenshot": shot, "source": src,
            "added": eblib.now(), "atoms": [], "anchor": None,
            "check": top[0] if top else None, "check_label": B.N[top[0]]["label"] if top else None,
            "critic": B.critic_of_check(top[0]) if top else None, "also": also,
            "match": top[2] if top else [], "owner": owner(B, top[0]) if top else None,
            "law": KW.get("law_override", {}).get(top[0]) if top else None,
            "status": "open", "clarify": None, "attempts": [], "sweep": None,
            "did": None, "before": None, "after": None, "compare": None, "new_check": None}
    if tl is None:
        note["status"] = "needs_clarification"; note["clarify"] = "no_timecode"
    elif ambiguous:
        note["status"] = "needs_clarification"; note["clarify"] = "unclear_type"
    # atoms on screen (needs edl.json + words.json; until the cutter has locked an EDL there is nothing to map)
    if tl is not None and P.exists("20_plan/edl.json") and P.exists("10_analysis/words.json"):
        try:
            at = P.atoms_at(tl); note["atoms"] = at.get("clips", []) + at.get("cues", []) + at.get("words", [])[:6]
            tlj = P.timeline(write=False)
            a_clips = [c for c in tlj["clips"] if c["id"] in at.get("clips", []) and c.get("track") == "A"]
            if a_clips: note["anchor"] = {"clip": a_clips[0]["id"], "offset": round(tl - a_clips[0]["tl_s"], 3)}
        except SystemExit as e:
            note["atoms_error"] = str(e)
    else:
        note["atoms_error"] = "no 20_plan/edl.json or 10_analysis/words.json yet - atoms unknown"
    return note


def cmd_add(a, P, B):
    notes = load(P)
    tc = eblib.parse_tc(a.tl) if a.tl else eblib.parse_tc(a.text)
    nid = ebio.new_id("N", [n["id"] for n in notes])
    n = build_note(P, B, nid, a.text, *(tc if tc else (None, None, False)), shot=a.shot, src="chat")
    notes.append(n); save(P, notes); show(n)


def cmd_import(a, P, B):
    txt = open(a.md, encoding="utf-8").read()
    notes = load(P); have = {n.get("source") for n in notes}
    part_range, items, clar = None, {}, {}
    for line in txt.splitlines():
        h = re.match(r"#\s*Part\s*\d+\s*:\s*(.*)", line)
        if h: part_range = eblib.parse_tc(h.group(1))
        m = re.match(r"\s*(\d{1,3})\.\s+(.*)", line)
        if m: items[int(m.group(1))] = (m.group(2).strip(), part_range)
        c = re.match(r"\s*-\s*(\d{1,3}(?:/\d{1,3})*)\s*:\s*(.*)", line)
        if c:
            for k in c.group(1).split("/"): clar.setdefault(int(k), []).append(c.group(2).strip())
    added = 0
    for k in sorted(items):
        src = "%s#%d" % (os.path.basename(a.md), k)
        if src in have: continue
        text, rng = items[k]
        tc = eblib.parse_tc(text)
        nid = "N%02d" % k if not any(n["id"] == "N%02d" % k for n in notes) else ebio.new_id("N", [n["id"] for n in notes])
        n = build_note(P, B, nid, text, *(tc if tc else (None, None, False)), src=src, clarification=" | ".join(clar.get(k, [])))
        if tc is None and rng: n["tl_hint"] = [rng[0], rng[1]]  # only the part's range is known
        n["render"] = a.version
        notes.append(n); added += 1
    save(P, notes)
    print("imported %d notes (%d with clarification) -> %s" % (added, len([k for k in clar if k in items]), P.path(REL)))
    stat(notes)


def stat(notes):
    from collections import Counter
    print("status:", dict(Counter(n["status"] for n in notes)))
    print("owner :", dict(Counter(n["owner"] for n in notes)))
    print("critic:", dict(Counter(n["critic"] for n in notes)))


def show(n):
    print("%-4s %-7s %-9s %-11s %-14s %s" % (n["id"], eblib.fmt_tc(n["tl"]), n["status"][:9], n["owner"] or "?", n["check"] or "?", n["text"][:70]))


def cmd_list(a, P, B):
    for n in load(P):
        if a.open and n["status"] in ("fixed", "removed"): continue
        show(n)


def cmd_sweep(a, P, B):
    """r127: the same defect must be searched in the WHOLE video. The owning critic does the search; we only verify that
    its report on the whole final is newer than the note and say which check/items it returned."""
    notes = load(P); todo = []
    for n in notes:
        if n["status"] in ("removed",) or not n["critic"]: continue
        crits = list(dict.fromkeys([n["critic"]] + [B.critic_of_check(k) for k in n.get("also", [])]))
        n["sweep"] = sweep_one(P, n, crits)
        if not all(s["done"] for s in n["sweep"]): todo.append(n)
    save(P, notes)
    by = {}
    for n in todo:
        for s in n["sweep"]:
            if not s["done"]: by.setdefault(s["critic"], []).append(n["id"])
    print("sweep needed (critic -> notes; run the critic on the WHOLE final, see `eb critic <id>`):")
    for c, ids in sorted(by.items()): print("  %-10s %s" % (c, " ".join(ids)))
    print("done: %d / %d notes" % (len(notes) - len(todo), len(notes)))


def sweep_one(P, n, crits):
    res = []
    for c in crits:
        # CONTRACTS v2: whole-video report = <critic>__final.json or <critic>__edl.json (v1 <critic>.json still read)
        reps = [x for x in (P.load_check(c, "final"), P.load_check(c, "edl")) if x] or ([P.load_check(c)] if P.load_check(c) else [])
        rep = max(reps, key=lambda x: x.get("at", "")) if reps else None
        rel = rep["_file"] if rep else ebio.check_rel(c, "final")
        t_rep = eblib.iso_to_ts(rep.get("at", "")) if rep else None
        t_note = eblib.iso_to_ts(n["added"])
        whole = rep and ebio.piece_of(rep.get("piece") or rep.get("checked")) in ("final", "edl")
        if rep and whole and t_rep and t_note and t_rep >= t_note:
            ids = [n["check"]] + n.get("also", [])
            ck = [k for k in rep.get("checks", []) if k.get("id") in ids]
            items = [i for k in ck for i in k.get("items", [])]
            res.append({"done": True, "critic": c, "report": rel, "at": rep["at"], "check_found": bool(ck),
                        "same_type_found": len(items), "tl": [i.get("tl") for i in items][:20]})
        else:
            res.append({"done": False, "critic": c, "why": "no report" if not rep else ("report older than note" if whole else "report not on whole video")})
    return res


def cmd_attempt(a, P, B):
    """r125: count fixes per defect. Attempt 3 must use a method not used before; if it fails too the element is removed."""
    notes = load(P); n = next((x for x in notes if x["id"] == a.id), None)
    if not n: sys.exit("no note " + a.id)
    if n["status"] in ("fixed", "removed"): sys.exit("%s is already %s" % (a.id, n["status"]))
    k = len(n["attempts"]) + 1
    if k > MAX_ATTEMPTS: sys.exit("r125: %s already had %d attempts - element must be removed, not fixed again" % (a.id, MAX_ATTEMPTS))
    used = [x["method"].strip().lower() for x in n["attempts"]]
    if k == MAX_ATTEMPTS and a.method.strip().lower() in used:
        sys.exit("r125 REFUSED: attempt 3 for %s must use a DIFFERENT tool/approach (used: %s)" % (a.id, "; ".join(used)))
    n["attempts"].append({"n": k, "method": a.method, "result": a.result, "at": eblib.now(), "why": a.why})
    if a.result == "ok":
        n["status"] = "fixing_done"  # closed only by `close` with before/after frames
    elif k == MAX_ATTEMPTS:
        n["status"] = "removed"; n["did"] = "r125: 3 спроби не вийшли (%s) - елемент прибрано" % "; ".join(x["method"] for x in n["attempts"])
        n["removed_why"] = a.why or "defect survived 3 attempts"
        print("r125: %s -> element REMOVED. Owner %s must cut/replace it; acceptance reports it." % (a.id, n["owner"]))
    save(P, notes); show(n)
    if a.result == "fail" and k == 2: print("next attempt is the LAST and must use another tool or approach (r125)")


def cmd_close(a, P, B):
    notes = load(P); n = next((x for x in notes if x["id"] == a.id), None)
    if not n: sys.exit("no note " + a.id)
    if n["tl"] is None: sys.exit("%s has no timecode - clarify first (notes.py ask)" % a.id)
    tl_new = None
    if a.tl_new: tl_new = eblib.parse_tc(a.tl_new)[0]
    elif n.get("anchor") and P.exists("20_plan/edl.json"):
        tlj = P.timeline(write=False)
        c = next((c for c in tlj["clips"] if c["id"] == n["anchor"]["clip"]), None)
        if c: tl_new = c["tl_s"] + n["anchor"]["offset"]
        else: sys.exit("%s: anchor clip %s is gone from the EDL (cut?) - give --tl-new" % (a.id, n["anchor"]["clip"]))
    if tl_new is None: tl_new = n["tl"]
    d = P.path("40_checks/notes")
    b = eblib.frame(a.old, n["tl"], os.path.join(d, "%s_before.jpg" % a.id))
    f = eblib.frame(a.new, tl_new, os.path.join(d, "%s_after.jpg" % a.id))
    if not (b and f): sys.exit("frame extraction failed (old %s, new %s)" % (b, f))
    cmp_ = eblib.side_by_side(b, f, os.path.join(d, "%s_before_after.jpg" % a.id))
    rel = lambda p: os.path.relpath(p, P.root) if p else None
    n.update({"before": rel(b), "after": rel(f), "compare": rel(cmp_), "tl_new": round(tl_new, 3), "did": a.did,
              "old_render": a.old, "new_render": a.new, "closed": eblib.now(),
              "status": "fixed" if n["status"] != "removed" else "removed"})
    save(P, notes); show(n); print("before/after:", cmp_)
    print("LOOK at the compare image before trusting this row (manual: is the defect really gone at that moment?)")


def cmd_set(a, P, B):
    notes = load(P); n = next((x for x in notes if x["id"] == a.id), None)
    if not n: sys.exit("no note " + a.id)
    if a.check:
        if a.check not in B.N: sys.exit("unknown check " + a.check)
        n.update({"check": a.check, "check_label": B.N[a.check]["label"], "critic": B.critic_of_check(a.check),
                  "owner": a.owner or owner(B, a.check), "match": ["manual"]})
        if n["status"] == "needs_clarification" and n["tl"] is not None: n["status"] = "open"; n["clarify"] = None
    if a.owner: n["owner"] = a.owner
    if a.tl:
        tc = eblib.parse_tc(a.tl); n["tl"], n["tl_end"] = tc[0], tc[1]
        if n["status"] == "needs_clarification" and n["check"]: n["status"] = "open"; n["clarify"] = None
    if a.status: n["status"] = a.status
    if a.new_check:
        if a.new_check not in B.N: sys.exit("check %s is not in brain.json yet - run eb-librarian first" % a.new_check)
        n["new_check"] = a.new_check
    save(P, notes); show(n)


def cmd_ask(a, P, B):
    qs = []
    for n in load(P):
        if n["status"] != "needs_clarification": continue
        short = re.sub(r"\s*\[уточнення.*$", "", n["text"])[:60]
        if n["clarify"] == "no_timecode":
            hint = " (десь %s-%s?)" % (eblib.fmt_tc(n["tl_hint"][0]), eblib.fmt_tc(n["tl_hint"][1])) if n.get("tl_hint") else ""
            qs.append("%s «%s» - на якому таймкоді%s?" % (n["id"], short, hint))
        else:
            qs.append("%s «%s» - що саме не так: звук, картинка, текст чи графіка?" % (n["id"], short))
    print("\n".join(qs) if qs else "питань нема")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("add"); s.add_argument("project"); s.add_argument("--text", required=True); s.add_argument("--tl"); s.add_argument("--shot")
    s = sp.add_parser("import-md"); s.add_argument("project"); s.add_argument("md"); s.add_argument("--version")
    s = sp.add_parser("list"); s.add_argument("project"); s.add_argument("--open", action="store_true")
    s = sp.add_parser("sweep"); s.add_argument("project")
    s = sp.add_parser("ask"); s.add_argument("project")
    s = sp.add_parser("attempt"); s.add_argument("project"); s.add_argument("id"); s.add_argument("--method", required=True)
    s.add_argument("--result", choices=["ok", "fail"], required=True); s.add_argument("--why")
    s = sp.add_parser("close"); s.add_argument("project"); s.add_argument("id"); s.add_argument("--old", required=True); s.add_argument("--new", required=True)
    s.add_argument("--did", required=True); s.add_argument("--tl-new")
    s = sp.add_parser("set"); s.add_argument("project"); s.add_argument("id"); s.add_argument("--check"); s.add_argument("--owner")
    s.add_argument("--status"); s.add_argument("--tl"); s.add_argument("--new-check")
    a = ap.parse_args()
    P, B = ebio.Project(a.project), eblib.Brain()
    {"add": cmd_add, "import-md": cmd_import, "list": cmd_list, "sweep": cmd_sweep, "attempt": cmd_attempt, "close": cmd_close,
     "set": cmd_set, "ask": cmd_ask}[a.cmd](a, P, B)


if __name__ == "__main__":
    main()
