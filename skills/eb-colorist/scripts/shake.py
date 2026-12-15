#!/usr/bin/env python3
"""Camera shake metric (shared by stab.py and the c_quality critic).

  shake.py <video> [--s 0 --e 10] [--hdr]        prints the metric for any file (raw, proxy, stabilised render)

Method: frames decoded at 640 px wide, 30 fps max (every 2nd frame of 60 fps), grey. Frame-to-frame motion = LK optical flow
on Shi-Tomasi corners + RANSAC partial affine (dx, dy, rotation). Trajectory = cumulative sum. Shake = what is left after a
Gaussian low-pass of the trajectory (sigma 0.3 s): intentional walking / panning is slow, shake is fast.
  shake_pct  = RMS of the high-pass (x,y) residual, in % of frame width        (the number the thresholds use)
  jitter_pct = RMS of frame-to-frame high-pass velocity, % of width per frame   (what the eye sees as "trembling")
  rot_deg    = RMS of the rotational residual
  crop_need_pct = zoom (%) needed to hide the borders if all residual (p98) is removed
"""
import argparse, subprocess, sys, json
import numpy as np, cv2
from scipy.ndimage import gaussian_filter1d

W = 640


def frames(path, s=None, e=None, fps_cap=30, pre_args=(), norm=""):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
                        "-of", "json", path], capture_output=True, text=True).stdout
    st = json.loads(p)["streams"][0]; n, d = st["r_frame_rate"].split("/"); fps = float(n) / float(d)
    args = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", *pre_args]
    if s is not None: args += ["-ss", "%.3f" % s]
    args += ["-i", path]
    if e is not None and s is not None: args += ["-t", "%.3f" % (e - s)]
    step = max(1, int(round(fps / fps_cap)))
    vf = ",".join(x for x in [norm, "select='not(mod(n\\,%d))'" % step, "scale=%d:-2" % W, "format=gray"] if x)
    args += ["-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    raw = subprocess.run(args, capture_output=True).stdout
    # height from aspect after rotation: try common heights
    for h in (360, 1138, 480, 270, 853, 1136, 1137):
        if len(raw) % (W * h) == 0 and len(raw) // (W * h) > 1:
            break
    return np.frombuffer(raw, np.uint8).reshape(-1, h, W), fps / step


def motion(fr):
    out = [(0.0, 0.0, 0.0)]
    prev = fr[0]
    for cur in fr[1:]:
        pts = cv2.goodFeaturesToTrack(prev, 300, 0.01, 12)
        m = None
        if pts is not None and len(pts) > 12:
            nxt, ok, _ = cv2.calcOpticalFlowPyrLK(prev, cur, pts, None, winSize=(21, 21), maxLevel=3)
            g = ok.ravel() == 1
            if g.sum() > 10: m, _ = cv2.estimateAffinePartial2D(pts[g], nxt[g], method=cv2.RANSAC, ransacReprojThreshold=2.0)
        out.append((m[0, 2], m[1, 2], np.degrees(np.arctan2(m[1, 0], m[0, 0]))) if m is not None else (0.0, 0.0, 0.0))
        prev = cur
    return np.array(out)


def measure(path, s=None, e=None, pre_args=(), norm=""):
    fr, fps = frames(path, s, e, pre_args=pre_args, norm=norm)
    if len(fr) < 8: return {"error": "too few frames (%d)" % len(fr)}
    mv = motion(fr); traj = np.cumsum(mv, 0)
    sig = 0.3 * fps
    smooth = gaussian_filter1d(traj, sig, axis=0, mode="nearest")
    res = traj - smooth
    vel = np.diff(res[:, :2], axis=0)
    w = fr.shape[2]
    shake = float(np.sqrt((res[:, 0] ** 2 + res[:, 1] ** 2).mean()) / w * 100)
    jit = float(np.sqrt((vel ** 2).sum(1).mean()) / w * 100)
    rot = float(np.sqrt((res[:, 2] ** 2).mean()))
    p98 = float(np.percentile(np.abs(res[:, :2]), 98))
    pan = float(np.abs(np.diff(smooth[:, :2], axis=0)).mean() / w * 100 * fps)   # intentional motion, % width / s
    return {"shake_pct": round(shake, 3), "jitter_pct": round(jit, 3), "rot_deg": round(rot, 3),
            "crop_need_pct": round(2 * p98 / w * 100, 2), "pan_pct_per_s": round(pan, 2), "frames": int(len(fr)), "fps_used": round(fps, 2)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--s", type=float); ap.add_argument("--e", type=float)
    a = ap.parse_args(); print(json.dumps(measure(a.video, a.s, a.e)))
