#!/usr/bin/env python3
"""scan.py - sample a render and run Apple Vision on every sampled frame (OCR + faces + people + hands + salient objects).
Result: <cache>/scan_<key>.jsonl, one line per frame {"t","n","why","text":[...],"faces":[...],...}. Re-runs reuse the cache.

Sampling (lesson x_4: 1 fps misses ghosts): every frame on a 1/fps grid (default 2 fps) + the frame 0.2 s after every cut.
Cuts come from timeline.json ("cuts") when given, else are auto-detected with ffmpeg scene score (>0.3 on a 320 px copy).

  python scan.py VIDEO --cache DIR [--fps 2] [--cuts auto|none|timeline.json] [--start S --end E] [--workers 4]
"""
import argparse, hashlib, json, os, re, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))


def probe(v):
    o = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json", v],
                                  capture_output=True, text=True).stdout)
    s = o["streams"][0]; a, b = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]), "fps": float(a) / float(b), "dur": float(o["format"]["duration"])}


def video_key(v):
    st = os.stat(v); h = hashlib.sha1()
    with open(v, "rb") as f: h.update(f.read(1 << 20))
    h.update(("%d %d" % (st.st_size, int(st.st_mtime))).encode())
    return h.hexdigest()[:16]


def auto_cuts(v, start, end, thr=0.3):
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-threads", "4", "-hwaccel", "videotoolbox", "-ss", str(start), "-to", str(end),
           "-i", v, "-vf", "scale=320:-2,select='gt(scene,%s)',showinfo" % thr, "-an", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    return [round(start + float(m), 3) for m in re.findall(r"pts_time:([0-9.]+)", err)]


def frame_plan(meta, start, end, fps, cuts):
    f = meta["fps"]; step = max(1, round(f / fps)); n0, n1 = int(round(start * f)), int(round(end * f))
    want = {n: "grid" for n in range(n0 - n0 % step + (step if n0 % step else 0), n1, step)}
    for c in cuts:
        n = int(round((c + 0.2) * f))
        if n0 <= n < n1: want.setdefault(n, "cut+0.2")
    return dict(sorted(want.items()))


def frames(v, meta, plan, step):
    """Decode with VideoToolbox once, keep grid frames (n % step == 0) + cut frames via one select filter, pipe raw BGR.
    plan = sorted frame numbers (absolute); seek lands on a grid multiple so n%step stays aligned."""
    ns = sorted(plan)
    if not ns: return
    f = meta["fps"]; n0 = ns[0] - ns[0] % step
    extra = [n - n0 for n in ns if n % step]
    def tree(terms):   # balanced sum: ffmpeg's expression parser fails on long flat '+' chains (>~100 terms)
        if len(terms) == 1: return terms[0]
        m = len(terms) // 2; return "(%s+%s)" % (tree(terms[:m]), tree(terms[m:]))
    expr = tree(["not(mod(n\\,%d))" % step] + ["eq(n\\,%d)" % r for r in extra])
    W, H = meta["w"], meta["h"]
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-hwaccel", "videotoolbox", "-ss", "%.4f" % (n0 / f),
           "-i", v, "-vf", "select='%s'" % expr, "-fps_mode", "passthrough", "-an", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 3 * 2)
    size = W * H * 3
    want = set(ns); nmax = ns[-1]
    # what the select filter will emit, in order (grid from n0 up to the last wanted frame + cut extras)
    emitted = sorted(set(range(n0, nmax + 1, step)) | set(ns))
    try:
        for n in emitted:
            buf = p.stdout.read(size)
            if len(buf) < size: break
            if n in want: yield n, np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    finally:
        p.stdout.close(); p.kill(); p.wait()


def _work(args):
    n, t, why, img = args
    sys.path.insert(0, HERE); import vision, cv2
    d = vision.detect(img, faces=False, people=False, hands=False, salient=False)   # OCR at full size
    H, W = img.shape[:2]; s = 960.0 / W
    sm = cv2.resize(img, (960, int(round(H * s))), interpolation=cv2.INTER_AREA)
    d2 = vision.detect(sm, ocr=False)                                                  # spatial at 960 px (same boxes, 5x faster)
    for k in ("faces", "people", "hands", "salient"):
        d[k] = [dict(o, b=[round(x / s, 1) for x in o["b"]]) for o in d2[k]]
    d.update({"n": n, "t": round(t, 3), "why": why})
    return d


def scan(video, cache, fps=2.0, cuts="auto", start=0.0, end=None, workers=4, log=print):
    meta = probe(video); end = min(end or meta["dur"], meta["dur"])
    if cuts == "none": cut_list = []
    elif cuts == "auto": cut_list = auto_cuts(video, start, end)
    else: cut_list = [c for c in json.load(open(cuts)).get("cuts", []) if start <= c < end]
    plan = frame_plan(meta, start, end, fps, cut_list)
    os.makedirs(cache, exist_ok=True)
    key = "%s_%s_%.0f-%.0f_fps%g" % (video_key(video), cuts if cuts in ("auto", "none") else "tl", start, end, fps)
    out = os.path.join(cache, "scan_%s.jsonl" % key)
    done = {}
    if os.path.exists(out):
        for l in open(out):
            try: d = json.loads(l); done[d["n"]] = d
            except Exception: pass
    todo = {n: w for n, w in plan.items() if n not in done}
    t0 = time.time()
    if todo:
        from multiprocessing import Pool
        step = max(1, round(meta["fps"] / fps))
        jobs = ((n, n / meta["fps"], todo[n], img.copy()) for n, img in frames(video, meta, todo, step))
        with open(out, "a") as fo, Pool(workers) as pool:
            for i, d in enumerate(pool.imap(_work, jobs, chunksize=2)):
                fo.write(json.dumps(d, ensure_ascii=False) + "\n"); done[d["n"]] = d
                if i % 100 == 0: log("  scanned %d/%d frames (%.0fs)" % (i, len(todo), time.time() - t0))
    rows = [done[n] for n in sorted(done) if n in plan]
    missing = [n for n in plan if n not in done]
    if missing: log("WARNING: %d of %d planned frames were not scanned (first missing t=%.2f)" % (len(missing), len(plan), missing[0] / meta["fps"]))
    return {"missing": len(missing), "planned": len(plan), "meta": meta, "start": start, "end": end, "cuts": cut_list, "frames": rows, "cache": out,
            "secs": round(time.time() - t0, 1), "new_frames": len(todo)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--cache", required=True)
    ap.add_argument("--fps", type=float, default=2.0); ap.add_argument("--cuts", default="auto")
    ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float); ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    r = scan(a.video, a.cache, a.fps, a.cuts, a.start, a.end, a.workers)
    print("frames %d (new %d) in %.1fs, cuts %d -> %s" % (len(r["frames"]), r["new_frames"], r["secs"], len(r["cuts"]), r["cache"]))
