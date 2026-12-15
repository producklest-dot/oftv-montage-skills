"""plib - shared code of eb-privacy: face detection, identity (model / friend / stranger), contour polygons,
the blur renderer and small video helpers. Import from any script (the assembler too):

    sys.path.insert(0, os.path.expanduser("~/.claude/skills/eb-privacy/scripts")); import plib
    plib.render_blur(src, dst, tracks, raw_s, raw_e)       # tracks = loaded B###.json dicts (same raw file)
    frame = plib.blur_frame(frame, plib.polys_at(tracks, t, frame.shape))   # per-frame use inside another renderer

Thresholds live in DIALS below; every number says where it comes from.
"""
import json, math, os, subprocess, sys
import cv2
import numpy as np

MOD = os.path.expanduser("~/Apps/_resources/models/face")
EB_TOOLS = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools"

DIALS = {
    # SFace cosine threshold for "same person": 0.363 is the value published with the OpenCV SFace model
    # (face_recognition_sface_2021dec). Measured on Sakura proxies: her own tracks 0.45-0.75, strangers < 0.30 (see SKILL.md).
    "same_person_cos": 0.363,
    # "clearly visible" stranger face: box height on a 1080p frame. 40 px = ~3.7% of frame height; below that
    # SFace cannot recognise anyone (old Sakura v22 scan used 36-44 px, kept 44 for blur, see sakura-blur-stabilize-recipe).
    "clear_min_h_px_1080": 40,
    # YuNet score for a face that counts as "clear"; 0.6 is YuNet's own default demo threshold.
    "clear_min_score": 0.6,
    # sharpness = variance of Laplacian of the face crop resized to 64x64 grey. Measured 2026-11-21 on a contact sheet of 32
    # random Sakura-proxy faces 40-120 px (scratch/eb-privacy/sharp_bins.jpg): sharp < 20 = smeared / not a face / back of head;
    # 20-40 already contains clearly recognisable strangers (so 40 would miss them); > 40 all readable.
    "clear_min_sharp": 20.0,
    # detector threshold used by the critic on the BLURRED video: lower than the maker's on purpose (critic is stricter).
    "critic_det_score": 0.45,
    # blur strength: identity must be gone. Gate = SFace cosine(original face, blurred face) < 0.30 (below same-person 0.363
    # with a margin) and residual detail (Laplacian var ratio) < 0.15.
    "strength_max_cos": 0.30,
    "strength_max_lapl_ratio": 0.15,
    # coverage gate: share of the detected face box inside the mask, every frame of the track
    "coverage_min": 0.98,
    # contour, not box: mask area / face box area must stay below this (a box sticker 1.6x the face would be ~2.6)
    "contour_max_area_ratio": 2.2,
    # tracking. link_gap: detections further apart are separate tracks at first; merge_gap: two tracks of the same stranger
    # (cos >= 0.40 and < 3 face heights apart, or < 1 face height apart) closer than this are joined and the hole is bridged by
    # flow - Sakura F42 26.5 s: the man half out of frame was undetected for 1.8 s between two tracks and stayed SHARP.
    # A blur "holds" when no flow-bridged hole is longer than max_flow_gap_s and no hole without flow is longer than
    # max_interp_gap_s (first values; tune on DUCK notes).
    "link_gap_s": 0.3,   # short: segments are verified by Vision one by one and only then merged (a 1 s link glued a wall
                         # false-positive to a passer-by and slid a blur patch across the wall, Sakura F31 16.4-18.6 s)
    "merge_gap_s": 2.5,
    "max_flow_gap_s": 2.5,
    "max_interp_gap_s": 0.3,
    # frames added before/after a track (face entering/leaving the frame edge, detector loses it first)
    "track_pad_s": 0.25,
}


# ---------------------------------------------------------------- video helpers
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json", path],
                         capture_output=True, text=True).stdout
    j = json.loads(out); s = j["streams"][0]; n, d = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]), "fps": float(n) / float(d), "dur": float(j["format"]["duration"])}


ROT = {0: None, 1: cv2.ROTATE_90_COUNTERCLOCKWISE, 2: cv2.ROTATE_180, 3: cv2.ROTATE_90_CLOCKWISE}
UNROT = {0: None, 1: cv2.ROTATE_90_CLOCKWISE, 2: cv2.ROTATE_180, 3: cv2.ROTATE_90_COUNTERCLOCKWISE}


def rot(f, k, back=False):
    c = (UNROT if back else ROT)[k % 4]
    return f if c is None else cv2.rotate(f, c)


def orient(path, n=8):
    """Which quarter-turn makes faces upright in this video (0,1,2,3 = x90 deg CCW). Some sources/proxies carry the picture
    sideways (Sakura vertical iPhone proxies 2026-11-21); YuNet+SFace need upright faces, otherwise HER face is not recognised
    and would be blurred. Score = sum(score * min(h,200)) of faces >= 40 px; a turn must beat no-turn by 30%."""
    info = probe(path); FX = Faces(score=0.7); best = {}
    ts = [info["dur"] * (i + 0.5) / n for i in range(n)]
    for t in ts:
        fr = next(read_frames(path, t, t + 0.05), None)
        if fr is None: continue
        for k in (0, 1, 2, 3):
            best[k] = best.get(k, 0.0) + sum(d["score"] * min(d["box"][3], 200) for d in FX.detect(rot(fr[2], k), embed=False) if d["box"][3] >= 40)
    k = max(best, key=best.get) if best else 0
    return k if best.get(k, 0) > 1.3 * best.get(0, 0) + 1 else 0


def read_frames(path, s=0.0, e=None, step=1, k=0):
    """yield (frame_index_in_excerpt, t_raw, bgr) decoding with ffmpeg (accurate seek); k = quarter turns (see orient)."""
    info = probe(path); W, H, fps = info["w"], info["h"], info["fps"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-ss", "%.3f" % s, "-i", path]
    if e is not None: cmd += ["-t", "%.3f" % (e - s)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 3 * 4)
    i = 0; fsz = W * H * 3
    try:
        while True:
            buf = p.stdout.read(fsz)
            if len(buf) < fsz: break
            if i % step == 0:
                fr = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
                yield i, s + i / fps, (rot(fr, k) if k else fr.copy())
            i += 1
    finally:
        if p.poll() is None: p.kill()
        p.stdout.close(); p.wait()


# ---------------------------------------------------------------- faces
class Faces:
    def __init__(self, score=0.5):
        self.det = cv2.FaceDetectorYN.create(os.path.join(MOD, "face_detection_yunet_2023mar.onnx"), "", (320, 320), score, 0.3, 5000)
        self.rec = cv2.FaceRecognizerSF.create(os.path.join(MOD, "face_recognition_sface_2021dec.onnx"), "")
        self.size = None

    def detect(self, f, embed=True):
        H, W = f.shape[:2]
        if self.size != (W, H): self.det.setInputSize((W, H)); self.size = (W, H)
        _, fs = self.det.detect(f)
        out = []
        if fs is None: return out
        for fc in fs:
            x, y, w, h = [float(v) for v in fc[:4]]
            d = {"box": [x, y, w, h], "lm": fc[4:14].reshape(5, 2).astype(float).tolist(), "score": float(fc[14]),
                 "sharp": sharpness(f, [x, y, w, h])}
            if embed and h >= 24:
                try: d["feat"] = self.embed(f, fc)
                except cv2.error: d["feat"] = None
            else: d["feat"] = None
            out.append(d)
        return out

    def embed(self, f, fc):
        al = self.rec.alignCrop(f, np.asarray(fc, np.float32))
        v = self.rec.feature(al).flatten().astype(float); return (v / (np.linalg.norm(v) + 1e-9)).tolist()


def sharpness(f, box):
    x, y, w, h = [int(round(v)) for v in box]
    H, W = f.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 - x0 < 6 or y1 - y0 < 6: return 0.0
    g = cv2.cvtColor(cv2.resize(f[y0:y1, x0:x1], (64, 64), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def is_clear(d, frame_h):
    """frame_h = SHORT side of the frame (1080 for 1920x1080 and 1080x1920)"""
    k = 1080.0 / frame_h
    return d["box"][3] * k >= DIALS["clear_min_h_px_1080"] and d["score"] >= DIALS["clear_min_score"] and d["sharp"] >= DIALS["clear_min_sharp"]


# ---------------------------------------------------------------- identity
def load_people(project):
    """30_elements/blur/people.json -> {"model": np.array, "friend": np.array or None}"""
    p = os.path.join(project, "30_elements/blur/people.json")
    if not os.path.exists(p): return None
    j = json.load(open(p))
    out = {}
    for role in ("model", "friend"):
        f = j.get(role, {}).get("refs")
        out[role] = np.load(os.path.join(project, f)) if f and os.path.exists(os.path.join(project, f)) else None
    return out


def who(feat, people):
    """('model'|'friend'|'stranger'|'unknown', best similarity)"""
    if feat is None or people is None: return "unknown", None
    v = np.asarray(feat)
    best = ("stranger", -1.0)
    for role in ("model", "friend"):
        R = people.get(role)
        if R is None or len(R) == 0: continue
        s = float(np.percentile(R @ v, 90))
        if s >= DIALS["same_person_cos"] and s > best[1]: best = (role, s)
        elif best[0] == "stranger" and s > best[1]: best = ("stranger", s)
    return best


# ---------------------------------------------------------------- contour polygon
def face_poly(box, lm, n=28):
    """Head-shaped (egg) polygon around one face, oriented by the eye line and shifted toward the nose for profiles.
    Wider at the forehead, narrow at the chin; covers hairline and ears, not the shoulders."""
    x, y, w, h = box
    lm = np.asarray(lm, float)
    le, re_, nose = lm[0], lm[1], lm[2]
    roll = math.atan2(re_[1] - le[1], re_[0] - le[0]) if np.hypot(*(re_ - le)) > 2 else 0.0
    if abs(roll) > 0.7: roll = 0.0  # landmark glitch
    cx, cy = x + w / 2, y + h * 0.45          # YuNet box: brow-to-chin; head centre sits a bit higher
    # profile: nose far from the eye midpoint -> move centre a bit toward the back of the head
    mid = (le + re_) / 2
    off = (nose[0] - mid[0]) / max(w, 1)
    cx -= off * w * 0.35
    a, b = w * 0.66, h * 0.72                 # half axes (cover ears + hairline)
    # never smaller than the ellipse inscribed in the detector box (+10%), whatever the profile shift / box shape
    a = max(a, (abs(cx - (x + w / 2)) + w / 2) * 1.10 / 0.80)   # /0.80: the lower half of the egg is 80% as wide
    b = max(b, (abs(cy - (y + h / 2)) + h / 2) * 1.10)
    pts = []
    for i in range(n):
        th = 2 * math.pi * i / n
        sx, sy = math.cos(th), math.sin(th)
        ww = a * (0.80 if sy > 0 else 1.0) * (1 - 0.18 * max(sy, 0) ** 2)   # narrower toward the chin
        px, py = ww * sx, b * sy
        rx = px * math.cos(roll) - py * math.sin(roll); ry = px * math.sin(roll) + py * math.cos(roll)
        pts.append([round(cx + rx, 1), round(cy + ry, 1)])
    return pts


def poly_box(poly):
    P = np.asarray(poly); x0, y0 = P.min(0); x1, y1 = P.max(0); return [float(x0), float(y0), float(x1 - x0), float(y1 - y0)]


# ---------------------------------------------------------------- tracks -> per-frame polygons
def polys_at(tracks, t, shape, fps=None):
    """All polygons of the given B### tracks at raw time t, scaled to this frame's size. Returns [(poly ndarray, face_h, alpha)]."""
    H, W = shape[:2]; out = []
    for tr in tracks:
        sw, sh = tr.get("size", [W, H]); kx, ky = W / sw, H / sh
        T = tr["_t"] if "_t" in tr else np.array([k["t"] for k in tr["track"]])
        tr["_t"] = T
        if len(T) == 0 or t < T[0] - 1e-3 or t > T[-1] + 1e-3: continue
        j = int(np.argmin(np.abs(T - t)))
        if abs(T[j] - t) > 1.0 / tr.get("fps", 30.0): continue     # no key for this frame (e.g. dropped: model overlap)
        k = tr["track"][j]
        P = np.asarray(k["poly"], float) * [kx, ky]
        out.append((P, poly_box(P)[3], float(k.get("a", 1.0))))
    return out


def blur_frame(f, polys):
    """Strong blur inside each polygon: mosaic (block = face_h/6, >= 6 px) then gaussian (sigma = face_h/4, >= 8 px) - first
    values (block/7, sigma/5) left SFace cos 0.55 on 70 px faces in Sakura F31; alpha 1.0 over the whole
    polygon and a soft edge only OUTSIDE it (feather = 6% of face height), so the face itself is never half-covered."""
    H, W = f.shape[:2]
    for P, fh, a in polys:
        if a <= 0: continue
        fh = max(fh, 8.0); feather = max(2.0, fh * 0.06); pad = int(feather * 3 + 4)
        x0, y0 = np.floor(P.min(0)).astype(int) - pad; x1, y1 = np.ceil(P.max(0)).astype(int) + pad
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        if x1 - x0 < 4 or y1 - y0 < 4: continue
        roi = f[y0:y1, x0:x1].astype(np.float32)
        blk = max(6, int(fh / 6))
        small = cv2.resize(roi, (max(1, (x1 - x0) // blk), max(1, (y1 - y0) // blk)), interpolation=cv2.INTER_AREA)
        mos = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
        bl = cv2.GaussianBlur(mos, (0, 0), max(8.0, fh / 4.0))
        hard = np.zeros((y1 - y0, x1 - x0), np.float32)
        cv2.fillPoly(hard, [np.round(P - [x0, y0]).astype(np.int32)], 1.0)
        soft = cv2.GaussianBlur(cv2.dilate(hard, np.ones((int(feather * 2) + 1,) * 2, np.uint8)), (0, 0), feather)
        m = np.maximum(hard, soft)[..., None] * a
        f[y0:y1, x0:x1] = np.clip(roi * (1 - m) + bl * m, 0, 255).astype(np.uint8)
    return f


def mask_of(polys, shape):
    m = np.zeros(shape[:2], np.uint8)
    for P, _, a in polys:
        if a > 0.5: cv2.fillPoly(m, [np.round(P).astype(np.int32)], 1)
    return m


def render_blur(src, dst, tracks, raw_s, raw_e, crf=16, audio=True):
    """Apply blur tracks (raw-time) to src between raw_s..raw_e and write dst (same size/fps as src)."""
    info = probe(src); W, H, fps = info["w"], info["h"], info["fps"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "%dx%d" % (W, H), "-r", "%g" % fps,
           "-i", "-"]
    if audio: cmd += ["-ss", "%.3f" % raw_s, "-t", "%.3f" % (raw_e - raw_s), "-i", src, "-map", "0:v", "-map", "1:a?", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-threads", "4", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = 0
    k = tracks[0].get("rot", 0) if tracks else 0
    for i, t, f in read_frames(src, raw_s, raw_e):
        up = rot(f, k)
        enc.stdin.write(np.ascontiguousarray(rot(blur_frame(up, polys_at(tracks, t, up.shape)), k, back=True)).tobytes()); n += 1
    enc.stdin.close(); enc.wait()
    return n


def ebio():
    sys.path.insert(0, EB_TOOLS); import ebio as E; return E


def load_tracks(project, f, s, e, ids=None):
    """B###.json tracks of raw file f overlapping raw s..e (or exactly ids)."""
    import glob
    out = []
    for p in sorted(glob.glob(os.path.join(project, "30_elements/blur/B*.json"))):
        j = json.load(open(p)); j["id"] = os.path.basename(p)[:-5]
        if ids and j["id"] not in ids: continue
        if j.get("f") != f or j.get("retired"): continue
        r0, r1 = j["raw_range"]
        if r1 < s or r0 > e: continue
        out.append(j)
    return out


# ---------------------------------------------------------------- second opinion: is it really a face? (Apple Vision, local)
_VTMP = None


def _vision_run(img, reqs):
    import tempfile, Vision
    from Foundation import NSURL
    global _VTMP
    if _VTMP is None: _VTMP = tempfile.mkdtemp(prefix="ebp_v_")
    p = os.path.join(_VTMP, "v.jpg"); cv2.imwrite(p, img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    h = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(p), None)
    h.performRequests_error_(reqs, None)


def verify_faces(f, boxes):
    """For each YuNet box: True if Apple Vision agrees it is a head/face. YuNet alone fires on hands with tattoos, patterned
    cloth etc. (Sakura F42: her hand held to the camera = 'face' in 661 frames). Two independent signals, either is enough:
    (1) VNDetectFaceRectanglesRequest on a crop 3x the box (upscaled to >= 320 px) - frontal and 3/4 faces;
    (2) VNDetectHumanBodyPoseRequest on the full frame - a head/nose/eye/ear joint (conf >= 0.3) inside the box +20% -
        catches small profiles in a crowd that (1) misses (Sarona cafe, 41 px profile)."""
    import Vision
    H, W = f.shape[:2]
    out = [False] * len(boxes)
    rp = Vision.VNDetectHumanBodyPoseRequest.alloc().init()
    _vision_run(f, [rp])
    heads = []
    for o in rp.results() or []:
        pts, _ = o.recognizedPointsForGroupKey_error_("VNIPOAll", None)
        for k, v in (pts or {}).items():
            # exact joint names ("forearm" contains "ear" - a substring test confirmed her hand as a face)
            if str(k) in ("head_joint", "nose_joint", "left_eye_joint", "right_eye_joint", "left_ear_joint", "right_ear_joint") and float(v.confidence()) >= 0.3:
                heads.append((float(v.location().x) * W, (1 - float(v.location().y)) * H))
    for i, (x, y, w, h) in enumerate(boxes):
        mx, my = w * 0.2, h * 0.2
        # >= 2 head joints INSIDE the box: one joint within a 20% margin confirmed a patch of wall just above a passer-by's
        # head (Sakura F31 18.3 s)
        if sum(x <= px <= x + w and y <= py <= y + h for px, py in heads) >= 2: out[i] = True; continue
        m = max(w, h)
        x0, y0, x1, y1 = int(max(0, x - m)), int(max(0, y - m)), int(min(W, x + w + m)), int(min(H, y + h + m))
        cr = f[y0:y1, x0:x1]
        if cr.size == 0: continue
        s = max(1.0, 320.0 / max(cr.shape[:2])); cr = cv2.resize(cr, None, fx=s, fy=s)
        rf = Vision.VNDetectFaceRectanglesRequest.alloc().init()
        _vision_run(cr, [rf])
        ch, cw = cr.shape[:2]
        for o in rf.results() or []:
            if float(o.confidence()) < 0.5: continue
            b = o.boundingBox()   # normalised, origin bottom-left, in the crop -> frame coords; must sit ON this box
            fx = x0 + (b.origin.x + b.size.width / 2) * cw / s; fy = y0 + (1 - b.origin.y - b.size.height / 2) * ch / s
            if x - mx <= fx <= x + w + mx and y - my <= fy <= y + h + my: out[i] = True; break
    return out



# ---------------------------------------------------------------- linking detections into tracks (maker AND critic)
def iou(p, q):
    ix = max(0, min(p[0] + p[2], q[0] + q[2]) - max(p[0], q[0])); iy = max(0, min(p[1] + p[3], q[1] + q[3]) - max(p[1], q[1]))
    I = ix * iy; return I / (p[2] * p[3] + q[2] * q[3] - I + 1e-6)


def link_tracks(frames, fps, link_gap_s=None):
    """frames = [{"d": [det, ...]}] (det has box, feat, who). Greedy IoU / distance linking.
    - distance tolerance grows with the TIME gap (0.6 face heights + 1.5 per second), not per frame (at 60 fps a per-frame
      growth let a passer-by track jump onto the model 3 s later - Sakura F31);
    - never links a detection the embedding calls 'model' to a track that is not the model's, or the other way round;
    - never links two embeddings with cosine < 0.15 (clearly different people)."""
    gap = int(round((link_gap_s or DIALS["link_gap_s"]) * fps))
    tracks, active = [], []
    for fi, fr in enumerate(frames):
        used = set()
        for tr in active:
            lf = tr["fi"][-1]; lb = tr["det"][-1]["box"]; best, bj = 0.0, None
            tr_model = tr["n_model"] >= 0.3 * max(1, tr["n_emb"])
            for j, d in enumerate(fr["d"]):
                if j in used: continue
                if d.get("who") in ("model", "friend") and tr["n_emb"] >= 3 and not tr_model: continue
                if tr_model and d.get("who") == "stranger" and d["box"][3] >= 40: continue
                # embedding veto only between reliable faces (>= 60 px): small-face embeddings jump around and the veto split a
                # passing scooter rider (40-50 px, Sakura F59 19.0-19.3 s) into 20 one-frame tracks that were never blurred
                if tr["feat"] is not None and d.get("feat") is not None and d["box"][3] >= 60 and tr["det"][-1]["box"][3] >= 60 \
                        and float(np.dot(tr["feat"], d["feat"])) < 0.15: continue
                r_ = d["box"][3] / max(lb[3], 1.0)
                if not (0.6 <= r_ <= 1.67): continue      # a face does not change size x1.7 between linked detections (F59: woman -> her hand)
                c = iou(lb, d["box"])
                # constant-velocity prediction (a scooter rider crossed 30 px/frame with a 37 px face: F59 19.0-19.3 s)
                px_, py_ = lb[0] + lb[2] / 2, lb[1] + lb[3] / 2
                if len(tr["fi"]) >= 2:
                    pb = tr["det"][-2]["box"]; dfi = max(1, tr["fi"][-1] - tr["fi"][-2])
                    vx = (px_ - pb[0] - pb[2] / 2) / dfi; vy = (py_ - pb[1] - pb[3] / 2) / dfi
                    px_ += vx * (fi - lf); py_ += vy * (fi - lf); base = 0.6
                else: base = 1.1
                dist = math.hypot(px_ - d["box"][0] - d["box"][2] / 2, py_ - d["box"][1] - d["box"][3] / 2)
                near = dist < max(lb[3], d["box"][3]) * (base + 1.5 * (fi - lf) / fps)
                sc = c + (0.3 if near else 0)
                if (c > 0.15 or near) and sc > best: best, bj = sc, j
            if bj is not None:
                d = fr["d"][bj]; used.add(bj); tr["fi"].append(fi); tr["det"].append(d); _acc(tr, d)
        for j, d in enumerate(fr["d"]):
            if j not in used:
                tr = {"fi": [fi], "det": [d], "feat": None, "n_emb": 0, "n_model": 0}; _acc(tr, d); tracks.append(tr); active.append(tr)
        active = [tr for tr in active if fi - tr["fi"][-1] <= gap]
    return tracks


def _acc(tr, d):
    if d.get("feat") is not None and d["box"][3] >= 40: tr["feat"] = np.asarray(d["feat"])
    if d.get("who") not in (None, "unknown"):
        tr["n_emb"] += 1; tr["n_model"] += d["who"] in ("model", "friend")


def track_role(tr):
    """vote: >= 30% of embedded frames say model -> model (she is never blurred); friend likewise; else stranger/unknown"""
    whos = [d["who"] for d in tr["det"] if d.get("who") not in (None, "unknown")]
    if not whos: return "unknown"
    if whos.count("model") >= 0.3 * len(whos): return "model"
    if whos.count("friend") >= 0.3 * len(whos): return "friend"
    return "stranger"



def is_print_track(tr, frames):
    """A face printed on HER (or the friend's) clothes: in >= 60% of its frames it sits on her torso (below her face,
    x within -0.6..+1.6 face widths, y within +1.2..+4 face heights, smaller than her face) AND it moves WITH her
    (offset to her face varies < 0.35 of her face height). The 'moves with her' part matters: a woman walking behind her
    sat in the torso box for a second and was skipped as a 'print' (Sakura F59 16.2 s)."""
    offs = []
    for fi, d in zip(tr["fi"], tr["det"]):
        cx, cy = d["box"][0] + d["box"][2] / 2, d["box"][1] + d["box"][3] / 2
        for m in frames[fi]["d"]:
            if m.get("who") not in ("model", "friend"): continue
            x, y, w, h = m["box"]
            if x - 0.6 * w < cx < x + 1.6 * w and y + 1.2 * h < cy < y + 4 * h and d["box"][3] < 0.9 * h:
                offs.append(((cx - x) / h, (cy - y) / h)); break
    if len(offs) < 0.6 * len(tr["fi"]) or len(offs) < 3: return False
    o = np.array(offs); return bool(np.sqrt(o.var(0).sum()) < 0.35)



def load_ignores(project):
    p = os.path.join(project, "30_elements/blur/privacy_decisions.json")
    return json.load(open(p)).get("faces_ignore", []) if os.path.exists(p) else []


def in_ignore(ign, f_id, t, b):
    """agent-confirmed non-faces / not-strangers (privacy_decisions.json faces_ignore [{f,t0,t1,box,why}])"""
    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
    for g in ign:
        x, y, w, h = g["box"]
        if g["f"] == f_id and g["t0"] <= t <= g["t1"] and x - w <= cx <= x + 2 * w and y - h <= cy <= y + 2 * h: return True
    return False
