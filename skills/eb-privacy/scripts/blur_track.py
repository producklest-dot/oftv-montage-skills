"""MAKER: build blur tracks for the stranger faces of one raw clip excerpt.
Every frame is detected (YuNet) and identified (SFace vs people.json); detections are linked into tracks; gaps are bridged
with Lucas-Kanade optical flow on the face landmarks (drift corrected toward the next detection); the ends are padded with
flow; positions are smoothed. One 30_elements/blur/B###.json per stranger track + 50_build/cache/privacy/<F>_<s>_<e>.faces.json
(all detections, for the critic).

    python blur_track.py <project> F20 --s 0 --e 20 [--video path]     # --video defaults to the 1080p proxy
"""
import argparse, json, math, os, sys, time
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("f"); ap.add_argument("--s", type=float, default=0.0)
ap.add_argument("--e", type=float); ap.add_argument("--video"); ap.add_argument("--rot", type=int, help="quarter turns; default auto (plib.orient)"); ap.add_argument("--min_clear_frames", type=int, default=3)
ap.add_argument("--force", default="", help="track k ids (from faces.json) to blur even if Vision did not confirm a face / UNSURE")
ap.add_argument("--drop", default="", help="track k ids the agent saw are NOT strangers' faces (her hand, a sign) -> never blurred")
a = ap.parse_args()
P = os.path.abspath(a.project); E = plib.ebio(); PR = E.Project(P)
vid = a.video or os.path.join(P, "50_build/cache/proxy/%s.mp4" % a.f)
info = plib.probe(vid); fps = info["fps"]; e = a.e if a.e is not None else info["dur"]
people = plib.load_people(P); IGN = plib.load_ignores(P)
if people is None: sys.exit("no 30_elements/blur/people.json - run survey.py + refs.py first")
D = plib.DIALS
FX = plib.Faces(score=0.5)
K = a.rot if a.rot is not None else plib.orient(vid)
print("orientation: %d quarter turn(s)" % K, flush=True)

# ---- pass 1: detect every frame
t0 = time.time(); frames = []
for i, t, f in plib.read_frames(vid, a.s, e, k=K):
    H, W = f.shape[:2]
    ds = FX.detect(f)
    for d in ds:
        d["who"], d["sim"] = plib.who(d["feat"], people); d["clear"] = plib.is_clear(d, min(f.shape[:2]))
    frames.append({"t": round(t, 4), "d": ds})
N = len(frames)
print("pass1 %d frames %.1fs" % (N, time.time() - t0), flush=True)


# ---- link into tracks (shared with the critic)
tracks = plib.link_tracks(frames, fps)
iou = plib.iou

# ---- decide who each track is
targets, report, unsure = [], [], []
for k, tr in enumerate(tracks):
    sims = [d["sim"] for d in tr["det"] if d["sim"] is not None]
    role = plib.track_role(tr)      # >= 30% of embedded frames say model -> model (she is never blurred)
    # faces printed on the model's (or friend's) clothes (T-shirt print): on her torso AND moving with her
    if role in ("stranger", "unknown") and plib.is_print_track(tr, frames): role = "print_on_clothes"
    nclear = sum(d["clear"] for d in tr["det"])
    hmax = max(d["box"][3] for d in tr["det"])
    row = {"k": k, "role": role, "n": len(tr["fi"]), "clear_frames": nclear, "h_max": round(hmax, 1),
           "t0": frames[tr["fi"][0]]["t"], "t1": frames[tr["fi"][-1]]["t"], "sim_med": round(float(np.median(sims)), 3) if sims else None}
    report.append(row)
    # identity not sure: median similarity to the model between 0.25 and 0.363 (profile / sunglasses / harsh light of HER face
    # look like this) or a very big face (>= 25% of frame height: in a vlog that is almost always her) -> flagged for the agent.
    row["uncertain"] = bool((row["sim_med"] is not None and 0.25 <= row["sim_med"] < plib.DIALS["same_person_cos"]) or hmax >= 0.25 * H)
    # Measured on Sakura 2026-11-21: strangers' median similarity to her refs 0.09-0.22 (F42 man 0.22, F59 woman 0.16-0.18,
    # F31 man 0.14); HER profile / sunglasses tracks 0.30-0.34 (F31 B033 was her, blurred before this rule). So a track in
    # 0.25-0.363 is treated as probably-her: NOT blurred, shown as UNSURE on the review sheet; --force k blurs it.
    if role in ("stranger", "unknown") and nclear >= a.min_clear_frames and row["sim_med"] is not None and 0.25 <= row["sim_med"] < plib.DIALS["same_person_cos"] \
            and k not in set(int(x) for x in a.force.split(",") if x):
        row["role"] = "unsure_maybe_model"; unsure.append((k, tr)); continue
    # where she was a moment ago: a "stranger" track sitting where a model detection is (same frame or within 0.5 s) in
    # >= 10% of its frames is HER with the face covered / turned (F59: hands over her face -> sim 0.24 -> was blurred)
    if role in ("stranger", "unknown") and nclear >= a.min_clear_frames:
        w = int(0.5 * fps); hits = 0
        for fi, d in zip(tr["fi"], tr["det"]):
            cx, cy = d["box"][0] + d["box"][2] / 2, d["box"][1] + d["box"][3] / 2
            if any(m["who"] in ("model", "friend") and math.hypot(m["box"][0] + m["box"][2] / 2 - cx, m["box"][1] + m["box"][3] / 2 - cy) < 0.6 * max(m["box"][3], d["box"][3])
                   for f2 in range(max(0, fi - w), min(N, fi + w + 1)) for m in frames[f2]["d"]):
                hits += 1
        row["near_model_frac"] = round(hits / len(tr["fi"]), 3)
        if hits >= 0.1 * len(tr["fi"]) and k not in set(int(x) for x in a.force.split(",") if x):
            row["role"] = "unsure_maybe_model"; unsure.append((k, tr)); continue
    if role in ("stranger", "unknown") and nclear >= a.min_clear_frames: targets.append((k, tr))
# ---- second opinion (Apple Vision): is each target really a face? up to 6 clear detections per track, spread in time
need = {}
for ti, (k, tr) in enumerate(targets):
    cand = [(fi, d) for fi, d in zip(tr["fi"], tr["det"]) if d["clear"]] or list(zip(tr["fi"], tr["det"]))
    for fi, d in cand[:: max(1, len(cand) // 6)][:6]: need.setdefault(fi, []).append((ti, d["box"]))
conf = {}
if need:
    for fi, (i, t, f) in enumerate(plib.read_frames(vid, a.s, e, k=K)):
        if fi in need:
            res = plib.verify_faces(f, [b for _, b in need[fi]])
            for (ti, _), ok in zip(need[fi], res): conf.setdefault(ti, []).append(bool(ok))
        if fi >= max(need): break
force = set(int(x) for x in a.force.split(",") if x)
kept = []
for ti, (k, tr) in enumerate(targets):
    # a real face is confirmed in at least half of the samples; lucky hits (a passer-by's head crossing a road sign, Sakura
    # F31 "4t" sign 1/6; her hand near her face F59 2/6) are not enough. Real stranger faces scored 5/6-6/6.
    v = conf.get(ti, []); ok_ = bool(v) and sum(v) >= max(1, len(v) / 2.0)   # her hand next to her face got 2/6 (F59)
    report[k]["face_confirmed"] = ok_; report[k]["vision_votes"] = "%d/%d" % (sum(v), len(v))
    ign_hits = sum(plib.in_ignore(IGN, a.f, frames[fi]["t"], d["box"]) for fi, d in zip(tr["fi"], tr["det"]))
    if k in set(int(x) for x in a.drop.split(",") if x) or ign_hits >= 0.5 * len(tr["fi"]):
        report[k]["role"] = "dropped_by_agent"; print("track k=%d dropped by agent (--drop / faces_ignore)" % k); continue
    if ok_ or k in force: kept.append((k, tr))
    else: report[k]["role"] = "not_a_face?"; print("track k=%d (%.1f-%.1fs, h %d) NOT confirmed as a face by Vision (%s) -> not blurred, see review sheet"
                                                    % (k, report[k]["t0"], report[k]["t1"], report[k]["h_max"], report[k]["vision_votes"]), flush=True)
kept_k = set(k for k, _ in kept)
rejected = [(k, tr) for k, tr in targets if k not in kept_k]
targets = kept
print("tracks %d, stranger targets %d (confirmed faces), rejected %d" % (len(tracks), len(targets), len(rejected)), flush=True)

# ---- merge tracks of the same stranger separated by a detector hole (half out of frame, turned away, occluded)
targets.sort(key=lambda kt: kt[1]["fi"][0])
merged = []
for k, tr in targets:
    joined = False
    for k0, t0_ in sorted(merged, key=lambda m: -m[1]["fi"][-1]):     # latest-ending first
        hole = tr["fi"][0] - t0_["fi"][-1]
        if 0 <= hole <= D["merge_gap_s"] * fps:      # 0 = the detector split one face into two boxes on the same frame
            fa = [np.asarray(d["feat"]) for d in t0_["det"] if d["feat"] is not None]; fb = [np.asarray(d["feat"]) for d in tr["det"] if d["feat"] is not None]
            cos = float(np.dot(np.mean(fa, 0) / np.linalg.norm(np.mean(fa, 0)), np.mean(fb, 0) / np.linalg.norm(np.mean(fb, 0)))) if fa and fb else -1
            la, fb_ = t0_["det"][-1]["box"], tr["det"][0]["box"]
            dist = math.hypot(la[0] + la[2] / 2 - fb_[0] - fb_[2] / 2, la[1] + la[3] / 2 - fb_[1] - fb_[3] / 2)
            if (cos >= 0.40 and dist < 3 * max(la[3], fb_[3])) or dist < 1.0 * max(la[3], fb_[3]):
                t0_["fi"] += tr["fi"]; t0_["det"] += tr["det"]
                report[k0]["t1"] = report[k]["t1"]; report[k0]["merged"] = report[k0].get("merged", []) + [k]
                print("merged track k=%d into k=%d (hole %.2fs, cos %.2f, dist %.0fpx)" % (k, k0, hole / fps, cos, dist), flush=True)
                joined = True; break
    if not joined: merged.append((k, tr))
targets = merged



# ---- pass 2: optical flow for gaps and end pads
pad = int(round(D["track_pad_s"] * fps))
need = {}   # fi -> list of (target idx) needing flow at this frame
plan = []
for ti, (k, tr) in enumerate(targets):
    fis = tr["fi"]; first, last = fis[0], fis[-1]
    have = set(fis)
    fl = [fi for fi in range(first, min(N - 1, last + pad) + 1) if fi not in have]
    plan.append({"have": dict(zip(fis, tr["det"])), "flow": {}, "first": first, "last": last})
    for fi in fl: need.setdefault(fi, []).append(ti)

lk = dict(winSize=(21, 21), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))
SC = 0.5
state = {}   # ti -> (pts in full-res coords Nx2, box)
prev = None
for fi, (i, t, f) in enumerate(plib.read_frames(vid, a.s, e, k=K)):
    g = cv2.cvtColor(cv2.resize(f, None, fx=SC, fy=SC, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    for ti, pl in enumerate(plan):
        if fi in pl["have"]:
            d = pl["have"][fi]; x, y, w, h = d["box"]
            # track a grid of corner features inside the face box + the 5 landmarks
            m = np.zeros_like(g); cv2.rectangle(m, (int(x * SC), int(y * SC)), (int((x + w) * SC), int((y + h) * SC)), 255, -1)
            c = cv2.goodFeaturesToTrack(g, 40, 0.01, 3, mask=m)
            pts = np.asarray(d["lm"], np.float32) * SC
            if c is not None: pts = np.vstack([pts, c.reshape(-1, 2)])
            state[ti] = (pts.astype(np.float32), np.array(d["box"], float), np.asarray(d["lm"], float))
        elif ti in need.get(fi, []) and ti in state and prev is not None:
            pts, box, lm = state[ti]
            nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts.reshape(-1, 1, 2), None, **lk)
            ok = st.reshape(-1) == 1
            if ok.sum() >= 3:
                mv = np.median((nxt.reshape(-1, 2)[ok] - pts[ok]) / SC, 0)
                sc_ = 1.0
                if ok.sum() >= 6:
                    a0 = pts[ok] - pts[ok].mean(0); a1 = nxt.reshape(-1, 2)[ok] - nxt.reshape(-1, 2)[ok].mean(0)
                    sc_ = float(np.clip(np.median(np.linalg.norm(a1, axis=1) / (np.linalg.norm(a0, axis=1) + 1e-6)), 0.9, 1.1))
                box = box.copy(); cx, cy = box[0] + box[2] / 2 + mv[0], box[1] + box[3] / 2 + mv[1]
                box[2] *= sc_; box[3] *= sc_; box[0] = cx - box[2] / 2; box[1] = cy - box[3] / 2
                lm = (lm - lm.mean(0)) * sc_ + lm.mean(0) + mv
                pl["flow"][fi] = {"box": box.tolist(), "lm": lm.tolist(), "ok": int(ok.sum())}
                state[ti] = (nxt.reshape(-1, 2)[ok].astype(np.float32), box, lm)
            else:
                pl["flow"][fi] = None   # flow lost
    prev = g

# ---- assemble per-frame shapes, drift-correct, smooth, write B###.json
bdir = os.path.join(P, "30_elements/blur"); os.makedirs(bdir, exist_ok=True)
existing = [x[:-5] for x in os.listdir(bdir) if x.startswith("B") and x.endswith(".json")]
# a re-run on the same span retires the previous automatic tracks (ids are never reused; files are kept, "retired": true)
for bid0 in existing:
    j0 = json.load(open(os.path.join(bdir, bid0 + ".json")))
    if j0.get("f") == a.f and j0.get("target") == "stranger_face" and not j0.get("retired") and not j0.get("manual") \
            and j0["raw_range"][0] < e and j0["raw_range"][1] > a.s:
        j0["retired"] = True; j0["retired_why"] = "re-run of blur_track on %.2f-%.2f" % (a.s, e)
        PR.save("30_elements/blur/%s.json" % bid0, j0, schema="blur/1", made_by="eb-privacy"); print("retired", bid0)
made = []
for (k, tr), pl in zip(targets, plan):
    first, last = pl["first"], pl["last"]
    end = min(N - 1, last + pad)
    seq, gaps, cur_gap = [], [], []
    for fi in range(first, end + 1):
        if fi in pl["have"]:
            d = pl["have"][fi]; seq.append([fi, np.array(d["box"]), np.array(d["lm"]), "det"])
            if cur_gap: gaps.append(cur_gap); cur_gap = []
        elif fi > last:
            # end pad: HOLD the last detected shape (+15%), no flow - flow on a face leaving the frame drifted onto the wall
            # above a passer-by's head (Sakura F31 18.3 s)
            # ... moved at the speed of the last detections (constant velocity; a scooter rider crosses 30 px/frame)
            d = pl["have"][last]; b0 = np.array(d["box"], float); cx, cy = b0[0] + b0[2] / 2, b0[1] + b0[3] / 2
            ks = sorted(k_ for k_ in pl["have"] if k_ <= last)[-6:]
            if len(ks) >= 2:
                bA, bB = pl["have"][ks[0]]["box"], pl["have"][ks[-1]]["box"]
                vx = (bB[0] + bB[2] / 2 - bA[0] - bA[2] / 2) / (ks[-1] - ks[0]); vy = (bB[1] + bB[3] / 2 - bA[1] - bA[3] / 2) / (ks[-1] - ks[0])
            else: vx = vy = 0.0
            dx, dy = vx * (fi - last), vy * (fi - last); cx += dx; cy += dy
            b0[2] *= 1.15; b0[3] *= 1.15; b0[0] = cx - b0[2] / 2; b0[1] = cy - b0[3] / 2
            seq.append([fi, b0, np.array(d["lm"], float) + [dx, dy], "pad"])
        elif pl["flow"].get(fi):
            fl = pl["flow"][fi]; seq.append([fi, np.array(fl["box"]), np.array(fl["lm"]), "flow"])
            cur_gap.append(fi)
        else:
            seq.append([fi, None, None, "lost"]); cur_gap.append(fi)
    # drift correction + fill of lost frames inside gaps: linear blend toward the next detection
    idx = {r[0]: j for j, r in enumerate(seq)}
    for g_ in gaps:
        a0, a1 = g_[0] - 1, g_[-1] + 1
        if a0 not in idx or a1 not in idx: continue
        A, B = seq[idx[a0]], seq[idx[a1]]
        lastflow = None
        for fi in g_:
            r = seq[idx[fi]]; w = (fi - a0) / (a1 - a0)
            if r[1] is None:   # lost: plain interpolation between the two detections (box grown 15% for safety)
                r[1] = A[1] * (1 - w) + B[1] * w; r[2] = A[2] * (1 - w) + B[2] * w
                cx, cy = r[1][0] + r[1][2] / 2, r[1][1] + r[1][3] / 2; r[1][2] *= 1.15; r[1][3] *= 1.15
                r[1][0] = cx - r[1][2] / 2; r[1][1] = cy - r[1][3] / 2; r[3] = "interp"
        # flow drift: error at the end of the gap distributed along it
        fl_end = seq[idx[g_[-1]]]
        if fl_end[3] == "flow":
            err = (B[1][:2] + B[1][2:] / 2) - (fl_end[1][:2] + fl_end[1][2:] / 2)
            for fi in g_:
                r = seq[idx[fi]]
                if r[3] == "flow":
                    w = (fi - a0) / (a1 - a0); r[1] = r[1].copy(); r[1][:2] += err * w; r[2] = r[2] + err * w
    # anything still unknown (flow lost outside a bounded gap): hold the nearest known shape, grown 15%
    known = [j for j, r in enumerate(seq) if r[1] is not None]
    for j, r in enumerate(seq):
        if r[1] is None:
            n_ = min(known, key=lambda q: abs(q - j)); b0 = seq[n_][1].copy(); cx, cy = b0[0] + b0[2] / 2, b0[1] + b0[3] / 2
            b0[2] *= 1.15; b0[3] *= 1.15; b0[0] = cx - b0[2] / 2; b0[1] = cy - b0[3] / 2
            r[1], r[2], r[3] = b0, seq[n_][2].copy(), "interp"
    # temporal smoothing of box + landmarks (sigma 1.5 frames at 30 fps-equivalent)
    B_ = np.array([np.r_[r[1], r[2].reshape(-1)] for r in seq], float)
    sig = 1.5 * fps / 30.0; R = int(3 * sig) + 1
    if len(B_) > 2 * R:
        kern = np.exp(-0.5 * (np.arange(-R, R + 1) / sig) ** 2); kern /= kern.sum()
        Bp = np.pad(B_, ((R, R), (0, 0)), mode="edge")
        B_ = np.stack([np.convolve(Bp[:, c], kern, mode="valid") for c in range(B_.shape[1])], 1)
    keys = []; dropped = 0
    for r, b in zip(seq, B_):
        poly = plib.face_poly(b[:4], b[4:].reshape(5, 2))
        # she is never blurred: a frame where this polygon would cover a face the embedding calls model/friend is dropped
        pb = plib.poly_box(poly)
        if any(m["who"] in ("model", "friend") and m["box"][3] >= 24 and
               iou(pb, m["box"]) * (pb[2] * pb[3] + m["box"][2] * m["box"][3]) / (1 + iou(pb, m["box"])) > 0.3 * m["box"][2] * m["box"][3]
               for m in frames[r[0]]["d"]):
            dropped += 1; continue
        keys.append({"t": frames[r[0]]["t"], "poly": poly, "src": r[3]})
    longest = max([len(g_) for g_ in gaps] + [0]) / fps
    lost = sum(1 for r in seq if r[3] == "interp")
    run, interp_run = 0, 0
    for r in seq:
        run = run + 1 if r[3] == "interp" else 0; interp_run = max(interp_run, run)
    holds = longest <= D["max_flow_gap_s"] and interp_run / fps <= D["max_interp_gap_s"]
    bid = E.new_id("B", existing + made); made.append(bid)
    det_frames = sum(1 for r in seq if r[3] == "det")
    doc = {"clip": None, "f": a.f, "raw_range": [round(frames[first]["t"], 3), round(frames[end]["t"], 3)], "target": "stranger_face",
           "size": [W, H], "rot": K, "fps": fps, "video": os.path.relpath(vid, P), "track": keys, "style": "contour_strong",
           "coverage_pct": None, "holds": holds, "uncertain_identity": report[k]["uncertain"],
           "stats": {"frames": len(seq), "det": det_frames, "flow": sum(1 for r in seq if r[3] == "flow"),
                     "interp_no_flow": lost, "dropped_model_overlap": dropped, "longest_interp_s": round(interp_run / fps, 3), "pad": sum(1 for r in seq if r[3] == "pad"), "longest_gap_s": round(longest, 3),
                     "h_max_px": round(max(d["box"][3] for d in tr["det"]), 1), "clear_frames": sum(d["clear"] for d in tr["det"])},
           "note": "coverage_pct is written by the critic (c_face), not by the maker" + ("" if holds else
                   "; NOT HOLDING: hole %.2fs (limit %.2fs) / no-flow run %.2fs (limit %.2fs) - r7: replace the shot or cut around it"
                   % (longest, D["max_flow_gap_s"], interp_run / fps, D["max_interp_gap_s"]))}
    PR.save("30_elements/blur/%s.json" % bid, doc, schema="blur/1", made_by="eb-privacy")
    print(bid, a.f, doc["raw_range"], doc["stats"], "HOLDS" if holds else "NOT HOLDING", flush=True)

cache = os.path.join(P, "50_build/cache/privacy"); os.makedirs(cache, exist_ok=True)
json.dump({"f": a.f, "s": a.s, "e": e, "fps": fps, "rot": K, "size": [W, H], "blur_ids": made, "tracks": report,
           "frames": [{"t": fr["t"], "d": [{"box": [round(v, 1) for v in d["box"]], "score": round(d["score"], 3), "sharp": round(d["sharp"], 1),
                                            "who": d["who"], "sim": None if d["sim"] is None else round(d["sim"], 3), "clear": d["clear"]}
                                           for d in fr["d"]]} for fr in frames]},
          open(os.path.join(cache, "%s_%06.2f_%06.2f.faces.json" % (a.f, a.s, e)), "w"))
# review sheet: one crop per blur track (sharpest clear detection) so the agent confirms "stranger, not her/friend/print"
ims = []
want = {}
for bid, (k, tr) in list(zip(made, targets)) + [("k%d-NOFACE" % k, (k, tr)) for k, tr in rejected] + [("k%d-UNSURE" % k, (k, tr)) for k, tr in unsure]:
    best = max(zip(tr["fi"], tr["det"]), key=lambda r: (r[1]["clear"], r[1]["sharp"] * min(r[1]["box"][3], 120)))
    want.setdefault(best[0], []).append((bid, best[1]["box"], report[k]))
for fi, (i, t, f) in enumerate(plib.read_frames(vid, a.s, e, k=K)):
    for bid, (x, y, w, h), rep in want.get(fi, []):
        m = int(h * 0.5); cr = f[max(0, int(y) - m):int(y + h) + m, max(0, int(x) - m):int(x + w) + m]
        if cr.size == 0: continue
        cr = cv2.resize(cr, (180, 180)); cv2.putText(cr, "%s %.1fs h%d" % (bid, t, h), (3, 14), 0, 0.45, (0, 255, 255), 1)
        cv2.putText(cr, "sim %s%s" % (rep["sim_med"], " ?" if rep["uncertain"] else ""), (3, 174), 0, 0.45, (0, 0, 255) if rep["uncertain"] else (0, 255, 0), 1)
        ims.append(cr)
    if fi > max(want or [0]): break
if ims:
    cols = 8; ims += [np.zeros_like(ims[0])] * ((-len(ims)) % cols)
    sp = os.path.join(cache, "%s_%06.2f_%06.2f.review.jpg" % (a.f, a.s, e))
    cv2.imwrite(sp, np.vstack([np.hstack(ims[i:i + cols]) for i in range(0, len(ims), cols)])); print("review sheet", sp)
print("made", made, "| %.1fs total" % (time.time() - t0))
