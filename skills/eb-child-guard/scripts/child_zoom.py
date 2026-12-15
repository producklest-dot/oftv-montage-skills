#!/usr/bin/env python3
"""eb-child-guard / child_zoom.py - layer-2 helper: full-resolution zoom of a candidate's suspicious boxes.

  $PY $S/child_zoom.py --work <workdir> --cand CC062 [--t 41.0] [--project <proj>]   -> <workdir>/zoom/CC062.jpg

With --project in raw mode the crop comes from the RAW clip (4K), not the 1080p proxy (boxes are scaled).
Each gallery box is cropped with 60 % context around it, scaled to 400 px tall, labelled with time; one image per candidate.
Open the result with the Read tool. Still unsure after zooming -> verdict "maybe" (= child).
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np  # noqa: E402
import child_scan as cs  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True); ap.add_argument("--cand", required=True, nargs="+")
    ap.add_argument("--t", type=float, help="only gallery items within 0.5 s of this time"); ap.add_argument("--project")
    a = ap.parse_args()
    C = json.load(open(os.path.join(a.work, "candidates.json")))
    S = {s["f"]: s for s in C["scanned"]}
    raw = {}
    if a.project and C["mode"] == "raw":
        raw = {f["id"]: os.path.join(a.project, f["path"]) for f in json.load(open(os.path.join(a.project, "10_analysis", "sources.json")))["files"]}
    os.makedirs(os.path.join(a.work, "zoom"), exist_ok=True)
    for cid in a.cand:
        c = next(x for x in C["candidates"] if x["id"] == cid)
        items = [g for g in c.get("gallery", []) if a.t is None or abs(g["t"] - a.t) <= 0.5] or c.get("gallery", [])
        src = raw.get(c["f"]) or S[c["f"]]["path"]
        cells = []
        for g in items:
            fr = cs.grab_frame(src, g["t"])
            if fr is None: continue
            k = fr.shape[1] / 1920.0 if src != S[c["f"]]["path"] else 1.0     # proxy boxes -> raw pixels
            x1, y1, x2, y2 = [v * k for v in g["box"]]
            w, h = x2 - x1, y2 - y1
            cc = cs.crop(fr, [x1, y1, x2, y2], pad=0.6, min_side=10)
            s = 400.0 / cc.shape[0]; cc = cv2.resize(cc, (max(1, int(cc.shape[1] * s)), 400), interpolation=cv2.INTER_CUBIC)
            cc = cc[:, :600]
            cv2.putText(cc, "%s %.1fs %s" % (c["f"], g["t"], g["why"]), (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
            cells.append(cc)
        if not cells: print(cid, "nothing to zoom"); continue
        rows, row, wsum = [], [], 0
        for cc in cells:
            if wsum + cc.shape[1] > 1800 and row: rows.append(row); row, wsum = [], 0
            row.append(cc); wsum += cc.shape[1] + 6
        rows.append(row)
        W = max(sum(x.shape[1] + 6 for x in r) for r in rows)
        out = np.vstack([np.hstack([np.hstack([x, np.full((400, 6, 3), 255, np.uint8)]) for x in r] + [np.zeros((400, W - sum(x.shape[1] + 6 for x in r), 3), np.uint8)]) for r in rows])
        p = os.path.join(a.work, "zoom", cid + ".jpg"); cv2.imwrite(p, out, [cv2.IMWRITE_JPEG_QUALITY, 90]); print(p)


if __name__ == "__main__":
    main()
