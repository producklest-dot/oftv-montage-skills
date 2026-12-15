#!/usr/bin/env python3
"""eb-child-guard / child_calibrate.py - recall + false alarms of layer 1 on a video with known child spans.

  $PY $S/child_calibrate.py --work <workdir> --gt 46.6-51.0 110.8-123.8 [--grid body=0.4,0.5,0.6 low_fig_body=0.3,0.5]

Ground truth = spans (s) on that video's timeline where a child is visible (from an agent's by-eye full pass).
Reports, per threshold set: shot recall (every shot inside a GT span has >= 1 flagged sample), span recall,
flagged samples outside GT, false-alarm candidates per minute (candidate segments with no overlap with GT).
"""
import argparse, itertools, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import child_scan as cs   # noqa: E402  (only uses T, flag_frame, segments - no models are loaded)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True); ap.add_argument("--gt", nargs="+", required=True)
    ap.add_argument("--grid", nargs="*", default=[])
    a = ap.parse_args()
    gt = [tuple(float(x) for x in g.split("-")) for g in a.gt]
    rows = {}
    for l in open(os.path.join(a.work, "samples.jsonl")):
        try: r = json.loads(l)
        except ValueError: continue
        rows[(r["f"], r["t"])] = r
    rows = [rows[k] for k in sorted(rows)]
    dur = (rows[-1]["t"] - rows[0]["t"]) or 1
    ingt = lambda t: any(s <= t <= e for s, e in gt)
    gshots = sorted({(r["f"], r.get("shot", 0)) for r in rows if ingt(r["t"])})
    grid = {k: [float(x) for x in v.split(",")] for k, v in (g.split("=") for g in a.grid)}
    keys = list(grid)
    base = dict(cs.T)
    print("samples %d, %.0f s, GT spans %s, GT shots %d" % (len(rows), dur, gt, len(gshots)))
    print("%-40s %8s %8s %8s %10s %8s" % ("thresholds", "shotRec", "spanRec", "fpSamp", "FAcand/min", "cands"))
    for combo in (itertools.product(*[grid[k] for k in keys]) if keys else [()]):
        cs.T.update(base); cs.T.update(dict(zip(keys, combo)))
        fl = []
        for r in rows:
            h = cs.flag_frame(r)
            if h: fl.append({"t": r["t"], "f": r["f"], "shot": r.get("shot", 0), "hits": h, "max": max(x["score"] for x in h)})
        hit_shots = {(x["f"], x["shot"]) for x in fl if ingt(x["t"])}
        span_ok = sum(1 for s, e in gt if any(s <= x["t"] <= e for x in fl))
        segs = cs.segments(fl, cs.T["seg_gap"])
        fa = [sg for sg in segs if not any(not (sg["e"] < s or sg["s"] > e) for s, e in gt)]
        print("%-40s %4d/%-3d %4d/%-3d %8d %10.2f %8d" % (" ".join("%s=%s" % kv for kv in zip(keys, combo)) or "default",
              len(hit_shots & set(gshots)), len(gshots), span_ok, len(gt), sum(1 for x in fl if not ingt(x["t"])), len(fa) / (dur / 60), len(segs)))
        missed = sorted(set(gshots) - hit_shots)
        if missed:
            print("   missed GT shots (first sample t):", [min(r["t"] for r in rows if (r["f"], r.get("shot", 0)) == m and ingt(r["t"])) for m in missed])


if __name__ == "__main__":
    main()
