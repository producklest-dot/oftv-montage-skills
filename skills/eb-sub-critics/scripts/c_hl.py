#!/usr/bin/env python3
"""c_hl.py <project>  -> 40_checks/c_hl.json   (critic "Підсвітка")

k_hl_0 the highlight changes colour: every token's box in the RENDERED overlay is sampled frame by frame (1/4 res, opaque
       glyph core only); a token must be seen in the text colour AND in the highlight colour, the two >= 40 RGB apart.
k_hl_1 in time with the word: first highlighted frame of each spoken-word group vs the critic's own onset of that word
       (spectral flux on RAW timeline audio, critlib). offset = highlight - onset (+ = late).
       Thresholds = ITU-R BT.1359 (A/V timing): detectability +45 ms late / -125 ms early -> median must sit inside;
       acceptability +90 / -185 ms -> a word outside is an item; FAIL if > 20% of measured words are outside.
       Words whose onset is unclear (Whisper start already inside voiced sound) are not measured (count reported).
"""
import argparse, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import critlib as C  # noqa: E402

DET_LATE, DET_EARLY, ACC_LATE, ACC_EARLY = 0.045, -0.125, 0.090, -0.185


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--cache")
    a = ap.parse_args()
    J = C.Proj(a.project, a.cache)
    fps = J.fps
    cues = J.subs["cues"]; rc = {c["id"]: c for c in J.render.get("cues", [])}
    txt, hl = C.hexrgb(J.style.get("colour", "#ffffff")), C.hexrgb(J.style.get("highlight", "#ffd400"))
    boxes = {}
    for q in cues:
        for i, b in enumerate(rc.get(q["id"], {}).get("boxes", [])): boxes["%s:%d" % (q["id"], i)] = tuple(b)
    rows = J.scan_overlay(scale=4, want_colour_boxes=boxes)
    segs = C.segments(rows)
    on = J.onsets()
    items0, items1, offs, unclear, changed, total = [], [], [], 0, 0, 0
    per = []
    for q, sg in zip(cues, segs):
        f0, f1 = sg[0], sg[1]
        prev_anchor = None
        for i, t in enumerate(q["tok"]):
            key = "%s:%d" % (q["id"], i)
            states, cols = [], []
            for n in range(f0, f1):
                c = (rows[n].get("col") or {}).get(key)
                if c is None: states.append(None); continue
                c = np.array(c); dh, dt = np.linalg.norm(c - hl), np.linalg.norm(c - txt)
                states.append(dh < dt); cols.append((dh < dt, c))
            total += 1
            on_hl = [c for s, c in cols if s]; off_hl = [c for s, c in cols if not s]
            if not on_hl:
                if J.style.get("hl_mode", "word") != "none":
                    items0.append({"atom": q["id"], "tl": round(f0 / fps, 2), "problem": "word '%s' never changes to the highlight colour" % t["t"], "severity": "fail"})
                continue
            dist = float(np.linalg.norm(np.mean(on_hl, axis=0) - np.mean(off_hl, axis=0))) if off_hl else 999
            if off_hl and dist < 40:
                items0.append({"atom": q["id"], "problem": "'%s' highlight differs only %.0f RGB from normal text" % (t["t"], dist), "severity": "fail"}); continue
            changed += 1
            if t["a"] == prev_anchor: continue
            prev_anchor = t["a"]
            k = next(j for j, s in enumerate(states) if s)
            t_hl = (f0 + k) / fps
            o = on.get(t["a"])
            if o is None: unclear += 1; continue
            off = t_hl - o
            offs.append(off)
            per.append({"cue": q["id"], "word": t["t"], "hl": round(t_hl, 3), "onset": round(o, 3), "off_ms": round(off * 1000),
                        "whisper": J.tl["words"][t["a"]][0], "whisper_off_ms": round((J.tl["words"][t["a"]][0] - o) * 1000)})
            if not (ACC_EARLY <= off <= ACC_LATE):
                items1.append({"atom": q["id"], "tl": round(t_hl, 2), "problem": "'%s' highlighted %+.0f ms vs its onset %s" % (t["t"], off * 1000, C.tc(o)), "severity": "warn"})
    ev = J.P.path("40_checks/evidence_c_hl"); os.makedirs(ev, exist_ok=True)
    worst = sorted(per, key=lambda p: -abs(p["off_ms"]))[:4] + per[::max(1, len(per) // 4)][:4]
    if worst:
        J.spectro([("%s '%s' highlight %+d ms (cyan=highlight frame, lime=critic onset, white=Whisper start)" % (p["cue"], p["word"], p["off_ms"]),
                    p["onset"], {"hl": p["hl"], "onset": p["onset"], "whisper": p["whisper"]}) for p in worst], os.path.join(ev, "spectro_sample.png"))
    O = np.array(offs) if offs else np.array([0.0])
    med = float(np.median(O)); outside = len(items1) / max(1, len(offs))
    fail1 = not (DET_EARLY <= med <= DET_LATE) or outside > 0.20 or not offs
    if fail1 and items1:
        for it in items1: it["severity"] = "fail"
    checks = [
        {"id": "k_hl_0", "label": "Підсвітка міняє колір", "result": "FAIL" if items0 else "PASS",
         "evidence": "%d/%d tokens seen in both colours in the rendered overlay (text %s, highlight %s)" % (changed, total, J.style.get("colour"), J.style.get("highlight")), "items": items0},
        {"id": "k_hl_1", "label": "Підсвітка в такт слову", "result": "FAIL" if fail1 else "PASS",
         "evidence": "highlight - onset over %d words (%d unclear onsets skipped): median %+.0f ms, mean |off| %.0f ms, p90 |off| %.0f ms, worst %+.0f ms; %.0f%% outside BT.1359 acceptability [-185,+90]" % (
             len(offs), unclear, med * 1000, float(np.mean(np.abs(O))) * 1000, float(np.percentile(np.abs(O), 90)) * 1000, float(O[np.argmax(np.abs(O))]) * 1000, outside * 100),
         "items": items1, "per_word": per, "whisper_vs_onset_median_ms": round(float(np.median([p["whisper_off_ms"] for p in per])) if per else 0),
         "spectrograms": os.path.join("40_checks/evidence_c_hl", "spectro_sample.png")},
    ]
    v = J.P.check("c_hl", "subs", checks)
    print("c_hl %s" % v)
    for k in checks:
        print("  %-7s %-4s %s" % (k["id"], k["result"], k["evidence"]))
        for it in k["items"]: print("      - [%s] %s %s" % (it["severity"], it.get("atom", ""), it["problem"]))


if __name__ == "__main__":
    main()
