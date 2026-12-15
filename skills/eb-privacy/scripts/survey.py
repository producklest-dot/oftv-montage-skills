"""Survey: sample every proxy at N fps, detect + embed faces. Feeds refs.py (who is the model) and tells which clips have
strangers. Output: 50_build/cache/privacy/survey.json (+ survey_feats.npy).

    python survey.py <project> [--fps 1] [--only F20,F21]
"""
import argparse, json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--fps", type=float, default=1.0); ap.add_argument("--only", default=""); ap.add_argument("--redo", default="", help="F ids to scan again")
a = ap.parse_args()
P = os.path.abspath(a.project)
src = json.load(open(os.path.join(P, "10_analysis/sources.json")))["files"]
only = set(x for x in a.only.split(",") if x); redo = set(x for x in a.redo.split(",") if x)
outd = os.path.join(P, "50_build/cache/privacy"); os.makedirs(outd, exist_ok=True)
sj = os.path.join(outd, "survey.json"); fj = os.path.join(outd, "survey_feats.npy")
old = json.load(open(sj)) if os.path.exists(sj) else {"clips": {}, "dets": []}
feats = list(np.load(fj)) if os.path.exists(fj) and old["dets"] else []
FX = plib.Faces(score=0.5)
for s in src:
    fid = s["id"]
    if only and fid not in only: continue
    if fid in old["clips"] and fid not in redo: continue
    if fid in redo:
        old["dets"] = [d for d in old["dets"] if d["f"] != fid]   # feats rows stay (orphaned), indices remain valid
    px = os.path.join(P, s.get("proxy") or "50_build/cache/proxy/%s.mp4" % fid)
    if not os.path.exists(px): print(fid, "no proxy yet"); continue
    info = plib.probe(px); step = max(1, int(round(info["fps"] / a.fps)))
    t0 = time.time(); n = 0; clear = 0; maxn = 0; K = plib.orient(px)
    for i, t, f in plib.read_frames(px, 0, None, step, k=K):
        ds = FX.detect(f); n += 1; c = 0
        for d in ds:
            row = {"f": fid, "t": round(t, 3), "box": [round(v, 1) for v in d["box"]], "lm": [[round(x, 1), round(y, 1)] for x, y in d["lm"]],
                   "score": round(d["score"], 3), "sharp": round(d["sharp"], 1), "clear": plib.is_clear(d, min(f.shape[:2])), "fi": -1, "rot": K}
            if d["feat"] is not None: row["fi"] = len(feats); feats.append(np.asarray(d["feat"], np.float32))
            old["dets"].append(row); c += row["clear"]
        clear += c; maxn = max(maxn, c)
    old["clips"][fid] = {"rot": K, "frames": n, "clear_faces": clear, "max_clear_in_frame": maxn, "sec": round(time.time() - t0, 1)}
    print(fid, old["clips"][fid], flush=True)
    json.dump(old, open(sj, "w")); np.save(fj, np.array(feats, np.float32))
print("done", len(old["clips"]), "clips", len(old["dets"]), "faces")
