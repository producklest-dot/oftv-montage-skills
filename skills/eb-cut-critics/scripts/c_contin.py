#!/usr/bin/env python3
"""c_contin.py <project>  - critic c_contin (continuity inside a section) -> 40_checks/c_contin.json
Per beat: every visible clip where the MODEL is in frame -> shots.look {outfit, hair, daypart} (analyst, by eye) compared
inside the beat; plus a measured light signature per clip (mean luma and warm/cool b-r of the central 60 % of a mid frame
from the 1080p proxy) as evidence for daypart/light jumps. Cutaways without her are not held to outfit/hair.
Look changes are allowed only at beat boundaries (k_contin_2). A contact sheet per beat goes to 50_build/cache/cut-critics/contin/."""
import sys, os, re
import numpy as np
from critlib import *  # noqa

LUMA_JUMP = 0.15      # measured on the Sakura slice: takes in one room / one day differ by up to 0.10 (punch crops change it); 0.15 = first value above that spread. NOT calibrated on a real daypart jump.


def norm(s): return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", (s or "").lower())).strip()


def same(a, b):
    """Analyst look strings are free text: equal after normalising, or one contains the other, or >= 60 % word overlap."""
    a, b = norm(a), norm(b)
    if not a or not b: return None
    if a == b or a in b or b in a: return True
    A, B = set(a.split()), set(b.split()); return len(A & B) / max(1, min(len(A), len(B))) >= 0.6


def main():
    P = project(sys.argv); X = Ctx(P)
    import cv2
    d = os.path.dirname(cache(P, "contin", "x"))
    K = {"k_contin_0": [], "k_contin_1": [], "k_contin_2": []}; rows = []
    for s0, e0, cid, tr in X.visible_segments():
        c = X.ec[cid]; r = X.pos[cid]
        raw_mid = (r["raw"][0] + (s0 + e0) / 2 - r["tl_s"]) if "raw" in r else None
        sh = X.shot_of(cid, raw_mid) or {}
        if not sh.get("people", {}).get("model"): continue
        img = frame(P, X.S, c["f"], raw_mid, c.get("punch"))
        lum = br = None
        if img is not None:
            h, w = img.shape[:2]; cen = img[int(h * .2):int(h * .8), int(w * .2):int(w * .8)].astype(float) / 255
            lum = round(float(cen.mean()), 3); br = round(float(cen[..., 0].mean() - cen[..., 2].mean()), 3)
            cv2.imwrite(os.path.join(d, "%s_%s_%05.1f.jpg" % (X.beat_of(cid), cid, s0)), cv2.resize(img, (480, 270)))
        lk = sh.get("look") or {}
        rows.append({"beat": X.beat_of(cid), "clip": cid, "tl": round(s0, 3), "shot": sh.get("id"), "outfit": lk.get("outfit"), "hair": lk.get("hair"),
                     "daypart": lk.get("daypart"), "luma": lum, "b_r": br})
    beats = []
    for r in rows:
        if r["beat"] not in beats: beats.append(r["beat"])
    for bt in beats:
        rr = [r for r in rows if r["beat"] == bt]; ref = rr[0]
        for r in rr[1:]:
            for key, k in (("outfit", "k_contin_0"), ("hair", "k_contin_0")):
                s = same(ref[key], r[key])
                if s is False: K[k].append({"atom": r["clip"], "tl": r["tl"], "problem": "%s differs inside %s: '%s' (%s) vs '%s' (%s)" % (key, bt, ref[key], ref["clip"], r[key], r["clip"]), "rule": "r121"})
                if s is None: K[k].append({"atom": r["clip"], "tl": r["tl"], "problem": "%s not described for %s/%s - agent look at contin sheet" % (key, ref["clip"], r["clip"]), "rule": "r121", "doubt": True})
            if ref["daypart"] and r["daypart"] and ref["daypart"] != r["daypart"]:
                K["k_contin_1"].append({"atom": r["clip"], "tl": r["tl"], "problem": "daypart %s -> %s inside %s" % (ref["daypart"], r["daypart"], bt), "rule": "r121"})
            if ref["luma"] is not None and r["luma"] is not None and abs(ref["luma"] - r["luma"]) > LUMA_JUMP:
                K["k_contin_1"].append({"atom": r["clip"], "tl": r["tl"], "problem": "light jump inside %s: luma %.2f -> %.2f" % (bt, ref["luma"], r["luma"]), "rule": "r121"})
    # k_contin_2: every look change must sit on a beat boundary
    for a, b in zip(rows, rows[1:]):
        changed = same(a["outfit"], b["outfit"]) is False or same(a["hair"], b["hair"]) is False or (a["daypart"] and b["daypart"] and a["daypart"] != b["daypart"])
        if changed and a["beat"] == b["beat"]:
            K["k_contin_2"].append({"atom": "%s|%s" % (a["clip"], b["clip"]), "tl": b["tl"], "problem": "look changes inside %s, not at a section boundary" % a["beat"], "rule": "r122"})
    ev = "visible clips with her in frame per beat: " + "; ".join("%s %s %s/%s/%s luma %s b-r %s" % (r["beat"], r["clip"], (r["outfit"] or "-")[:28], (r["hair"] or "-")[:18], r["daypart"], r["luma"], r["b_r"]) for r in rows)
    ev += " | frames: " + os.path.relpath(d, P.root)
    labels = {"k_contin_0": "Одяг і зачіска однакові в межах розділу", "k_contin_1": "Час доби й світло не стрибають у межах розділу", "k_contin_2": "Зміна вигляду тільки на стику розділів"}
    checks = [{"id": k, "label": labels[k], "result": "FAIL" if [i for i in K[k] if not i.get("doubt")] else "PASS", "evidence": ev, "items": K[k]} for k in K]
    write(P, "c_contin", checks)


if __name__ == "__main__":
    main()
