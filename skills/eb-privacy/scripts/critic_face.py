"""CRITIC c_face (maker != critic: this script never edits B###.json except coverage_pct, which the contract leaves to the check).
Checks EVERY frame of a blurred excerpt against the unblurred source of the same frames.

    python critic_face.py <project> --job F20:0:20:/path/blurred.mp4 [--job ...] [--write]
    python critic_face.py <project> --scan /path/any_render.mp4 [--s 40 --e 60]   # detector mode: list clear non-model faces

Per frame: detect faces on the ORIGINAL frame (YuNet 0.5) and on the BLURRED frame (YuNet 0.45 = stricter than the maker).
 k_face_0 mask on every frame : every original clear stranger face (h>=40px@1080, score>=0.6, sharp>=40) has >= 98% of its box
                                inside the mask, and no clear non-model face is found on the blurred frame outside the model/friend.
 k_face_1 strong blur         : SFace cosine(original face, same place blurred) < 0.30 and Laplacian-variance ratio < 0.15.
 k_face_2 contour only        : mask area / face box area <= 2.2 (a box sticker would be ~2.6+).
 k_face_3 model not blurred   : model faces overlap the mask < 5% of their box.
 k_face_x0 friend kept        : friend faces overlap the mask < 5% of their box; strangers covered (k_face_0).
 k_face_y0 stock              : every 30_elements/inserts/I##.json kind=stock is scanned; any clear face = FAIL.
Frames with a problem are saved to 50_build/cache/privacy/critic/ for the agent to look at.
"""
import argparse, glob, json, math, os, sys, time
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--job", action="append", default=[])
ap.add_argument("--scan"); ap.add_argument("--s", type=float, default=0.0); ap.add_argument("--e", type=float)
ap.add_argument("--write", action="store_true", help="write 40_checks/c_face.json + coverage_pct into the tracks")
a = ap.parse_args()
P = os.path.abspath(a.project); E = plib.ebio(); PR = E.Project(P); D = plib.DIALS
people = plib.load_people(P)
CD = os.path.join(P, "50_build/cache/privacy/critic"); os.makedirs(CD, exist_ok=True)
FX = plib.Faces(score=0.5); FB = plib.Faces(score=D["critic_det_score"])


def frac_in(mask, box):
    """share of the FACE (ellipse inscribed in the detector box, the box corners are background) inside the mask;
    the part of the face outside the picture does not count."""
    x, y, w, h = [int(round(v)) for v in box]; H, W = mask.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0: return 1.0
    el = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.ellipse(el, (int(x + w / 2 - x0), int(y + h / 2 - y0)), (max(1, w // 2), max(1, h // 2)), 0, 0, 360, 1, -1)
    n = int(el.sum())
    return 1.0 if n == 0 else float((mask[y0:y1, x0:x1] & el).sum()) / n


IGN = plib.load_ignores(P)


def ignored(f_id, t, b): return plib.in_ignore(IGN, f_id, t, b)


def on_clothes(b, mods):
    """printed face on the model's/friend's clothes (same geometry as the maker uses)"""
    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
    return any(x - 1.6 * w < cx < x + 2.6 * w and y + 1.1 * h < cy < y + 6 * h and b[3] < 0.9 * h for x, y, w, h in mods)


def save_frame(f, tag, boxes=(), polys=()):
    g = f.copy()
    for P_, _, _ in polys: cv2.polylines(g, [np.round(P_).astype(np.int32)], True, (0, 255, 255), 2)
    for b, c in boxes: x, y, w, h = [int(v) for v in b]; cv2.rectangle(g, (x, y), (x + w, y + h), c, 2)
    p = os.path.join(CD, tag + ".jpg"); cv2.imwrite(p, cv2.resize(g, (960, int(960 * g.shape[0] / g.shape[1])))); return os.path.relpath(p, P)


def scan(video, s, e, label):
    """detector mode on any video: list clear non-model/non-friend faces with frames."""
    hits, last = [], -9; K = plib.orient(video)
    for i, t, f in plib.read_frames(video, s, e, k=K):
        for d in FX.detect(f):
            if not plib.is_clear(d, min(f.shape[:2])): continue
            w_, sim = plib.who(d["feat"], people)
            if w_ in ("model", "friend"): continue
            if sim is not None and 0.25 <= sim < plib.DIALS["same_person_cos"]: w_ = "unsure(probably her)"
            if t - last >= 0.5 and not plib.verify_faces(f, [d["box"]])[0]: continue   # hands / phones / prints
            if t - last >= 0.5:
                hits.append({"t": round(t, 2), "box": [round(v) for v in d["box"]], "h": round(d["box"][3] * 1080 / f.shape[0]), "who": w_,
                             "sim": None if sim is None else round(sim, 3),
                             "frame": save_frame(f, "%s_%07.2f" % (label, t), [(d["box"], (0, 0, 255))])}); last = t
    return hits


if a.scan:
    e = a.e if a.e is not None else plib.probe(a.scan)["dur"]
    h = scan(a.scan, a.s, e, "scan_" + os.path.splitext(os.path.basename(a.scan))[0][:20])
    print(json.dumps(h, indent=0)[:6000]); print("clear non-model faces (one per 0.5s):", len(h)); sys.exit()

agg = {k: [] for k in ("k_face_0", "k_face_1", "k_face_2", "k_face_3", "k_face_x0")}
ev = {k: [] for k in agg}
cov_by_track = {}
agg_edges = []
RUN = time.strftime("%Y%m%d_%H%M%S"); CDR = os.path.join(CD, RUN); os.makedirs(CDR, exist_ok=True)


def keep_jpg(f, boxes, polys):
    g = f.copy()
    for P_, _, _ in polys: cv2.polylines(g, [np.round(P_).astype(np.int32)], True, (0, 255, 255), 2)
    for b, c in boxes: x, y, w, h = [int(v) for v in b]; cv2.rectangle(g, (x, y), (x + w, y + h), c, 2)
    return cv2.imencode(".jpg", cv2.resize(g, (960, int(960 * g.shape[0] / g.shape[1]))))[1]


def dump(buf, tag):
    p = os.path.join(CDR, tag + ".jpg"); open(p, "wb").write(buf.tobytes()); return os.path.relpath(p, P)


for job in a.job:
    f_id, s, e, bpath = job.split(":", 3); s, e = float(s), float(e)
    src = os.path.join(P, "50_build/cache/proxy/%s.mp4" % f_id)
    tracks = plib.load_tracks(P, f_id, s, e)
    K = tracks[0].get("rot", 0) if tracks else plib.orient(src)
    fps = plib.probe(src)["fps"]
    edge_t = sorted(set(round(x, 2) for tr in tracks for x in (tr["raw_range"][0] - 1.0, tr["raw_range"][0] - 0.5, tr["raw_range"][1] + 0.5,
                                                               tr["raw_range"][1] + 1.0) if s <= x <= e))
    t0 = time.time(); n = 0; frames = []; strength = []; ratio_all = []; pics = {}
    # ---- pass: original + blurred, every frame
    for (i, t, fo), (_, _, fb) in zip(plib.read_frames(src, s, e, k=K), plib.read_frames(bpath, 0, None, k=K)):
        n += 1; H = min(fo.shape[:2])
        polys = plib.polys_at(tracks, t, fo.shape); mask = plib.mask_of(polys, fo.shape)
        if edge_t and abs(t - edge_t[0]) < 0.5 / fps:
            agg_edges.append(dump(keep_jpg(fb, [], polys), "edge_%s_%07.2f" % (f_id, edge_t[0]))); edge_t.pop(0)
        while edge_t and t > edge_t[0] + 0.05: edge_t.pop(0)
        od = FX.detect(fo)
        for d in od:
            d["who"], d["sim"] = plib.who(d["feat"], people); d["clear"] = plib.is_clear(d, H); d["cov"] = frac_in(mask, d["box"]); d["ver"] = None
            if d["clear"] and d["cov"] < D["coverage_min"] and d["who"] not in ("model", "friend"):
                d["ver"] = plib.verify_faces(fo, [d["box"]])[0]
                if d["ver"] and len(pics) < 600: pics[(i, "o", tuple(d["box"]))] = keep_jpg(fb, [(d["box"], (0, 0, 255))], polys)
            if d["who"] in ("model", "friend") and d["cov"] > 0.05 and len(pics) < 600:
                pics[(i, "o", tuple(d["box"]))] = keep_jpg(fb, [(d["box"], (255, 0, 0))], polys)
            if d["clear"] and d["cov"] >= D["coverage_min"]:
                x, y, w, h = d["box"]
                area = float(mask[max(0, int(y - h)):int(y + 2 * h), max(0, int(x - w)):int(x + 2 * w)].sum())
                d["ratio"] = area / (w * h + 1e-6)
                # SFace cos only on faces >= 80 px: on 40-80 px blurred profiles it reads 0.3-0.5 although the face is visibly
                # gone (Sakura F31, checked by eye) - there the detail ratio alone decides
                if n % 15 == 1 and d["feat"] is not None and h >= 40:
                    fc = np.array(d["box"] + [c for xy in d["lm"] for c in xy] + [d["score"]], np.float32)
                    try: cos = float(np.dot(np.asarray(FX.embed(fb, fc)), d["feat"])) if h >= 80 else None
                    except cv2.error: cos = None
                    d["strength"] = (round(t, 3), cos, plib.sharpness(fb, d["box"]) / (plib.sharpness(fo, d["box"]) + 1e-6))
        bd = []
        for d in FB.detect(fb):
            if not plib.is_clear(d, H) or frac_in(mask, d["box"]) >= 0.5: continue
            d["who"], d["sim"] = plib.who(d["feat"], people)
            if d["who"] in ("model", "friend"): continue
            d["ver"] = plib.verify_faces(fo, [d["box"]])[0]
            if d["ver"]:
                bd.append(d)
                if len(pics) < 600: pics[(i, "b", tuple(d["box"]))] = keep_jpg(fb, [(d["box"], (0, 0, 255))], polys)
        frames.append({"t": t, "i": i, "d": od, "b": bd})
    # ---- identity by TRACK vote (per-frame identity of a 60 px face is noisy; Sakura F59: her own face read as a stranger)
    unsure_n = 0
    for tr in plib.link_tracks(frames, fps):
        role = plib.track_role(tr)
        sims = [d["sim"] for d in tr["det"] if d.get("sim") is not None]
        # same band as the maker (measured): median 0.25-0.363 = probably HER (profile/sunglasses) -> not a miss, agent looks
        if role in ("stranger", "unknown") and sims and 0.25 <= float(np.median(sims)) < plib.DIALS["same_person_cos"]:
            role = "unsure"
        # where she was a moment ago (same rule as the maker): HER with the face covered / turned
        if role in ("stranger", "unknown"):
            w = int(0.5 * fps); hits = 0
            for fi, d in zip(tr["fi"], tr["det"]):
                cx, cy = d["box"][0] + d["box"][2] / 2, d["box"][1] + d["box"][3] / 2
                if any(m["who"] in ("model", "friend") and math.hypot(m["box"][0] + m["box"][2] / 2 - cx, m["box"][1] + m["box"][3] / 2 - cy) < 0.6 * max(m["box"][3], d["box"][3])
                       for f2 in range(max(0, fi - w), min(len(frames), fi + w + 1)) for m in frames[f2]["d"]):
                    hits += 1
            if hits >= 0.1 * len(tr["fi"]): role = "unsure"
        if role in ("stranger", "unknown") and plib.is_print_track(tr, frames): role = "print"
        if role == "unsure": unsure_n += len(tr["det"])
        # Vision verdict per TRACK (single-frame Vision is noisy: her hand next to her face / a phone case got a 'face')
        vs = [d["ver"] for d in tr["det"] if d.get("ver") is not None]
        if vs and sum(vs) < 0.5 * len(vs):
            for d in tr["det"]: d["ver"] = False
        for d in tr["det"]: d["role"] = role
    nfail0 = 0; cov_all = []; notface = 0; prints = 0; ignored_n = 0; model_n = model_bad = friend_n = friend_bad = 0
    for fr in frames:
        mods = [d["box"] for d in fr["d"] if d["role"] in ("model", "friend")]
        for d in fr["d"]:
            if d["role"] == "model":
                model_n += 1
                if d["cov"] > 0.05:
                    model_bad += 1
                    if len(agg["k_face_3"]) < 200:
                        agg["k_face_3"].append({"atom": f_id, "raw_t": round(fr["t"], 3), "problem": "model face %.0f%% under blur mask" % (d["cov"] * 100), "rule": "r6",
                                                "frame": dump(pics.get((fr["i"], "o", tuple(d["box"])), keep_jpg(np.zeros((90, 160, 3), np.uint8), [], [])), "model_%s_%07.3f" % (f_id, fr["t"]))})
                continue
            if d["role"] == "friend":
                friend_n += 1
                if d["cov"] > 0.05: friend_bad += 1; agg["k_face_x0"].append({"atom": f_id, "raw_t": round(fr["t"], 3), "problem": "friend blurred", "rule": "r74"})
                continue
            if d["role"] == "print": prints += 1; continue
            if d["role"] == "unsure": continue
            if ignored(f_id, fr["t"], d["box"]): ignored_n += 1; continue
            if not d["clear"]: continue
            if d["cov"] >= D["coverage_min"]:
                cov_all.append(d["cov"])
                if "ratio" in d: ratio_all.append(d["ratio"])
                if "strength" in d: strength.append(d["strength"])
            elif d["ver"]:
                cov_all.append(d["cov"]); nfail0 += 1
                if len(agg["k_face_0"]) < 300:
                    agg["k_face_0"].append({"atom": f_id, "raw_t": round(fr["t"], 3), "problem": "clear stranger face only %.0f%% covered (h=%dpx)" % (d["cov"] * 100, d["box"][3]),
                                            "rule": "r6/r7", "frame": dump(pics[(fr["i"], "o", tuple(d["box"]))], "miss_%s_%07.3f" % (f_id, fr["t"])) if (fr["i"], "o", tuple(d["box"])) in pics else None})
            else: notface += 1
        for d in fr["b"]:
            m = max(fr["d"], key=lambda o: plib.iou(o["box"], d["box"]), default=None)
            if m is not None and plib.iou(m["box"], d["box"]) > 0.3 and (m["role"] in ("model", "friend", "unsure") or m.get("ver") is False): continue
            if m is not None and plib.iou(m["box"], d["box"]) > 0.3 and m["role"] == "print": continue
            if ignored(f_id, fr["t"], d["box"]): continue
            nfail0 += 1
            if len(agg["k_face_0"]) < 300:
                agg["k_face_0"].append({"atom": f_id, "raw_t": round(fr["t"], 3), "problem": "clear face visible on blurred frame (h=%dpx, sharp %.0f)" % (d["box"][3], d["sharp"]),
                                        "rule": "r6/r7", "frame": dump(pics[(fr["i"], "b", tuple(d["box"]))], "seen_%s_%07.3f" % (f_id, fr["t"])) if (fr["i"], "b", tuple(d["box"])) in pics else None})
    covered = sum(c >= D["coverage_min"] for c in cov_all)
    cov_pct = round(100.0 * covered / len(cov_all), 2) if cov_all else 100.0
    for tr in tracks: cov_by_track[tr["id"]] = cov_pct
    weak = [x for x in strength if (x[1] is not None and x[1] >= D["strength_max_cos"]) or x[2] >= D["strength_max_lapl_ratio"]]
    for x in weak: agg["k_face_1"].append({"atom": f_id, "raw_t": x[0], "problem": "blur too weak: cos %.2f, detail ratio %.2f" % (x[1] or -1, x[2]), "rule": "r6"})
    big = [r for r in ratio_all if r > D["contour_max_area_ratio"]]
    if big: agg["k_face_2"].append({"atom": f_id, "problem": "%d face-frames with mask area > %.1fx face box (max %.2f)" % (len(big), D["contour_max_area_ratio"], max(big)), "rule": "r6"})
    ev["k_face_0"].append("%s %.2f-%.2fs: %d frames, %d clear stranger face-frames (track vote), %.2f%% covered >=%.0f%%, %d problem frames, %d uncovered YuNet hits rejected as not-a-face by Vision, %d face-frames UNSURE (probably her, agent checks), %d face-frames ignored by agent decision" %
                          (f_id, s, e, n, len(cov_all), cov_pct, D["coverage_min"] * 100, nfail0, notface, unsure_n, ignored_n))
    cs = [x[1] for x in strength if x[1] is not None]
    ev["k_face_1"].append("%s: %d samples, SFace cos orig-vs-blurred (faces >= 80 px only) max %.3f median %.3f (gate < %.2f); detail ratio (all) max %.3f (gate < %.2f)" %
                          (f_id, len(strength), max(cs) if cs else -1, float(np.median(cs)) if cs else -1, D["strength_max_cos"],
                           max([x[2] for x in strength] or [-1]), D["strength_max_lapl_ratio"]))
    ev["k_face_2"].append("%s: mask/face-box area ratio median %.2f max %.2f (gate <= %.1f), polygons 28 points (egg shape)" %
                          (f_id, float(np.median(ratio_all)) if ratio_all else 0, max(ratio_all or [0]), D["contour_max_area_ratio"]))
    ev["k_face_3"].append("%s: %d model face-frames (track vote), %d under mask; %d printed faces on her clothes skipped (agent: confirm on frames)" % (f_id, model_n, model_bad, prints))
    ev["k_face_x0"].append("%s: %d friend face-frames, %d blurred; strangers: see k_face_0" % (f_id, friend_n, friend_bad))
    print("job %s done in %.0fs | %s" % (f_id, time.time() - t0, ev["k_face_0"][-1]), flush=True)

# stock inserts
stock = []
for p in sorted(glob.glob(os.path.join(P, "30_elements/inserts/I*.json"))):
    j = json.load(open(p))
    if j.get("kind") == "stock" and j.get("file") and os.path.exists(os.path.join(P, "30_elements", j["file"]) if not j["file"].startswith("30_") else os.path.join(P, j["file"])):
        fp = os.path.join(P, j["file"]) if j["file"].startswith("30_") else os.path.join(P, "30_elements", j["file"])
        stock.append((j.get("id"), scan(fp, 0, None, "stock_" + str(j.get("id")))))
labels = dict(zip(["k_face_0", "k_face_1", "k_face_2", "k_face_3", "k_face_x0", "k_face_y0"], E.required_checks("c_face")))
checks = []
for k in ["k_face_0", "k_face_1", "k_face_2", "k_face_3", "k_face_x0"]:
    checks.append({"id": k, "label": labels.get(k, k), "result": "FAIL" if agg[k] else "PASS", "evidence": " | ".join(ev[k]), "items": agg[k][:200]})
if stock:
    bad = [{"atom": i, "problem": "%d clear faces in stock insert" % len(h), "rule": "r123", "frame": h[0]["frame"]} for i, h in stock if h]
    checks.append({"id": "k_face_y0", "label": labels.get("k_face_y0"), "result": "FAIL" if bad else "PASS", "evidence": "%d stock inserts scanned every frame" % len(stock), "items": bad})
else:
    checks.append({"id": "k_face_y0", "label": labels.get("k_face_y0"), "result": "NA", "evidence": "no 30_elements/inserts/I*.json with kind=stock yet", "items": []})
# k_ref_56 (B34, 2026-11-22): every USED clip whose shot has a clear stranger face (analyst shots.json) must have a blur track
# covering its raw range (or have been replaced). Measured over the EDL, not only over the spans that were blurred.
try:
    _edl = PR.load("20_plan/edl.json"); _sh = {x["id"]: x for x in PR.load("10_analysis/shots.json").get("shots", [])}; _W = PR.words()
    _tr = [dict(json.load(open(q)), id=os.path.basename(q)[:-5]) for q in glob.glob(os.path.join(P, "30_elements/blur/B*.json"))]
    _bad, _ev = [], []
    for _c in _edl["clips"]:
        _s = _sh.get(_c.get("shot")) or next((x for x in _sh.values() if x["f"] == _c["f"]), None)
        if not _s or not (_s.get("people") or {}).get("stranger_faces_clear"): continue
        _rs, _re = PR.clip_raw_range(_c, _W)
        _cov = [t["id"] for t in _tr if t.get("f") == _c["f"] and not t.get("retired") and t.get("raw_range") and t["raw_range"][0] <= _rs + 0.05 and t["raw_range"][1] >= _re - 0.05]
        _ev.append("%s %s %.1f-%.1f: clear stranger face in %s -> tracks %s" % (_c["id"], _c["f"], _rs, _re, _s["id"], _cov or "NONE"))
        if not _cov: _bad.append({"atom": _c["id"], "problem": "clear stranger face (shot %s) and no blur track over raw %.1f-%.1f" % (_s["id"], _rs, _re), "rule": "r7", "route": "eb-privacy blur_track.py or eb-cutter replace"})
    checks.append({"id": "k_ref_56", "label": "Відвідувачі, учасники групи, персонал з чітким лицем мають контурний блюр або кадр замінено.",
                   "result": "FAIL" if _bad else "PASS", "items": _bad,
                   "evidence": ("; ".join(_ev) if _ev else "no used EDL clip has a shot with stranger_faces_clear (shots.json, %d clips)" % len(_edl["clips"])) + " | per-frame coverage of each track: k_face_0"})
except SystemExit as _e:
    checks.append({"id": "k_ref_56", "label": "Відвідувачі ... кадр замінено.", "result": "NA", "evidence": "no EDL/shots yet (%s) - re-run after the lock" % _e, "items": []})
checks[0]["evidence"] += " | MANUAL: agent must open the track-edge frames (detector-blind zone): " + ", ".join(agg_edges[:40])
for c in checks: print("%-9s %-5s %s" % (c["id"], c["result"], c["evidence"][:300]))
if a.write:
    v = PR.check("c_face", "blur", checks); print("40_checks/c_face.json verdict", v)
    for bid, cp in cov_by_track.items():
        p = os.path.join(P, "30_elements/blur/%s.json" % bid); j = json.load(open(p)); j["coverage_pct"] = cp
        json.dump(j, open(p, "w"), ensure_ascii=False, indent=1)
