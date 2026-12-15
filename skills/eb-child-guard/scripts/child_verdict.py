#!/usr/bin/env python3
"""eb-child-guard / child_verdict.py - merge layer 1 (candidates.json) + layer 2 (agent review.json) into the critic file.

  PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-child-guard/scripts
  $PY $S/child_verdict.py --work <proj>/40_checks/c_child/raw   --project <proj>     -> 40_checks/c_child_raw.json + c_child.json
  $PY $S/child_verdict.py --work <proj>/40_checks/c_child/final --project <proj>     -> 40_checks/c_child.json
  $PY $S/child_verdict.py --work <workdir> --out <file.json>                         (no project: any video / test)

Rules (hard stop, DUCK): any candidate with verdict child OR maybe OR empty = child. Blur does not count.
Final mode: k_child_4 (second full pass) passes only if review.full_pass.done is true and every overview sheet is listed as seen.
"""
import argparse, datetime, json, os, sys

sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
CHECKS = [("k_child_0", "Child close up", "close"), ("k_child_1", "Child far in the background", "far"),
          ("k_child_2", "Low figure that could be a child", "low"), ("k_child_3", "Child on an archive photo or stock", "photo"),
          ("k_child_4", "Second full pass of the whole final", None)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True); ap.add_argument("--project"); ap.add_argument("--out")
    a = ap.parse_args()
    C = json.load(open(os.path.join(a.work, "candidates.json")))
    R = json.load(open(os.path.join(a.work, "review.json")))
    mode = C["mode"]
    rv = R.get("candidates", {})
    bad = []   # candidates treated as child
    for c in C["candidates"]:
        r = rv.get(c["id"], {})
        v = (r.get("verdict") or "").strip().lower()
        if v not in ("no",):
            kind = (r.get("kind") or "").strip().lower() or ("photo" if mode == "inserts" else ("low" if "low" in c["kinds"] else ("close" if "close" in c["kinds"] else "far")))
            bad.append({"cand": c["id"], "f": c["f"], "s": c["s"], "e": c["e"], "verdict": v or "unreviewed", "kind": kind,
                        "note": r.get("note", ""), "sheets": c.get("sheets", [])})
    fp = R.get("full_pass") or {}
    for x in fp.get("found", []):
        bad.append({"cand": "full_pass", "f": "FINAL", "s": x.get("t"), "e": x.get("t"), "verdict": "child", "kind": x.get("kind", "far"),
                    "note": x.get("note", ""), "sheets": [x.get("sheet", "")]})
    sheets_dir = os.path.relpath(os.path.join(a.work, "sheets"), a.project) if a.project else os.path.join(a.work, "sheets")
    checks = []
    for kid, label, kind in CHECKS:
        if kind is None:
            if mode != "final":
                checks.append({"id": kid, "label": label, "result": "NA", "evidence": "mode %s; runs on the final" % mode, "items": []}); continue
            need = set(C.get("overview_sheets", [])); seen = set(fp.get("sheets_seen", []))
            ok = fp.get("done") and need and need <= seen and not fp.get("found")
            checks.append({"id": kid, "label": label, "result": "PASS" if ok else "FAIL",
                           "evidence": "%d/%d overview sheets seen by agent in %s; found %d" % (len(need & seen), len(need), sheets_dir, len(fp.get("found", []))),
                           "items": [{"atom": b["f"], "tl": b["s"], "problem": "child seen in full pass: " + b["note"], "rule": "r1"} for b in bad if b["cand"] == "full_pass"]})
            continue
        if kind == "photo" and mode not in ("inserts",):
            items = [b for b in bad if b["kind"] == "photo"]
        else:
            items = [b for b in bad if b["kind"] == kind and b["cand"] != "full_pass"]
        n_rev = sum(1 for c in C["candidates"] if (rv.get(c["id"], {}).get("verdict") or "").strip())
        ev = "%d candidates (%d reviewed by agent) in %s; %s s scanned at %s fps + cut frames" % (
            len(C["candidates"]), n_rev, sheets_dir, C.get("scanned_seconds"), C.get("fps"))
        tl_key = "tl" if mode == "final" else "raw_t"
        checks.append({"id": kid, "label": label, "result": "FAIL" if items else "PASS", "evidence": ev,
                       "items": [{"atom": b["f"], tl_key: b["s"], "end": b["e"], "problem": ("%s (%s, %s) %s" % (b["kind"], b["verdict"], b["cand"], b["note"])).strip(),
                                  "rule": "r1", "sheet": ",".join(b["sheets"])} for b in items]})
    # k_ref_58 (brain.json, crystallise v0.30): a young-looking figure even at the frame edge = shot out. Every candidate the
    # agent did not clear with "no" (child / maybe / empty, any kind, edge or far included) fails it.
    checks.append({"id": "k_ref_58", "label": "Young-looking figure even at the frame edge = shot out", "result": "FAIL" if bad else "PASS",
                   "evidence": "%d candidates, %d not cleared as adult/no-person (maybe = child)" % (len(C["candidates"]), len(bad)),
                   "items": [{"atom": b["f"], ("tl" if mode == "final" else "raw_t"): b["s"], "problem": "%s %s %s" % (b["kind"], b["verdict"], b["note"]), "rule": "k_ref_58"} for b in bad]})
    # unreviewed candidates: check stays FAIL-free only if reviewed; mark pending so the verdict cannot be PASS
    unrev = [c["id"] for c in C["candidates"] if not (rv.get(c["id"], {}).get("verdict") or "").strip()]
    # maker != critic (2026-11-22): the look counts only if review.author is an independent agent, not a maker of the edit
    if a.project and mode in ("final", "inserts"):
        sys.path.insert(0, os.path.expanduser("~/.claude/skills/eb-screen-critics/scripts"))
        import fresh_packet as FP
        bad_author, why_a = FP.author_is_maker(R.get("author") if isinstance(R.get("author"), dict) else "", a.project)
        if bad_author:
            for k in checks:
                if k["result"] != "NA": k["pending"] = True; k["evidence"] += "; LOOK REFUSED (%s) - hand sheets/ to an independent agent, review.author={agent, role:'independent'}" % why_a
            print("review author refused:", why_a)
    for k in checks:
        if k["result"] != "NA" and unrev: k["pending"] = True; k["evidence"] += "; NOT REVIEWED by agent: %d candidates" % len(unrev)
    piece = {"raw": "shots", "final": "final", "inserts": "inserts"}[mode]
    extra = {"method": "eb-child-guard layer1 (local detectors, %s fps + cut frames) + layer2 agent look" % C.get("fps"),
             "work": os.path.relpath(a.work, a.project) if a.project else a.work, "thresholds": C.get("thresholds")}
    if mode == "raw":
        files = {}
        for b_ in bad:
            files.setdefault(b_["f"], []).append({"s": b_["s"], "e": b_["e"], "kind": b_["kind"], "verdict": b_["verdict"], "cand": b_["cand"], "note": b_["note"]})
        extra["flagged_files"] = [{"f": f, "drop": "whole file unless a shot provably avoids every span (span +-1 s, re-check by eye)", "spans": sp}
                                  for f, sp in sorted(files.items())]
        extra["clean_files"] = sorted({s_["f"] for s_ in C["scanned"]} - set(files))
    if a.project:
        import ebio
        P = ebio.Project(a.project)
        verdict = P.check("c_child", piece, checks, piece=piece, extra=extra)
        print("wrote", ebio.check_rel("c_child", piece), verdict)
        if mode == "raw":   # legacy name the analyst/cutter were told to read (ebio.LEGACY_CHECK accepts it)
            doc = P.load(ebio.check_rel("c_child", piece)); P.save("40_checks/c_child_raw.json", doc, schema="check/1", made_by="c_child")
            print("wrote 40_checks/c_child_raw.json")
    if a.out:
        verdict = "FAIL" if any(k["result"] == "FAIL" for k in checks) else ("PENDING" if any(k.get("pending") for k in checks) else "PASS")
        doc = {"schema": "check/1", "made_by": "c_child", "critic": "c_child", "checked": piece, "piece": piece,
               "at": datetime.datetime.now().isoformat(timespec="seconds"), "verdict": verdict, "checks": checks}
        doc.update(extra)
        json.dump(doc, open(a.out, "w"), ensure_ascii=False, indent=1); print("wrote", a.out, verdict)
    print("treated as child:", len(bad), "| unreviewed:", len(unrev))


if __name__ == "__main__":
    main()
