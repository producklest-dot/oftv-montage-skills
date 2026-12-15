#!/usr/bin/env python3
"""surface.py - track a planar surface, a point, or her hand through a clip so an overlay sticks.

Usage:
  surface.py <clip> --range S E --out track.json --mode plane --quad x1,y1,x2,y2,x3,y3,x4,y4 [--matte <matte dir>]
  surface.py <clip> --range S E --out track.json --mode point --point x,y [--radius 120] [--matte <dir>]
  surface.py <clip> --range S E --out track.json --mode hand [--which Left|Right|any]
  [--preview]   writes track_preview.mp4 next to the json (quad / point / hand drawn on the plate)

Coordinates: pixels of the decoded clip (after rotation), in the FIRST frame of the range (= reference frame).
Output track/1 json: per frame {"i","t","H" (3x3 ref->frame, plane/point), "quad", "pt", "inliers", "step_err_px", "drift_px"}
or (hand) {"i","t","ok","palm":[x,y],"angle_deg","scale_px","lm":[[x,y]*21]}. Summary in "quality".
"""
import argparse, json, os, sys
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

WORK_W = 1280   # tracking resolution (features are stable here; result scaled back to clip px)


def _mask_from_matte(matte_dir, i, size):
    if not matte_dir: return None
    p = os.path.join(matte_dir, "alpha", "%06d.png" % i)
    if not os.path.exists(p): return None
    a = cv2.resize(cv2.imread(p, 0), size)
    return cv2.dilate((a > 60).astype(np.uint8), np.ones((15, 15), np.uint8))


def track_plane(clip, s, e, quad, matte_dir=None, verify_every=10):
    info = C.probe(clip); W, Hh = info["w"], info["h"]
    k = WORK_W / float(W); ws = (WORK_W, int(round(Hh * k)))
    q0 = np.array(quad, np.float32).reshape(4, 2) * k
    sift = cv2.SIFT_create(1500)
    bf = cv2.BFMatcher(cv2.NORM_L2)
    rows, Hcum, prev, pts = [], np.eye(3), None, None
    corr, corr_n = None, 0   # pending drift correction, spread over several frames (no visible pop)
    ref_g = ref_kp = ref_des = None

    def region_mask(qcur, shape, person):
        m = np.zeros(shape, np.uint8)
        c = qcur.mean(0); big = (qcur - c) * 1.35 + c       # a bit around the quad: more texture, RANSAC drops off-plane points
        cv2.fillConvexPoly(m, big.astype(np.int32), 1)
        if person is not None: m[person > 0] = 0
        return m

    for i, rgb in enumerate(C.read_frames(clip, s, e, ws)):
        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        person = _mask_from_matte(matte_dir, i, ws)
        step_err, inl, drift = None, 0, None
        if prev is None:
            ref_g = g
            m = region_mask(q0, g.shape, person)
            ref_kp, ref_des = sift.detectAndCompute(g, m)
            pts = cv2.goodFeaturesToTrack(g, 400, 0.01, 7, mask=m)
        else:
            nxt, stt, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None, winSize=(21, 21), maxLevel=3)
            back, st2, _ = cv2.calcOpticalFlowPyrLK(g, prev, nxt, None, winSize=(21, 21), maxLevel=3)
            good = (stt[:, 0] == 1) & (st2[:, 0] == 1) & (np.linalg.norm(back - pts, axis=2)[:, 0] < 1.0)
            if person is not None:
                xy = nxt[:, 0].astype(int)
                inside = (xy[:, 0] >= 0) & (xy[:, 1] >= 0) & (xy[:, 0] < ws[0]) & (xy[:, 1] < ws[1])
                good &= inside
                good[inside] &= person[xy[inside, 1], xy[inside, 0]] == 0
            p0, p1 = pts[good], nxt[good]
            if len(p0) >= 8:
                Hs, msk = cv2.findHomography(p0, p1, cv2.RANSAC, 2.0)
                if Hs is not None:
                    inl = int(msk.sum())
                    proj = cv2.perspectiveTransform(p0[msk[:, 0] == 1], Hs)
                    step_err = float(np.median(np.linalg.norm(proj - p1[msk[:, 0] == 1], axis=2))) / k
                    Hcum = Hs @ Hcum
                    pts = p1[msk[:, 0] == 1].reshape(-1, 1, 2)
            # drift check / correction against the reference frame (independent of the chain)
            if i % verify_every == 0 and ref_des is not None:
                qcur = cv2.perspectiveTransform(q0[None], Hcum)[0]
                kp, des = sift.detectAndCompute(g, region_mask(qcur, g.shape, person))
                if des is not None and len(kp) > 10:
                    mt = [a for a, b in bf.knnMatch(ref_des, des, k=2) if a.distance < 0.75 * b.distance] if len(des) > 1 else []
                    if len(mt) >= 15:
                        A = np.float32([ref_kp[m.queryIdx].pt for m in mt]); B = np.float32([kp[m.trainIdx].pt for m in mt])
                        Hd, md = cv2.findHomography(A, B, cv2.RANSAC, 3.0)
                        if Hd is not None and md.sum() >= 25:
                            pin = cv2.perspectiveTransform(A[md[:, 0] == 1][None], Hd)[0]
                            rep = float(np.median(np.linalg.norm(pin - B[md[:, 0] == 1], axis=1)))
                            qd = cv2.perspectiveTransform(q0[None], Hd)[0]
                            drift = float(np.max(np.linalg.norm(qd - qcur, axis=1))) / k
                            if drift > 1.5 and rep < 1.5:  # trustworthy re-match: walk the chain back over 10 frames
                                corr, corr_n = (qd - qcur) / 10.0, 10
            if corr_n > 0:
                qcur = cv2.perspectiveTransform(q0[None], Hcum)[0]
                Hcum = cv2.getPerspectiveTransform(q0, (qcur + corr).astype(np.float32)).astype(np.float64)
                corr_n -= 1
            if len(pts) < 60:
                qcur = cv2.perspectiveTransform(q0[None], Hcum)[0]
                newp = cv2.goodFeaturesToTrack(g, 400, 0.01, 7, mask=region_mask(qcur, g.shape, person))
                if newp is not None: pts = np.vstack([pts.reshape(-1, 1, 2), newp]).astype(np.float32)
        S = np.diag([1 / k, 1 / k, 1.0]); Sinv = np.diag([k, k, 1.0])
        Hfull = S @ Hcum @ Sinv
        quadf = cv2.perspectiveTransform(np.array(quad, np.float32).reshape(1, 4, 2), Hfull)[0]
        rows.append({"i": i, "t": round(s + i / info["fps"], 3), "H": [[round(v, 6) for v in r] for r in Hfull.tolist()],
                     "quad": [[round(float(x), 1), round(float(y), 1)] for x, y in quadf], "pt": [round(float(quadf[:, 0].mean()), 1), round(float(quadf[:, 1].mean()), 1)],
                     "inliers": inl, "step_err_px": None if step_err is None else round(step_err, 3), "drift_px": None if drift is None else round(drift, 2)})
        prev = g
    se = [r["step_err_px"] for r in rows if r["step_err_px"] is not None]
    dr = [r["drift_px"] for r in rows if r["drift_px"] is not None]
    lost = sum(1 for r in rows[1:] if r["inliers"] < 8)
    jumps = [float(np.linalg.norm(np.subtract(rows[j]["pt"], rows[j - 1]["pt"]))) for j in range(1, len(rows))]
    mot = [np.linalg.norm(np.subtract(rows[j]["pt"], rows[j - 1]["pt"])) for j in range(1, len(rows))]
    return info, rows, {"step_err_median_px": round(float(np.median(se)), 3) if se else None,
                        "step_err_p95_px": round(float(np.percentile(se, 95)), 3) if se else None,
                        "drift_max_px": round(max(dr), 2) if dr else None,
                        "max_frame_step_px": round(max(jumps), 2) if jumps else 0.0, "drift_checks": len(dr), "lost_frames": lost,
                        "camera_motion_px_per_frame": round(float(np.mean(mot)), 2) if mot else 0.0,
                        "camera_motion_total_px": round(float(np.linalg.norm(np.subtract(rows[-1]["pt"], rows[0]["pt"]))), 1)}


def _fit(model, A, B):
    """A -> B transform as 3x3 + inlier mask. translation = median shift (robust), similarity = partial affine (RANSAC),
    homography = full perspective (RANSAC). Fewer DOF = less jitter: a small point patch cannot carry a stable perspective."""
    if len(A) < 6: return None, None
    if model == "translation":
        d = B - A; med = np.median(d, axis=0); r = np.linalg.norm(d - med, axis=1)
        inl = r < max(0.6, 2.5 * float(np.median(r)) + 0.2)
        if inl.sum() < 6: return None, None
        med = d[inl].mean(axis=0); M = np.eye(3); M[0, 2], M[1, 2] = med
        return M, inl
    if model == "similarity":
        M2, msk = cv2.estimateAffinePartial2D(A, B, method=cv2.RANSAC, ransacReprojThreshold=1.0, maxIters=4000, confidence=0.999, refineIters=20)
        if M2 is None: return None, None
        return np.vstack([M2, [0, 0, 1]]), msk[:, 0] == 1
    Hs, msk = cv2.findHomography(A, B, cv2.RANSAC, 1.5)
    if Hs is None: return None, None
    return Hs, msk[:, 0] == 1


def track_ref(clip, s, e, quad, matte_dir=None, model="similarity", verify_every=15):
    """Round 3 (2026-11-22, eb-motion/eb-vfx tremble + drift fix): every frame is tracked AGAINST THE REFERENCE FRAME
    (KLT ref -> frame with the previous solution as the initial guess, forward-backward checked < 0.5 px), not chained frame
    to frame, so there is no accumulated drift (round-2 chain drifted 12-37 px over 4-6 s). Model: translation / similarity
    (default for point tracks: 4 DOF, no perspective wobble) / homography (plane). Only when fewer than 12 reference points
    survive, one chained step is taken and the reference is re-seeded on that frame (counted in quality.reseeds)."""
    info = C.probe(clip); W, Hh = info["w"], info["h"]
    k = WORK_W / float(W); ws = (WORK_W, int(round(Hh * k)))
    q0 = np.array(quad, np.float32).reshape(4, 2) * k
    rows = []; ref_g = None; ref_pts = None; prev_g = None
    Hbase = np.eye(3); Hrel = np.eye(3); reseeds = 0
    sift = cv2.SIFT_create(1500); bf = cv2.BFMatcher(cv2.NORM_L2); ref_kp = ref_des = None
    lk = dict(winSize=(31, 31), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 0.005))
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01)

    def region(qcur, shape, person, grow=1.35):
        m = np.zeros(shape, np.uint8); c = qcur.mean(0); big = (qcur - c) * grow + c
        cv2.fillConvexPoly(m, big.astype(np.int32), 1)
        if person is not None: m[person > 0] = 0
        return m

    def seed(g, qcur, person):
        p = cv2.goodFeaturesToTrack(g, 500, 0.005, 6, mask=region(qcur, g.shape, person), blockSize=7)
        if p is None: return np.zeros((0, 1, 2), np.float32)
        return cv2.cornerSubPix(g, p.astype(np.float32), (5, 5), (-1, -1), crit)

    for i, rgb in enumerate(C.read_frames(clip, s, e, ws)):
        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        person = _mask_from_matte(matte_dir, i, ws)
        step_err, inl, drift = None, 0, None
        if ref_g is None:
            ref_g = g; ref_pts = seed(g, q0, person); inl = len(ref_pts)
            ref_kp, ref_des = sift.detectAndCompute(g, region(q0, g.shape, person))
        else:
            M = None
            if len(ref_pts) >= 12:
                guess = cv2.perspectiveTransform(ref_pts, Hrel).astype(np.float32)
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(ref_g, g, ref_pts, guess.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                back, st2, _ = cv2.calcOpticalFlowPyrLK(g, ref_g, nxt, ref_pts.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                good = (st[:, 0] == 1) & (st2[:, 0] == 1) & (np.linalg.norm(back - ref_pts, axis=2)[:, 0] < 0.5)
                if person is not None:
                    xy = nxt[:, 0].astype(int)
                    inside = (xy[:, 0] >= 0) & (xy[:, 1] >= 0) & (xy[:, 0] < ws[0]) & (xy[:, 1] < ws[1])
                    good &= inside; good[inside] &= person[xy[inside, 1], xy[inside, 0]] == 0
                if good.sum() >= 12:
                    A, B = ref_pts[good][:, 0], nxt[good][:, 0]
                    M, msk = _fit(model, A, B)
                    if M is not None:
                        Hrel = M; inl = int(msk.sum())
                        proj = cv2.perspectiveTransform(A[msk][None].astype(np.float32), M)[0]
                        step_err = float(np.median(np.linalg.norm(proj - B[msk], axis=1))) / k
            if M is None and prev_g is not None:                     # one chained step, then re-seed the reference here
                Hc_prev = Hrel @ Hbase
                p_prev = seed(prev_g, cv2.perspectiveTransform(q0[None], Hc_prev)[0], None)
                if len(p_prev) >= 8:
                    n2, s2, _ = cv2.calcOpticalFlowPyrLK(prev_g, g, p_prev, None, **lk)
                    ok = s2[:, 0] == 1
                    Ms, mm = _fit(model, p_prev[ok][:, 0], n2[ok][:, 0])
                    if Ms is not None:
                        Hbase = Ms @ Hc_prev; Hrel = np.eye(3); inl = int(mm.sum()); reseeds += 1
                        ref_g = g; ref_pts = seed(g, cv2.perspectiveTransform(q0[None], Hbase)[0], person)
        Hc = Hrel @ Hbase
        if i and i % verify_every == 0 and ref_des is not None:      # independent SIFT re-match to the FIRST frame (report only)
            qcur = cv2.perspectiveTransform(q0[None], Hc)[0]
            kp, des = sift.detectAndCompute(g, region(qcur, g.shape, person))
            if des is not None and len(kp) > 10 and len(des) > 1:
                mt = [a_ for a_, b_ in bf.knnMatch(ref_des, des, k=2) if a_.distance < 0.75 * b_.distance]
                if len(mt) >= 15:
                    A2 = np.float32([ref_kp[m_.queryIdx].pt for m_ in mt]); B2 = np.float32([kp[m_.trainIdx].pt for m_ in mt])
                    Hd, md = _fit(model, A2, B2)
                    if Hd is not None and md.sum() >= 15:
                        qd = cv2.perspectiveTransform(q0[None], Hd)[0]
                        drift = float(np.max(np.linalg.norm(qd - qcur, axis=1))) / k
        Sm = np.diag([1 / k, 1 / k, 1.0]); Si = np.diag([k, k, 1.0]); Hfull = Sm @ Hc @ Si
        quadf = cv2.perspectiveTransform(np.array(quad, np.float32).reshape(1, 4, 2), Hfull)[0]
        rows.append({"i": i, "t": round(s + i / info["fps"], 3), "H": [[round(v, 7) for v in r] for r in Hfull.tolist()],
                     "quad": [[round(float(x), 2), round(float(y), 2)] for x, y in quadf], "pt": [round(float(quadf[:, 0].mean()), 2), round(float(quadf[:, 1].mean()), 2)],
                     "inliers": inl, "step_err_px": None if step_err is None else round(step_err, 3), "drift_px": None if drift is None else round(drift, 2)})
        prev_g = g
    se = [r["step_err_px"] for r in rows if r["step_err_px"] is not None]
    dr = [r["drift_px"] for r in rows if r["drift_px"] is not None]
    lost = sum(1 for r in rows[1:] if r["inliers"] < 8)
    mot = [float(np.linalg.norm(np.subtract(rows[j]["pt"], rows[j - 1]["pt"]))) for j in range(1, len(rows))]
    pts = np.array([r["pt"] for r in rows]) if rows else np.zeros((1, 2))
    return info, rows, {"model": model, "anchored": True, "reseeds": reseeds,
                        "step_err_median_px": round(float(np.median(se)), 3) if se else None,
                        "step_err_p95_px": round(float(np.percentile(se, 95)), 3) if se else None,
                        "drift_max_px": round(max(dr), 2) if dr else None,
                        "max_frame_step_px": round(max(mot), 2) if mot else 0.0, "drift_checks": len(dr), "lost_frames": lost,
                        "camera_motion_px_per_frame": round(float(np.mean(mot)), 3) if mot else 0.0,
                        "camera_range_px": round(float(np.max(np.linalg.norm(pts - pts[0], axis=1))), 2),
                        "camera_motion_total_px": round(float(np.linalg.norm(pts[-1] - pts[0])), 1)}


def track_hand(clip, s, e, which="any"):
    import mediapipe as mp
    from mediapipe.tasks import python as mpt
    from mediapipe.tasks.python import vision as mpv
    det = mpv.HandLandmarker.create_from_options(mpv.HandLandmarkerOptions(
        base_options=mpt.BaseOptions(model_asset_path="/Volumes/CLAUDE/2_Apps/_resources/models/mediapipe/hand_landmarker.task"),
        running_mode=mpv.RunningMode.VIDEO, num_hands=2, min_hand_detection_confidence=0.4, min_tracking_confidence=0.4))
    info = C.probe(clip); W, H = info["w"], info["h"]
    ws = (WORK_W, int(round(H * WORK_W / W))); k = W / float(WORK_W)
    rows = []
    for i, rgb in enumerate(C.read_frames(clip, s, e, ws)):
        r = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), int(1000 * i / info["fps"]))
        best = None
        for lm, hd in zip(r.hand_landmarks, r.handedness):
            name = hd[0].category_name
            if which != "any" and name != which: continue
            if best is None or hd[0].score > best[2]: best = (lm, name, hd[0].score)
        row = {"i": i, "t": round(s + i / info["fps"], 3), "ok": best is not None}
        if best:
            L = np.array([[p.x * ws[0] * k, p.y * ws[1] * k] for p in best[0]])
            palm = L[[0, 5, 9, 13, 17]].mean(0)
            v = L[9] - L[0]
            row.update({"hand": best[1], "score": round(best[2], 3), "palm_raw": [round(palm[0], 1), round(palm[1], 1)],
                        "angle_raw": round(float(np.degrees(np.arctan2(v[1], v[0]))), 2), "scale_raw": round(float(np.linalg.norm(v)), 1),
                        "lm": [[round(x, 1), round(y, 1)] for x, y in L]})
        rows.append(row)
    # fill short gaps + smooth (centred moving average over 5 frames); jitter = raw vs smooth residual
    ok = np.array([r["ok"] for r in rows])
    out_q = {"detected_ratio": round(float(ok.mean()), 3) if len(ok) else 0.0}
    if ok.sum() >= 2:
        idx = np.arange(len(rows)); good = idx[ok]
        def interp(key, j=None):
            v = np.array([r[key] if j is None else r[key][j] for r in rows if r["ok"]], float)
            return np.interp(idx, good, v)
        px, py, an, sc = interp("palm_raw", 0), interp("palm_raw", 1), interp("angle_raw"), interp("scale_raw")
        ker = np.ones(5) / 5
        sm = lambda x: np.convolve(np.pad(x, 2, mode="edge"), ker, mode="valid")
        spx, spy, san, ssc = sm(px), sm(py), sm(an), sm(sc)
        gaps = 0
        for j, r in enumerate(rows):
            near = np.min(np.abs(good - j))
            r["palm"] = [round(spx[j], 1), round(spy[j], 1)]; r["angle_deg"] = round(san[j], 2); r["scale_px"] = round(ssc[j], 1)
            r["filled"] = (not r["ok"]) and near <= 5
            if not r["ok"] and near > 5: r["palm"] = None; gaps += 1
        res = np.hypot(px - spx, py - spy)[ok]
        out_q.update({"jitter_px_median": round(float(np.median(res)), 2), "jitter_px_p95": round(float(np.percentile(res, 95)), 2), "unfilled_frames": gaps})
    return info, rows, out_q


def preview(clip, s, e, rows, mode, out_mp4):
    info = C.probe(clip); W, H = info["w"], info["h"]; ws = (1280, int(round(H * 1280 / W))); k = 1280 / W
    wr = C.Writer(out_mp4, ws[0], ws[1], info["fps"])
    for i, rgb in enumerate(C.read_frames(clip, s, e, ws)):
        im = rgb.copy(); r = rows[min(i, len(rows) - 1)]
        if mode in ("plane", "point"):
            cv2.polylines(im, [(np.array(r["quad"]) * k).astype(np.int32)], True, (255, 60, 60), 2)
        elif r.get("palm"):
            cv2.circle(im, (int(r["palm"][0] * k), int(r["palm"][1] * k)), 8, (60, 255, 60), -1)
        wr.write(im)
    wr.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clip"); ap.add_argument("--range", nargs=2, type=float, required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["plane", "point", "hand"], required=True)
    ap.add_argument("--quad"); ap.add_argument("--point"); ap.add_argument("--radius", type=float, default=120)
    ap.add_argument("--matte"); ap.add_argument("--which", default="any"); ap.add_argument("--preview", action="store_true")
    ap.add_argument("--model", choices=["translation", "similarity", "homography"], default=None,
                    help="default: similarity for point, homography for plane")
    ap.add_argument("--legacy", action="store_true", help="round-2 chained KLT tracker (drifts; kept for comparison)")
    a = ap.parse_args(); s, e = a.range
    if a.mode == "hand":
        info, rows, q = track_hand(a.clip, s, e, a.which)
    else:
        if a.mode == "point":
            x, y = map(float, a.point.split(",")); r = a.radius
            quad = [x - r, y - r, x + r, y - r, x + r, y + r, x - r, y + r]
        else:
            quad = list(map(float, a.quad.split(",")))
        if a.legacy:
            info, rows, q = track_plane(a.clip, s, e, quad, a.matte)
        else:
            info, rows, q = track_ref(a.clip, s, e, quad, a.matte, a.model or ("similarity" if a.mode == "point" else "homography"))
    data = {"schema": "track/1", "made_by": "eb-vfx/surface.py", "clip": os.path.abspath(a.clip), "range": [s, e], "fps": info["fps"],
            "size": [info["w"], info["h"]], "mode": a.mode, "quality": q, "frames": rows}
    C.save_json(a.out, data)
    if a.preview: preview(a.clip, s, e, rows, a.mode, os.path.splitext(a.out)[0] + "_preview.mp4")
    print(a.mode, "frames", len(rows), json.dumps(q))
