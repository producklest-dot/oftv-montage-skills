#!/usr/bin/env python3
"""Step 2 - measured picture metrics for every raw clip (no judgement here, numbers only).

usage: metrics.py <project> [--only F01,F02] [--force] [--proxy-only]

Per clip -> 50_build/cache/analyst/metrics/F##.json with per-second arrays + clip summary:
  shake   : camera jitter = high-frequency part of the global motion path. Frames decoded at 10 fps, 480 px wide;
            LK optical flow on corners -> partial affine per frame pair -> cumulative x/y path -> minus its 1 s moving
            average -> RMS residual, expressed in % of frame width. (Smooth pans do not count, jitter does.)
  sharp   : variance of the Laplacian on 960 px wide grey frames (1 fps), raw number (calibrate per camera).
  luma    : mean luma 0..255, clip_hi = % pixels >= 250, clip_lo = % pixels <= 5 (1 fps).
  cuts    : hard cuts inside the clip (HSV histogram correlation < 0.55 between 10 fps frames).
  faces   : YuNet face detector at 1 fps on 1080p frames: n faces, heights in px (score >= 0.7).
Source = finished 1080p proxy if present, else raw (decode is scaled by ffmpeg, same geometry; rotation applied).
"""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
import cv2
from common import project, sources, video_for_frames, cache, jsave

YUNET = "/Volumes/CLAUDE/2_Apps/_resources/models/face/face_detection_yunet_2023mar.onnx"


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else default


def frames(path, fps, width, gray=True):
    """Yield frames scaled to `width` (aspect kept) at `fps` via ffmpeg pipe."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation",
                            "-of", "csv=p=0", path], capture_output=True, text=True).stdout.split("\n")[0].split(",")
    w, h = int(probe[0]), int(probe[1])
    rot = 0
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream_side_data=rotation", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    try: rot = int(float(out.split("\n")[0])) if out else 0
    except ValueError: rot = 0
    if abs(rot) in (90, 270): w, h = h, w
    H = int(round(h * width / w / 2) * 2)
    cmd = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-i", path, "-vf", "fps=%s,scale=%d:%d" % (fps, width, H),
           "-f", "rawvideo", "-pix_fmt", "gray" if gray else "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = width * H * (1 if gray else 3)
    while True:
        b = p.stdout.read(n)
        if len(b) < n: break
        a = np.frombuffer(b, np.uint8)
        yield a.reshape(H, width) if gray else a.reshape(H, width, 3)
    p.wait()


def shake_and_cuts(path):
    prev, path_xy, cuts, hprev = None, [[0.0, 0.0]], [], None
    W = 480
    for i, g in enumerate(frames(path, 10, W)):
        hist = cv2.calcHist([g], [0], None, [64], [0, 256]); cv2.normalize(hist, hist)
        if hprev is not None and cv2.compareHist(hprev, hist, cv2.HISTCMP_CORREL) < 0.55:
            cuts.append(round(i / 10.0, 2))
        hprev = hist
        if prev is not None:
            dx = dy = 0.0
            pts = cv2.goodFeaturesToTrack(prev, 200, 0.01, 8)
            if pts is not None and len(pts) >= 8:
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None)
                ok = st.reshape(-1) == 1
                if ok.sum() >= 8:
                    M, _ = cv2.estimateAffinePartial2D(pts[ok], nxt[ok])
                    if M is not None: dx, dy = float(M[0, 2]), float(M[1, 2])
            x, y = path_xy[-1]
            path_xy.append([x + dx, y + dy])
        prev = g
    a = np.array(path_xy)
    k = 10
    if len(a) > k:
        ker = np.ones(k) / k
        sm = np.stack([np.convolve(np.pad(a[:, j], (k // 2, k - 1 - k // 2), mode="edge"), ker, mode="valid") for j in range(2)], 1)
        res = np.linalg.norm(a - sm, axis=1) / W * 100.0
    else:
        res = np.zeros(len(a))
    per_s = [round(float(np.sqrt(np.mean(res[i:i + 10] ** 2))), 3) for i in range(0, len(res), 10)]
    return per_s, cuts


def stills(path, det):
    sharp, luma, hi, lo, faces = [], [], [], [], []
    for img in frames(path, 1, 1920 if det else 960, gray=False):
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        g960 = cv2.resize(g, (960, int(g.shape[0] * 960 / g.shape[1])))
        sharp.append(round(float(cv2.Laplacian(g960, cv2.CV_64F).var()), 1))
        luma.append(round(float(g.mean()), 1))
        hi.append(round(float((g >= 250).mean() * 100), 2)); lo.append(round(float((g <= 5).mean() * 100), 2))
        if det is not None:
            h, w = img.shape[:2]
            det.setInputSize((w, h))
            _, f = det.detect(img)
            faces.append(sorted([int(r[3]) for r in f if r[-1] >= 0.7], reverse=True) if f is not None else [])
    return sharp, luma, hi, lo, faces


def main():
    P = project(sys.argv)
    only = set(arg("--only", "").split(",")) - {""}
    det = cv2.FaceDetectorYN.create(YUNET, "", (1920, 1080), 0.7, 0.3, 50) if os.path.exists(YUNET) else None
    for f in sources(P):
        if only and f["id"] not in only: continue
        out = cache(P, "metrics", f["id"] + ".json")
        if os.path.exists(out) and "--force" not in sys.argv: continue
        src, is_proxy = video_for_frames(P, f)
        if not is_proxy and "--proxy-only" in sys.argv:
            print(f["id"], "skipped: proxy not ready"); continue
        t = time.time()
        shake, cuts = shake_and_cuts(src)
        sharp, luma, hi, lo, faces = stills(src, det)
        summ = {"shake_med": round(float(np.median(shake)), 3) if shake else 0, "shake_p90": round(float(np.percentile(shake, 90)), 3) if shake else 0,
                "sharp_med": round(float(np.median(sharp)), 1) if sharp else 0, "luma_med": round(float(np.median(luma)), 1) if luma else 0,
                "clip_hi_max": max(hi) if hi else 0, "clip_lo_max": max(lo) if lo else 0,
                "max_faces": max((len(x) for x in faces), default=0)}
        jsave(out, {"f": f["id"], "src": os.path.relpath(src, P.root), "proxy": is_proxy, "dur": f["dur"],
                    "per_s": {"shake": shake, "sharp": sharp, "luma": luma, "clip_hi": hi, "clip_lo": lo, "faces": faces},
                    "cuts": cuts, "summary": summ})
        print("%s %s shake_med %.2f p90 %.2f sharp %.0f luma %.0f faces<=%d cuts %s (%.0fs)" % (
            f["id"], "proxy" if is_proxy else "RAW", summ["shake_med"], summ["shake_p90"], summ["sharp_med"], summ["luma_med"], summ["max_faces"], cuts, time.time() - t), flush=True)


if __name__ == "__main__":
    main()
