#!/usr/bin/env python3
"""Step 6 - build 10_analysis/shots.json from measured metrics + the agent's visual notes.

usage: shots_build.py <project>

Inputs
  50_build/cache/analyst/metrics/F##.json     (metrics.py)
  50_build/cache/analyst/visual_notes.json    (written by the AGENT after looking at the contact sheets):
    {"sampling": "...", "clips": {"F01": {"shots": [{"s":0,"e":11.4,"kind":"broll","desc":"...","place":"...",
        "people":{"model":false,"friend":false,"strangers":0,"stranger_faces_clear":false,"child":false,"child_like":false},
        "lips_visible":false,"brands":[],"private":[],"model_looks":"good|ok|bad","reads_from_screen":false,
        "exposure":null|"ok|over|under","look":{"outfit":"..","hair":"..","daypart":"day"},"usable":true,"drop_reason":null,
        "dup_of":null|"F02@0.0","defects":["finger 3.1-3.6", ...],"offtake":false,"notes":"..."}]}}}
    A clip without notes -> one shot per auto-cut span, usable:null, desc "NOT LOOKED AT" (the build says so, and exits 2).
Measured -> quality (thresholds measured on Sakura Israel 2026-11-21, see SKILL.md "Calibration"):
  shake = clip(shake_pct_median / SHAKE_FULL, 0, 1)       shake_pct = RMS jitter in % of frame width (metrics.py)
  sharp = clip((log10(lapvar) - log10(SHARP_LO)) / (log10(SHARP_HI) - log10(SHARP_LO)), 0, 1)
  exposure (if the agent gave none): luma_med < 45 or clip_lo > 30 % -> under; luma_med > 205 or clip_hi > 20 % -> over.
Hard rule: people.child or people.child_like -> usable=false, drop_reason="child" (no blur fallback).
If 40_checks/c_child_raw.json (eb-child-guard) exists, every flagged span within +-1 s of a shot sets child_like=true.
Extra fields beyond CONTRACTS: vertical, measured{...}, shaky_spans [[s,e]..] (seconds with shake_pct > SHAKE_SPAN),
defects, offtake, notes, key (clip@start).
"""
import math, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import project, sources, cache, jload, MADE_BY

SHAKE_FULL = 3.0    # % of width RMS jitter that counts as fully shaky (1.0)
SHAKE_SPAN = 2.5    # per-second value above which a second is listed in shaky_spans
SHARP_LO, SHARP_HI = 25.0, 400.0


def clip01(x): return max(0.0, min(1.0, x))


def med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def spans(vals, thr):
    out, cur = [], None
    for i, v in enumerate(vals):
        if v > thr:
            cur = [i, i + 1] if cur is None else [cur[0], i + 1]
        elif cur: out.append(cur); cur = None
    if cur: out.append(cur)
    return out


def main():
    P = project(sys.argv)
    notes = (jload(cache(P, "visual_notes.json"), {}) or {}).get("clips", {})
    # eb-child-guard raw verdict (if it ran): any flagged span within +-1 s of a shot forces child_like on that shot
    cg = P.load_check("c_child", "shots") or {}   # CONTRACTS v2: 40_checks/c_child__shots.json (v1 c_child_raw.json still read)
    cg_spans = {x["f"]: x.get("spans", []) for x in cg.get("flagged_files", [])}
    shots, missing, n = [], [], 0
    for f in sources(P):
        m = jload(cache(P, "metrics", f["id"] + ".json"))
        if m is None: raise SystemExit("metrics missing for %s - run metrics.py" % f["id"])
        ps = m["per_s"]
        segs = (notes.get(f["id"]) or {}).get("shots")
        if not segs:
            missing.append(f["id"])
            bounds = [0.0] + [c for c in m["cuts"]] + [f["dur"]]
            segs = [{"s": bounds[i], "e": bounds[i + 1], "desc": "NOT LOOKED AT", "usable": None} for i in range(len(bounds) - 1)]
        for sg in segs:
            n += 1
            a, b = int(sg["s"]), max(int(sg["s"]) + 1, int(math.ceil(sg["e"])))
            sh = med(ps["shake"][a:b]) or 0.0
            lv = med(ps["sharp"][a:b]) or 1.0
            lu = med(ps["luma"][a:b]) or 0.0
            hi = max(ps["clip_hi"][a:b] or [0]); lo = max(ps["clip_lo"][a:b] or [0])
            exp = sg.get("exposure") or ("under" if lu < 45 or lo > 30 else "over" if lu > 205 or hi > 20 else "ok")
            people = {"model": False, "friend": False, "strangers": 0, "stranger_faces_clear": False, "child": False, "child_like": False}
            people.update(sg.get("people") or {})
            usable, drop = sg.get("usable"), sg.get("drop_reason")
            hit = [sp for sp in cg_spans.get(f["id"], []) if sp["s"] - 1.0 < sg["e"] and sp["e"] + 1.0 > sg["s"]]
            if hit and not people["child"]:
                people["child_like"] = True
                sg = dict(sg, notes=((sg.get("notes") or "") + " | c_child_raw flagged: " + "; ".join("%.1f-%.1f %s" % (h["s"], h["e"], h.get("note") or "") for h in hit)).strip(" |"))
            if people["child"] or people["child_like"]:
                usable, drop = False, "child"
            shot = {"id": "R%04d" % n, "key": "%s@%.1f" % (f["id"], sg["s"]), "f": f["id"], "s": round(sg["s"], 3), "e": round(sg["e"], 3),
                    "kind": sg.get("kind", "broll"), "desc": sg.get("desc", ""), "place": sg.get("place"), "people": people,
                    "lips_visible": sg.get("lips_visible", False), "brands": sg.get("brands", []), "private": sg.get("private", []),
                    "quality": {"sharp": round(clip01((math.log10(max(lv, 1)) - math.log10(SHARP_LO)) / (math.log10(SHARP_HI) - math.log10(SHARP_LO))), 2),
                                "shake": round(clip01(sh / SHAKE_FULL), 2), "exposure": exp, "model_looks": sg.get("model_looks"),
                                "reads_from_screen": sg.get("reads_from_screen", False)},
                    "look": sg.get("look", {}), "usable": usable, "drop_reason": drop, "dup_of": sg.get("dup_of"),
                    "vertical": f.get("vertical", False), "offtake": sg.get("offtake", False), "defects": sg.get("defects", []),
                    "shaky_spans": [[a + x, a + y] for x, y in spans(ps["shake"][a:b], SHAKE_SPAN)],
                    "measured": {"shake_pct_med": round(sh, 3), "lapvar_med": lv, "luma_med": lu, "clip_hi_max": hi, "clip_lo_max": lo,
                                 "faces_max": max((len(x) for x in ps["faces"][a:b]), default=0)},
                    "notes": sg.get("notes")}
            shots.append(shot)
    # dup_of given as clip@time key -> shot id
    bykey = {s["key"]: s["id"] for s in shots}
    for s in shots:
        if s["dup_of"] and s["dup_of"] in bykey: s["dup_of"] = bykey[s["dup_of"]]
    P.save("10_analysis/shots.json", {"shots": shots, "sampling": (jload(cache(P, "visual_notes.json"), {}) or {}).get("sampling"),
                                      "calibration": {"SHAKE_FULL_pct": SHAKE_FULL, "SHAKE_SPAN_pct": SHAKE_SPAN, "SHARP_LO": SHARP_LO, "SHARP_HI": SHARP_HI}},
           schema="shots/1", made_by=MADE_BY)
    us = [s for s in shots if s["usable"]]
    print("shots %d, usable %d, dropped %d, child %d, not looked at: %s" % (len(shots), len(us), sum(1 for s in shots if s["usable"] is False),
          sum(1 for s in shots if s["drop_reason"] == "child"), ",".join(missing) or "none"))
    if missing: sys.exit(2)


if __name__ == "__main__":
    main()
