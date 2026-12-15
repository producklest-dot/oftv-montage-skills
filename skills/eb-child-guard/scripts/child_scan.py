#!/usr/bin/env python3
"""eb-child-guard / child_scan.py - layer 1 of the child guard (critic c_child): automatic CANDIDATE finder.

Tuned for RECALL: a missed child is the failure, false alarms are fine (an agent looks at every candidate).
Everything runs locally (YOLO11x + CLIP ViT-L/14 + YuNet + SigLIP2 age). No frame ever leaves the Mac.

Modes
  raw     every raw clip of a project (uses 50_build/cache/proxy/F##.mp4 from sources.json)
  final   one rendered video (final / any render) - also builds the 1-fps overview sheets for the full second pass
  inserts stock / archive / AI images and clips (files or folders)

Examples
  PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-child-guard/scripts
  nice -n 10 $PY $S/child_scan.py raw     --project <proj>                 [--ids F01,F02] [--fps 3]
  nice -n 10 $PY $S/child_scan.py final   --project <proj> --video <proj>/50_build/FINAL.mp4
  nice -n 10 $PY $S/child_scan.py final   --video any.mp4 --out /path/workdir [--range 40 60]
  nice -n 10 $PY $S/child_scan.py inserts --project <proj> --inputs <proj>/30_elements/inserts

Output (workdir = <proj>/40_checks/c_child/<mode>/ unless --out):
  candidates.json   every flagged segment (CC001...) with frames, boxes, scores, sheet path
  sheets/cand_##.jpg  contact sheets: frame with numbered red boxes + enlarged crops (agent opens them with Read)
  sheets/overview_##.jpg  (final mode) 1 frame per second, 30 s per sheet - the full second pass
  review.json       template the agent fills (verdict per candidate); then run child_verdict.py
"""
import argparse, datetime, glob, json, math, os, sys, time

os.environ.setdefault("HF_HOME", "/Volumes/CLAUDE/2_Apps/_resources/hf-cache")
os.environ.setdefault("HF_HUB_OFFLINE", "1")          # weights are cached; never call out while scanning
os.environ.setdefault("YOLO_OFFLINE", "1")
os.environ.setdefault("YOLO_CONFIG_DIR", "/Volumes/CLAUDE/2_Apps/_resources/models/yolo/config")

import cv2
import numpy as np

MODELS = "/Volumes/CLAUDE/2_Apps/_resources/models"
# default = light set (fits next to other jobs on the 16 GB Mac); --heavy = yolo11x + CLIP ViT-L/14
YOLO_W = {"light": os.path.join(MODELS, "yolo", "yolo11m.pt"), "heavy": os.path.join(MODELS, "yolo", "yolo11x.pt")}  # AGPL-3.0, COCO person
YUNET_W = os.path.join(MODELS, "face", "face_detection_yunet_2023mar.onnx")  # MIT (OpenCV zoo)
CLIP_ID = {"light": "openai/clip-vit-base-patch16", "heavy": "openai/clip-vit-large-patch14"}   # MIT (OpenAI CLIP)
AGE_ID = "prithivMLmods/Age-Classification-SigLIP2"                         # Apache-2.0, classes Child 0-12 / Teen / Adult ...

# Thresholds. Measured on SAKURA_Israel_v28_FINAL_v20 (known child shots 46.6-51.0 s, 110.8-123.8 s) - see SKILL.md "Tested on".
T = {
    "yolo_conf": 0.08,     # very low on purpose (recall)
    "body": 0.45,          # CLIP p(child) on a person crop. v20 measured: plane kids 0.74-0.99, 1909 archive girl 0.56-0.63,
                           # BLURRED night-plaza child only ~0.50 -> 0.45 keeps a margin (box level); FA 11.3/min on v20
    "face": 0.50,          # SigLIP2 p(Child 0-12) + 0.5*p(Teen) on a face (useless on blurred faces - v20 kids all blurred)
    "low_fig_body": 0.50,  # a low figure (ratio below) needs CLIP >= this (0.15 flagged every seated crowd)
    "low_fig_ratio": 0.62, # box height / median height of neighbours standing on the same floor line
    "tile": 1.01,          # whole-frame CLIP tile cue is OFF (>1): on v20 child shots scored LOWER than non-child, and on the Sakura raw
                           # it fired at 0.95 on a stone wall and bubble tea; still computed + logged in samples.jsonl (use --thr tile=0.9)
    "cut": 0.30,           # thumbnail difference that counts as a cut
    "seg_gap": 4.0,        # flagged samples closer than this (s) AND in the same shot form one candidate
    "big_h": 0.50,         # a person box this tall (share of frame height) is "big" (usually the model herself)
    "big_body": 0.70,      # big boxes need CLIP >= this OR a child face: v20 non-child big boxes p90 0.45 (Sakura scores 0.5-0.58)
}

CHILD_PROMPTS = ["a photo of a child", "a photo of a little kid", "a photo of a toddler", "a photo of a baby",
                 "a photo of a young boy", "a photo of a young girl", "a photo of a schoolchild", "a photo of a baby being held"]
ADULT_PROMPTS = ["a photo of an adult man", "a photo of an adult woman", "a photo of a young woman", "a photo of a young man",
                 "a photo of an elderly person", "a photo of a teenager"]
TILE_CHILD = ["a photo with a child in it", "a photo with a baby in it", "a photo of a kid", "a poster with a child on it",
              "a photo of children"]
TILE_ADULT = ["a photo of adults only", "a photo of a woman", "a photo of a man", "a photo of a street with adults",
              "a photo of an airplane cabin with adult passengers", "a photo of food", "a photo of a building",
              "a photo of the sea", "a photo of a room", "a photo of a crowd of adults"]


def log(*a):
    import resource
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9   # bytes on macOS
    print(time.strftime("%H:%M:%S"), "[peak %.1f GB]" % rss, *a, flush=True)


class Models:
    def __init__(self, size="light", device=None):
        import torch
        from ultralytics import YOLO
        from transformers import CLIPModel, CLIPProcessor, AutoImageProcessor, SiglipForImageClassification
        self.torch = torch
        self.dev = device or ("mps" if torch.backends.mps.is_available() else "cpu")
        self.size = size
        self.yolo = YOLO(YOLO_W[size])
        fp = torch.float16 if self.dev == "mps" else torch.float32
        self.clip = CLIPModel.from_pretrained(CLIP_ID[size], dtype=fp).to(self.dev).eval()
        self.clip_proc = CLIPProcessor.from_pretrained(CLIP_ID[size])
        self.age = SiglipForImageClassification.from_pretrained(AGE_ID, dtype=fp).to(self.dev).eval()
        self.age_proc = AutoImageProcessor.from_pretrained(AGE_ID)
        lab = self.age.config.id2label
        self.age_child = [int(k) for k, v in lab.items() if v.lower().startswith("child")]
        self.age_teen = [int(k) for k, v in lab.items() if v.lower().startswith("teen")]
        self.face = cv2.FaceDetectorYN.create(YUNET_W, "", (320, 320), 0.6, 0.3, 5000)
        with torch.no_grad():
            def emb(txt):
                t = self.clip_proc(text=txt, return_tensors="pt", padding=True).to(self.dev)
                e = self.clip.get_text_features(**t)
                e = e if isinstance(e, torch.Tensor) else e.pooler_output
                return e / e.norm(dim=-1, keepdim=True)
            self.t_body = emb(CHILD_PROMPTS + ADULT_PROMPTS); self.n_body = len(CHILD_PROMPTS)
            self.t_tile = emb(TILE_CHILD + TILE_ADULT); self.n_tile = len(TILE_CHILD)

    def clip_child(self, crops, which="body"):
        """p(child) for a list of RGB numpy crops."""
        if not crops: return []
        torch = self.torch
        out = []
        tt, n = (self.t_body, self.n_body) if which == "body" else (self.t_tile, self.n_tile)
        for i in range(0, len(crops), 32):
            px = self.clip_proc(images=crops[i:i + 32], return_tensors="pt")["pixel_values"].to(self.dev, dtype=self.clip.dtype)
            with torch.no_grad():
                e = self.clip.get_image_features(pixel_values=px)
                e = e if isinstance(e, torch.Tensor) else e.pooler_output
                e = e / e.norm(dim=-1, keepdim=True)
                p = (100.0 * e @ tt.T).float().softmax(-1)
            out += p[:, :n].sum(-1).cpu().tolist()
        return out

    def face_child(self, faces):
        if not faces: return []
        torch = self.torch
        out = []
        for i in range(0, len(faces), 32):
            x = self.age_proc(images=faces[i:i + 32], return_tensors="pt").to(self.dev)
            with torch.no_grad():
                x["pixel_values"] = x["pixel_values"].to(self.age.dtype)
                p = self.age(**x).logits.float().softmax(-1)
            out += (p[:, self.age_child].sum(-1) + 0.5 * p[:, self.age_teen].sum(-1)).cpu().tolist()
        return out


def crop(img, b, pad=0.15, min_side=96):
    H, W = img.shape[:2]
    x1, y1, x2, y2 = b
    w, h = x2 - x1, y2 - y1
    x1, y1 = max(0, int(x1 - pad * w)), max(0, int(y1 - pad * h))
    x2, y2 = min(W, int(x2 + pad * w)), min(H, int(y2 + pad * h))
    c = img[y1:y2, x1:x2]
    if c.size == 0: return None
    s = min_side / max(1, min(c.shape[:2]))
    if s > 1: c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    return c


def sample_video(path, fps, rng=None, every_frame=False, overview=False, cut_windows=True):
    """Yield (t, frame_bgr, reason). Regular samples at `fps` plus every frame in a +-2 frame window around each cut."""
    cap = cv2.VideoCapture(path)
    vfps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = 1 if every_frame else max(1, int(round(vfps / fps)))
    s0, s1 = (rng or (0, 1e9))
    if s0 > 0: cap.set(cv2.CAP_PROP_POS_MSEC, s0 * 1000.0)
    i = int(round(s0 * vfps)) if s0 > 0 else 0
    prev, ring, after, last_ov = None, [], 0, -1
    shot = 0
    while True:
        ok = cap.grab()
        if not ok: break
        t = i / vfps
        if t > s1: break
        ok, fr = cap.retrieve()
        if not ok: break
        th = cv2.cvtColor(cv2.resize(fr, (64, 36), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32)
        cut = cut_windows and prev is not None and float(np.mean(np.abs(th - prev))) / 255.0 * 4 > T["cut"]
        prev = th
        if cut:
            for (tt, ff) in ring: yield tt, ff, "cut-", shot
            ring = []; after = 3; shot += 1
        reason = None
        if (i % step) == 0: reason = "grid"
        elif after > 0: reason = "cut+"
        if overview and int(t) != last_ov:
            last_ov = int(t); yield t, fr, (("ov+" + reason) if reason else "ov"), shot
        elif reason:
            yield t, fr, reason, shot
        if after > 0: after -= 1
        ring.append((t, fr)); ring = ring[-2:]
        if reason: ring = []
        i += 1
    cap.release()


TIMING = {"yolo": 0.0, "faces": 0.0, "clip": 0.0, "age": 0.0}


def analyse_frames(M, frames, W, H):
    """frames: list of (t, bgr). Returns per-frame dicts with person boxes + scores + tile scores."""
    imgs = [f for _, f in frames]
    t0 = time.time()
    res = M.yolo.predict(imgs, classes=[0], conf=T["yolo_conf"], iou=0.6, imgsz=1280, device=M.dev, verbose=False)
    TIMING["yolo"] += time.time() - t0; t0 = time.time()
    out = []
    body_crops, body_idx, faces, face_idx, tiles, tile_idx = [], [], [], [], [], []
    for k, ((t, fr), r) in enumerate(zip(frames, res)):
        rgb = cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)
        boxes = r.boxes.xyxy.cpu().numpy().tolist() if r.boxes is not None else []
        confs = r.boxes.conf.cpu().numpy().tolist() if r.boxes is not None else []
        persons = [{"box": [round(v, 1) for v in b], "conf": round(c, 3)} for b, c in zip(boxes, confs)]
        # low-figure cue: compare to neighbours whose feet are on the same floor line, both not cut by the frame edge
        for p in persons:
            x1, y1, x2, y2 = p["box"]; h = y2 - y1
            p["h_rel"] = round(h / H, 3)
            if y2 < H * 0.97 and y1 > H * 0.02:
                nb = [q["box"][3] - q["box"][1] for q in persons if q is not p and abs(q["box"][3] - y2) < 0.08 * H
                      and q["box"][3] < H * 0.97 and q["box"][1] > H * 0.02]
                if nb:
                    p["low_ratio"] = round(h / float(np.median(nb)), 3)
            c = crop(rgb, p["box"])
            if c is not None:
                body_crops.append(c); body_idx.append((k, len(body_idx)))
                p["_bi"] = len(body_crops) - 1
        # faces on the whole frame (YuNet works from ~10 px faces)
        M.face.setInputSize((W, H))
        _, fc = M.face.detect(fr)
        fl = []
        for f in (fc if fc is not None else []):
            x, y, w, h = [float(v) for v in f[:4]]
            if w < 12: continue
            c = crop(rgb, [x, y, x + w, y + h], pad=0.25, min_side=112)
            if c is None: continue
            faces.append(c); fl.append({"box": [round(x, 1), round(y, 1), round(x + w, 1), round(y + h, 1)], "_fi": len(faces) - 1})
        # tiles: whole frame + 2x2 + centre (posters, photos, kids missed by the detector)
        tl = []
        for (a, b, cx, d) in [(0, 0, W, H), (0, 0, W // 2, H // 2), (W // 2, 0, W, H // 2), (0, H // 2, W // 2, H), (W // 2, H // 2, W, H),
                              (W // 4, H // 4, 3 * W // 4, 3 * H // 4)]:
            tiles.append(rgb[b:d, a:cx]); tl.append({"box": [a, b, cx, d], "_ti": len(tiles) - 1})
        out.append({"t": round(t, 3), "persons": persons, "faces": fl, "tiles": tl})
    TIMING["faces"] += time.time() - t0; t0 = time.time()
    pb = M.clip_child(body_crops, "body")
    pt = M.clip_child(tiles, "tile")
    TIMING["clip"] += time.time() - t0; t0 = time.time()
    pf = M.face_child(faces)
    TIMING["age"] += time.time() - t0
    for fr in out:
        for p in fr["persons"]:
            if "_bi" in p: p["p_body"] = round(pb[p.pop("_bi")], 3)
        for f in fr["faces"]:
            f["p_face"] = round(pf[f.pop("_fi")], 3)
            # attach face to the person box that contains its centre
            cx, cy = (f["box"][0] + f["box"][2]) / 2, (f["box"][1] + f["box"][3]) / 2
            for p in fr["persons"]:
                x1, y1, x2, y2 = p["box"]
                if x1 <= cx <= x2 and y1 <= cy <= y2:
                    p["p_face"] = max(p.get("p_face", 0.0), f["p_face"])
        for tt in fr["tiles"]:
            tt["p_tile"] = round(pt[tt.pop("_ti")], 3)
    return out


def flag_frame(fr):
    """Mark suspicious boxes. Returns list of (box, why, score)."""
    hits = []
    for p in fr["persons"]:
        why = []
        tb = T["big_body"] if p.get("h_rel", 0) >= T["big_h"] else T["body"]
        if p.get("p_body", 0) >= tb: why.append("body %.2f" % p["p_body"])
        if p.get("p_face", 0) >= T["face"]: why.append("face %.2f" % p["p_face"])
        if p.get("low_ratio", 9) <= T["low_fig_ratio"] and p.get("p_body", 0) >= T["low_fig_body"]:
            why.append("low %.2f" % p["low_ratio"])
        if why:
            hits.append({"box": p["box"], "why": why, "score": max(p.get("p_body", 0), p.get("p_face", 0)), "h_rel": p["h_rel"],
                         "kind": "low" if any(w.startswith("low") for w in why) else ("close" if p["h_rel"] >= 0.25 else "far")})
    for f in fr["faces"]:   # faces with no person box around them
        if f["p_face"] >= T["face"] and not any(p["box"][0] <= (f["box"][0] + f["box"][2]) / 2 <= p["box"][2] and
                                                p["box"][1] <= (f["box"][1] + f["box"][3]) / 2 <= p["box"][3] for p in fr["persons"]):
            hits.append({"box": f["box"], "why": ["face-only %.2f" % f["p_face"]], "score": f["p_face"], "h_rel": 0, "kind": "far"})
    for tt in fr["tiles"]:
        if tt["p_tile"] >= T["tile"]:
            hits.append({"box": tt["box"], "why": ["tile %.2f" % tt["p_tile"]], "score": tt["p_tile"], "h_rel": 0, "kind": "tile"})
    return hits


def scan_video(M, path, fid, args, sink, overview=False):
    """Inference only. Every sample's full analysis goes to samples.jsonl (thresholds are applied later in build())."""
    cap = cv2.VideoCapture(path); W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30; dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / fps; cap.release()
    n, batch, ov, shots = 0, [], [], {}

    def run(batch):
        nonlocal n
        res = analyse_frames(M, batch, W, H); n += len(batch)
        for r in res:
            r["f"] = fid; r["shot"] = shots.get(r["t"], 0)
            sink.write(json.dumps(r, separators=(",", ":")) + "\n")
        sink.flush()
        if M.dev == "mps": M.torch.mps.empty_cache()
        if n % 100 < len(batch): log("  %s t=%.1f samples %d | s: %s" % (fid, batch[-1][0], n, " ".join("%s %.0f" % kv for kv in TIMING.items())))
    # raw iPhone clips are single takes: no cut windows (a whip pan is covered by the grid); finals/inserts get them
    for t, fr, why, shot in sample_video(path, args.fps, args.range, args.every_frame, overview=overview, cut_windows=args.mode != "raw"):
        if why.startswith("ov"):
            ov.append((t, cv2.resize(fr, (384, 216), interpolation=cv2.INTER_AREA)))
            if why == "ov": continue
        shots[round(t, 3)] = shot
        batch.append((t, fr))
        if len(batch) >= 4: run(batch); batch = []
    if batch: run(batch)
    return {"f": fid, "path": path, "w": W, "h": H, "fps": round(fps, 3), "dur": round(dur, 3), "samples": n,
            "range": args.range}, ov


def grab_frame(path, t):
    """Exact frame at t (s) for the sheets."""
    if os.path.splitext(path)[1].lower() in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".heic"):
        return cv2.imread(path)
    import subprocess
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % t, "-i", path, "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None


def segments(flagged, gap):
    segs = []
    for x in sorted(flagged, key=lambda z: z["t"]):
        if segs and x["t"] - segs[-1]["e"] <= gap and x.get("shot", 0) == segs[-1]["frames"][-1].get("shot", 0):
            segs[-1]["e"] = x["t"]; segs[-1]["frames"].append(x)
        else:
            segs.append({"s": x["t"], "e": x["t"], "frames": [x]})
    return segs


def draw_tile(fr, hits, label, crops_n=4):
    """Frame 640x360 with numbered boxes + row of enlarged crops below."""
    H, W = fr.shape[:2]; sx = 640 / W
    im = cv2.resize(fr, (640, int(H * sx)), interpolation=cv2.INTER_AREA)
    hs = sorted(hits, key=lambda h: -h["score"])
    for j, h in enumerate(hs):
        x1, y1, x2, y2 = [int(v * sx) for v in h["box"]]
        col = (0, 0, 255) if h["kind"] != "tile" else (0, 200, 255)
        cv2.rectangle(im, (x1, y1), (x2, y2), col, 2 if h["kind"] != "tile" else 1)
        cv2.putText(im, str(j + 1), (x1 + 2, max(12, y1 + 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 3)
        cv2.putText(im, str(j + 1), (x1 + 2, max(12, y1 + 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1)
    strip = np.full((170, 640, 3), 30, np.uint8)
    x = 0
    for j, h in enumerate([h for h in hs if h["kind"] != "tile"][:crops_n]):
        c = crop(fr, h["box"], pad=0.1, min_side=10)
        if c is None: continue
        s = 150 / c.shape[0]; c = cv2.resize(c, (max(1, min(155, int(c.shape[1] * s))), 150))
        strip[0:150, x:x + c.shape[1]] = c
        cv2.putText(strip, "%d %s" % (hs.index(h) + 1, h["why"][0]), (x + 2, 165), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1)
        x += 160
        if x > 480: break
    head = np.full((24, 640, 3), 0, np.uint8)
    cv2.putText(head, label, (4, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
    return np.vstack([head, im, strip])


def pick_gallery(frames, n=8):
    """Up to n suspicious boxes spread over the whole candidate (time- and place-diverse), best first."""
    pairs = sorted(((h["score"], z["t"], h) for z in frames for h in z["hits"] if h["kind"] != "tile"), key=lambda x: -x[0])
    out = []
    for sc, t, h in pairs:
        cx = (h["box"][0] + h["box"][2]) / 2
        if any(abs(t - o["t"]) < 1.5 and abs(cx - (o["box"][0] + o["box"][2]) / 2) < 200 for o in out): continue
        out.append({"t": t, "box": h["box"], "why": h["why"][0], "kind": h["kind"]})
        if len(out) >= n: break
    return sorted(out, key=lambda o: o["t"])


def write_sheets(cands, paths, outdir, per=4):
    """One tile per candidate: best frame with numbered boxes + a 2x4 gallery of suspicious crops from across the candidate."""
    os.makedirs(os.path.join(outdir, "sheets"), exist_ok=True)
    tiles = []
    for c in cands:
        fx = max(c["show"], key=lambda z: z["max"])
        fr = grab_frame(paths[c["f"]], fx["t"])
        if fr is None: log("cannot grab", c["f"], fx["t"]); continue
        top = draw_tile(fr, fx["hits"], "%s %s t=%.2f (cand %.1f-%.1f s, %d flagged) max %.2f" % (c["id"], c["f"], fx["t"], c["s"], c["e"], c["n_frames"], c["max"]), crops_n=0)[:-170]
        gal = np.full((2 * 172, 640, 3), 30, np.uint8)
        cache = {fx["t"]: fr}
        for k, g in enumerate(c.get("gallery", [])):
            if g["t"] not in cache: cache[g["t"]] = grab_frame(paths[c["f"]], g["t"])
            f2 = cache[g["t"]]
            if f2 is None: continue
            cc = crop(f2, g["box"], pad=0.12, min_side=10)
            if cc is None: continue
            sc = 150 / cc.shape[0]; cc = cv2.resize(cc, (max(1, min(156, int(cc.shape[1] * sc))), 150))
            r, q = divmod(k, 4); x0, y0 = q * 160, r * 172
            gal[y0:y0 + 150, x0:x0 + cc.shape[1]] = cc
            cv2.putText(gal, "%.1fs %s" % (g["t"], g["why"]), (x0 + 2, y0 + 165), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1)
        tiles.append((c, np.vstack([top, gal])))
    out = []
    for i in range(0, len(tiles), per):
        grp = tiles[i:i + per]
        th = max(t.shape[0] for _, t in grp)
        rows = []
        for r in range(0, len(grp), 2):
            row = [cv2.copyMakeBorder(t, 0, th - t.shape[0], 0, 0, cv2.BORDER_CONSTANT) for _, t in grp[r:r + 2]]
            if len(row) == 1: row.append(np.zeros_like(row[0]))
            rows.append(np.hstack([row[0], np.full((th, 8, 3), 255, np.uint8), row[1]]))
        sheet = np.vstack([np.vstack([r, np.full((8, r.shape[1], 3), 255, np.uint8)]) for r in rows])
        p = os.path.join(outdir, "sheets", "cand_%02d.jpg" % (i // per + 1))
        cv2.imwrite(p, sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])
        for c, _ in grp: c["sheets"] = [os.path.basename(p)]
        out.append(p)
    return out


def write_overview(ov, outdir, tag):
    """1 fps thumbnails, 6x5 = 30 s per sheet (the mandatory full second pass of the final)."""
    os.makedirs(os.path.join(outdir, "sheets"), exist_ok=True); paths = []
    for i in range(0, len(ov), 30):
        grp = ov[i:i + 30]; cells = []
        for t, im in grp:
            im = im.copy(); cv2.putText(im, "%d:%02d" % (int(t) // 60, int(t) % 60), (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
            cells.append(im)
        while len(cells) % 6: cells.append(np.zeros_like(cells[0]))
        sheet = np.vstack([np.hstack(cells[r:r + 6]) for r in range(0, len(cells), 6)])
        p = os.path.join(outdir, "sheets", "overview_%s_%02d.jpg" % (tag, i // 30 + 1)); cv2.imwrite(p, sheet, [cv2.IMWRITE_JPEG_QUALITY, 85]); paths.append(p)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["raw", "final", "inserts"])
    ap.add_argument("--project"); ap.add_argument("--video"); ap.add_argument("--inputs", nargs="*")
    ap.add_argument("--ids", help="raw ids to scan, e.g. F01,F02 (default all)")
    ap.add_argument("--fps", type=float, default=None, help="regular sample rate (default raw 3, final 5); >= 2 always")
    ap.add_argument("--every-frame", action="store_true", help="analyse every frame (slow; use on short doubtful spans)")
    ap.add_argument("--range", nargs=2, type=float, help="only this span (s) of a video - tests")
    ap.add_argument("--heavy", action="store_true", help="yolo11x + CLIP ViT-L/14 (needs ~6 GB free RAM)")
    ap.add_argument("--build-only", action="store_true", help="no inference: re-apply thresholds to samples.jsonl and redraw sheets")
    ap.add_argument("--fresh", action="store_true", help="ignore earlier samples (old file kept as samples.jsonl.old)")
    ap.add_argument("--thr", nargs="*", default=[], help="override thresholds, e.g. body=0.5 tile=0.8 (calibration only)")
    ap.add_argument("--out", help="workdir (default <project>/40_checks/c_child/<mode>)")
    args = ap.parse_args()
    for kv in args.thr: k, v = kv.split("="); T[k] = float(v)
    args.fps = max(2.0, args.fps or (5.0 if args.mode == "final" else 3.0))
    out = args.out or os.path.join(args.project, "40_checks", "c_child", args.mode)
    os.makedirs(out, exist_ok=True)

    jobs = []   # (fid, path, is_image)
    if args.mode == "raw":
        src = json.load(open(os.path.join(args.project, "10_analysis", "sources.json")))["files"]
        want = set(args.ids.split(",")) if args.ids else None
        for f in src:
            if want and f["id"] not in want: continue
            p = os.path.join(args.project, f.get("proxy") or "50_build/cache/proxy/%s.mp4" % f["id"])
            if not os.path.exists(p): p = os.path.join(args.project, f["path"]); log("no proxy, using raw", f["id"])
            jobs.append((f["id"], p, False))
    elif args.mode == "final":
        jobs.append(("FINAL", args.video, False))
    else:
        files = []
        for x in args.inputs or [os.path.join(args.project, "30_elements", "inserts")]:
            files += sorted(glob.glob(os.path.join(x, "*"))) if os.path.isdir(x) else [x]
        for p in files:
            ext = os.path.splitext(p)[1].lower()
            if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff", ".bmp"): jobs.append((os.path.basename(p), p, True))
            elif ext in (".mp4", ".mov", ".m4v", ".mkv", ".webm"): jobs.append((os.path.basename(p), p, False))

    sp = os.path.join(out, "samples.jsonl"); mp = os.path.join(out, "scanned.json")
    scanned = json.load(open(mp)) if (os.path.exists(mp) and not args.fresh) else {}
    if args.fresh and os.path.exists(sp): os.replace(sp, sp + ".old")
    # a file re-rendered under the same name (FINAL.mp4 after a fix) must be scanned again: resume only when size+mtime match
    def _sig(p):
        try:   # content hash, not size+mtime only (B36 verify): a re-render with equal size/mtime is still re-scanned
            import hashlib; st = os.stat(p); h = hashlib.sha1()
            with open(p, "rb") as f_:
                for blk in iter(lambda: f_.read(1 << 22), b""): h.update(blk)
            return "%d:%d:%s" % (st.st_size, int(st.st_mtime), h.hexdigest()[:16])
        except OSError: return None
    changed = [fid for fid, p, _ in jobs if fid in scanned and scanned[fid].get("sig") != _sig(p)]
    if changed and not args.build_only:
        log("changed since last scan (re-scan): %s" % ", ".join(changed))
        for fid in changed: scanned.pop(fid, None)
        if os.path.exists(sp):
            keep = [l for l in open(sp) if json.loads(l).get("f") not in changed] if os.path.getsize(sp) else []
            os.replace(sp, sp + ".old"); open(sp, "w").writelines(keep)
    todo = [j for j in jobs if j[0] not in scanned]
    if todo and not args.build_only:
        log("loading models (local only)"); t0 = time.time(); M = Models("heavy" if args.heavy else "light")
        log("models ready %.0fs on %s; %d to scan, %d already scanned" % (time.time() - t0, M.dev, len(todo), len(scanned)))
        with open(sp, "a") as sink:
            for fid, p, is_img in todo:
                t1 = time.time()
                if is_img:
                    fr = cv2.imread(p)
                    if fr is None: log("cannot read", p); continue
                    H, W = fr.shape[:2]; r = analyse_frames(M, [(0.0, fr)], W, H)[0]; r["f"] = fid; r["shot"] = 0
                    sink.write(json.dumps(r, separators=(",", ":")) + "\n"); sink.flush()
                    meta, ov = {"f": fid, "path": p, "w": W, "h": H, "dur": 0, "samples": 1, "range": None}, []
                else:
                    meta, ov = scan_video(M, p, fid, args, sink, overview=args.mode == "final")
                if ov: write_overview(ov, out, fid)
                meta["n_overview"] = (len(ov) + 29) // 30 if ov else 0
                meta["secs"] = round(time.time() - t1, 1); meta["model_set"] = M.size; meta["sig"] = _sig(p)
                scanned[fid] = meta; json.dump(scanned, open(mp, "w"), ensure_ascii=False, indent=1)
                log("%s %.0fs scanned: %d samples in %.0fs" % (fid, meta["dur"], meta["samples"], meta["secs"]))
    build(out, scanned, args)


def build(out, scanned, args):
    """Apply thresholds to samples.jsonl -> candidates.json + candidate sheets + review.json (cheap, rerun freely)."""
    want = set(scanned)
    flagged, rows = {}, {}
    for line in open(os.path.join(out, "samples.jsonl")):
        try: r = json.loads(line)
        except ValueError: continue          # half-written last line after a crash
        if r["f"] in want: rows[(r["f"], r["t"])] = r   # a re-scan after a crash overwrites the partial rows
    for (fid, t), r in sorted(rows.items()):
        h = flag_frame(r)
        if h: flagged.setdefault(r["f"], []).append({"t": r["t"], "shot": r.get("shot", 0), "hits": h, "max": max(x["score"] for x in h)})
    cands = []
    for fid in scanned:
        for sg in segments(flagged.get(fid, []), T["seg_gap"]):
            best = max(sg["frames"], key=lambda z: z["max"])
            show = [best]
            if sg["e"] - sg["s"] > 2.0:   # long segment: also the frame farthest from the best one
                far = max(sg["frames"], key=lambda z: abs(z["t"] - best["t"]))
                if far is not best: show.append(far)
            show = sorted(show, key=lambda z: z["t"])
            kinds = sorted({h["kind"] for z in sg["frames"] for h in z["hits"]})
            cands.append({"id": "CC%03d" % (len(cands) + 1), "f": fid, "s": sg["s"], "e": sg["e"], "n_frames": len(sg["frames"]),
                          "max": round(max(z["max"] for z in sg["frames"]), 3), "kinds": kinds,
                          "show": [{"t": z["t"], "hits": z["hits"], "max": z["max"]} for z in show], "gallery": pick_gallery(sg["frames"]),
                          "frames": [{"t": z["t"], "max": round(z["max"], 3), "why": sorted({w for h in z["hits"] for w in h["why"]})[:4]} for z in sg["frames"]]})
    sd = os.path.join(out, "sheets"); os.makedirs(sd, exist_ok=True)
    for f in glob.glob(os.path.join(sd, "cand_*.jpg")): os.replace(f, f + ".prev")   # replaced, never deleted
    sheets = write_sheets(cands, {k: v["path"] for k, v in scanned.items()}, out)
    for c in cands:
        for s_ in c["show"]: s_["hits"] = [{"box": h["box"], "why": h["why"], "kind": h["kind"]} for h in s_["hits"]]
    ovs = sorted(os.path.basename(p) for p in glob.glob(os.path.join(sd, "overview_*.jpg")))
    total_s = sum(((v["range"][1] - v["range"][0]) if v.get("range") else v["dur"]) for v in scanned.values())
    meta = {"schema": "c_child_candidates/1", "made_by": "eb-child-guard", "at": datetime.datetime.now().isoformat(timespec="seconds"),
            "mode": args.mode, "fps": args.fps, "every_frame": args.every_frame, "thresholds": T,
            "models": {"set": sorted({v.get("model_set", "?") for v in scanned.values()}), "person": "yolo11m.pt light / yolo11x.pt heavy (Ultralytics, AGPL-3.0)",
                       "body_age": "CLIP ViT-B/16 light / ViT-L/14 heavy (MIT)", "face": "YuNet 2023mar (MIT)", "face_age": AGE_ID + " (Apache-2.0)"},
            "scanned": [{"f": k, "path": v["path"], "dur": v["dur"], "samples": v["samples"], "flagged_samples": len(flagged.get(k, []))} for k, v in scanned.items()],
            "scanned_seconds": round(total_s, 1), "candidates": cands, "sheets": [os.path.basename(p) for p in sheets], "overview_sheets": ovs}
    json.dump(meta, open(os.path.join(out, "candidates.json"), "w"), ensure_ascii=False, indent=1)
    rv = os.path.join(out, "review.json")
    old = json.load(open(rv)) if os.path.exists(rv) else {}
    review = {"schema": "c_child_review/1", "made_by": "agent (eb-child-guard layer 2)",
              "help": "verdict: child | maybe | no  (maybe counts as child). kind: close | far | low | photo. Unfilled = child.",
              "candidates": {c["id"]: old.get("candidates", {}).get(c["id"], {"verdict": "", "kind": "", "note": ""}) for c in cands}}
    if args.mode == "final":
        review["full_pass"] = old.get("full_pass", {"done": False, "sheets_seen": [], "found": [], "note": "open EVERY overview sheet; list any child seen as {t, note}"})
    json.dump(review, open(rv, "w"), ensure_ascii=False, indent=1)
    log("BUILD DONE: %d candidates, %d sheets, %d overview sheets, %.0f s scanned -> %s" % (len(cands), len(sheets), len(ovs), total_s, out))


if __name__ == "__main__":
    main()
