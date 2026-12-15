"""Who is the model (and the friend): cluster the big, sharp faces from survey.py by SFace embedding.
The cluster seen in the most clips = the model. Other clusters seen in >= 3 clips = recurring people (friend candidates).
Writes 30_elements/blur/people.json + model_refs.npy (+ friend_refs.npy) + a contact sheet per cluster for the agent.

    python refs.py <project>                      # build, print clusters, make sheets
    python refs.py <project> --model 0 --friend 3 # agent overrides after looking at the sheets (cluster ids)
    python refs.py <project> --confirm            # agent looked at the sheets and agrees -> confirmed_by_agent true
"""
import argparse, json, os, sys
import cv2
import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--model", type=int, action="append"); ap.add_argument("--friend", type=int, action="append")
ap.add_argument("--confirm", action="store_true"); ap.add_argument("--min_h", type=float, default=110)
a = ap.parse_args()
P = os.path.abspath(a.project); cd = os.path.join(P, "50_build/cache/privacy"); bd = os.path.join(P, "30_elements/blur"); os.makedirs(bd, exist_ok=True)
pj = os.path.join(bd, "people.json")
if a.confirm:
    j = json.load(open(pj)); j["confirmed_by_agent"] = True
    plib.ebio().Project(P).save("30_elements/blur/people.json", j, schema="people/1", made_by="eb-privacy"); print("confirmed"); sys.exit()

S = json.load(open(os.path.join(cd, "survey.json"))); F = np.load(os.path.join(cd, "survey_feats.npy"))
rows = [d for d in S["dets"] if d["fi"] >= 0 and d["box"][3] >= a.min_h and d["sharp"] >= 60 and d["score"] >= 0.8]
X = np.array([F[d["fi"]] for d in rows], float); X /= np.linalg.norm(X, axis=1, keepdims=True)
print("big sharp faces:", len(rows))
Z = linkage(X, "average", metric="cosine")
lab = fcluster(Z, t=1 - 0.40, criterion="distance")           # 0.40 cos: a bit stricter than SFace same-person 0.363
cl = {}
for d, l, x in zip(rows, lab, X): cl.setdefault(int(l), []).append((d, x))
order = sorted(cl.values(), key=lambda v: (-len(set(d["f"] for d, _ in v)), -len(v)))
clusters = []
for k, v in enumerate(order):
    files = sorted(set(d["f"] for d, _ in v))
    clusters.append({"id": k, "n": len(v), "clips": files, "items": v})
# the model is usually split into several clusters (light, angle). Auto: cluster 0 (most clips) + every cluster whose centroid
# is a same-person match (cos >= 0.363) to cluster 0's centroid. The agent checks the sheets and overrides with --model/--friend.
cent = []
for c in clusters:
    m = np.mean([x for _, x in c["items"]], 0); cent.append(m / np.linalg.norm(m))
friend_ids = a.friend or []
model_ids = a.model or [c["id"] for c in clusters if float(cent[c["id"]] @ cent[0]) >= plib.DIALS["same_person_cos"] and c["id"] not in friend_ids]
model_id = model_ids[0]


def sheet(c, path):
    ims = []
    for d, _ in sorted(c["items"], key=lambda r: -r[0]["box"][3])[:24]:
        px = os.path.join(P, "50_build/cache/proxy/%s.mp4" % d["f"])
        fr = next(plib.read_frames(px, d["t"], d["t"] + 0.05, k=d.get("rot", 0)), None)
        if fr is None: continue
        f = fr[2]; x, y, w, h = [int(v) for v in d["box"]]; m = int(h * 0.3)
        crop = f[max(0, y - m):y + h + m, max(0, x - m):x + w + m]
        if crop.size == 0: continue
        crop = cv2.resize(crop, (160, 160)); cv2.putText(crop, "%s %.0fs" % (d["f"], d["t"]), (4, 154), 0, 0.45, (0, 255, 255), 1)
        ims.append(crop)
    if not ims: return
    cols = 8; ims += [np.zeros_like(ims[0])] * ((-len(ims)) % cols)
    cv2.imwrite(path, np.vstack([np.hstack(ims[i:i + cols]) for i in range(0, len(ims), cols)]))


out = {"model": {}, "friend": {}, "clusters": [], "confirmed_by_agent": False,
       "how": "SFace embeddings of faces >= %d px, sharp >= 60, score >= 0.8 from survey.py; average-linkage cosine 0.40; model = cluster in most clips" % a.min_h}
for c in clusters:
    if c["n"] < 3 and c["id"] not in model_ids + friend_ids: continue
    sp = "50_build/cache/privacy/cluster_%02d.jpg" % c["id"]
    if (c["id"] < 16 or c["id"] in model_ids + friend_ids) and not os.path.exists(os.path.join(P, sp)): sheet(c, os.path.join(P, sp))
    role = "MODEL" if c["id"] in model_ids else ("friend" if c["id"] in friend_ids else "")
    out["clusters"].append({"id": c["id"], "n": c["n"], "clips": c["clips"], "sheet": sp, "cos_to_c0": round(float(cent[c["id"]] @ cent[0]), 3), "role": role})
    print("cluster %2d %-6s cos_c0 %.2f faces %4d clips %2d  %s" % (c["id"], role, cent[c["id"]] @ cent[0], c["n"], len(c["clips"]), " ".join(c["clips"][:14])))
M = np.array([x for i in model_ids for _, x in clusters[i]["items"]], np.float32)
np.save(os.path.join(bd, "model_refs.npy"), M)
out["model"] = {"clusters": model_ids, "refs": "30_elements/blur/model_refs.npy", "n": len(M),
                "clips": sorted(set(f for i in model_ids for f in clusters[i]["clips"])),
                "sheets": ["50_build/cache/privacy/cluster_%02d.jpg" % i for i in model_ids]}
if friend_ids:
    Fr = np.array([x for i in friend_ids for _, x in clusters[i]["items"]], np.float32)
    np.save(os.path.join(bd, "friend_refs.npy"), Fr)
    out["friend"] = {"clusters": friend_ids, "refs": "30_elements/blur/friend_refs.npy", "n": len(Fr)}
plib.ebio().Project(P).save("30_elements/blur/people.json", out, schema="people/1", made_by="eb-privacy")
print("model = clusters", model_ids, "refs", len(M), "| friend", friend_ids or "none", "| LOOK at the sheets, then --confirm or override")
