#!/usr/bin/env python3
"""zones.py - free-zone finder for graphics (r19, r20, r21, r64, c_spatial "text not on face / body / subs").

No `free_zone` helper exists in eb-screen-critics (checked 2026-11-21: it has scan.py + vision.py only), so this file
implements its own avoidance with the SAME detector (eb-screen-critics/scripts/vision.py, Apple Vision on-device):
faces, human bodies, hands sampled over the graphic's time span, plus an edge-busyness map (empty sky / wall = good).

  python zones.py VIDEO --start S --end E [--prefer lower_left,upper_left] [--json out.json] [--debug out.jpg]

Returns {"zone": name, "rect": [x0,y0,x1,y1] in 1920x1080 design px, "faces": [...], "people": [...], "free_side": "left|right",
"lum": mean luma 0..1 of the zone, "busy": 0..1, "scores": {...}}.
"""
import argparse, json, os, subprocess, sys
import numpy as np, cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EDITOR
sys.path.insert(0, os.path.join(EDITOR, "tools"))      # ebvision = the shared Apple Vision helper (CONTRACTS v2; was a private copy)

GW, GH = 1920, 1080
# subtitle band: subs sit bottom-centre (one place for the whole video, CONTRACTS subs/style.json). Until the subber's
# style.json exists we keep y >= 0.80*H free for subtitles (2 lines at ~5.5% H each + margin, measured on DUCK's v28 subs).
SUBS_TOP = 0.80
ZONES = {
    "upper_left": (0.05, 0.07, 0.46, 0.42), "upper_right": (0.54, 0.07, 0.95, 0.42),
    "lower_left": (0.05, 0.44, 0.46, 0.78), "lower_right": (0.54, 0.44, 0.95, 0.78),
    "left_third": (0.04, 0.08, 0.36, 0.78), "right_third": (0.64, 0.08, 0.96, 0.78),
    "top_band": (0.10, 0.05, 0.90, 0.32), "centre": (0.18, 0.22, 0.82, 0.70),
    "full": (0.05, 0.05, 0.95, 0.78),
}


def sample_frames(video, start, end, n=5, width=960):
    out = []
    for k in range(n):
        t = start + (end - start) * (k + 0.5) / n
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-ss", "%.3f" % t, "-i", video, "-frames:v", "1",
               "-vf", "scale=%d:-2" % width, "-f", "image2pipe", "-vcodec", "png", "-"]
        b = subprocess.run(cmd, capture_output=True).stdout
        if b: out.append((t, cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)))
    return out


def subs_top_for(project_root):
    """top of the subtitle band from eb-subber's 30_elements/subs/style.json position.y0 (minus 1 % margin); else 0.80."""
    try:
        st = json.load(open(os.path.join(project_root, "30_elements/subs/style.json")))
        y0 = float((st.get("position") or {}).get("y0"))
        return round(max(0.6, y0 - 0.01), 4)
    except Exception:
        return SUBS_TOP


def analyse(video, start, end, n=5, subs_top=SUBS_TOP, matte=False):
    import ebvision as vision
    frames = sample_frames(video, start, end, n)
    if not frames: raise SystemExit("no frames from %s" % video)
    h, w = frames[0][1].shape[:2]
    occ = np.zeros((h, w), np.float32)          # 1 = body/hands, 3 = face (weighted)
    busy = np.zeros((h, w), np.float32); lum = np.zeros((h, w), np.float32)
    faces, people, hands = [], [], []
    for t, img in frames:
        d = vision.detect(img, ocr=False, faces=True, people=True, hands=True, salient=False)
        for p in d["people"]:
            x0, y0, x1, y1 = p["b"]; occ[int(max(y0, 0)):int(y1), int(max(x0, 0)):int(x1)] = np.maximum(occ[int(max(y0, 0)):int(y1), int(max(x0, 0)):int(x1)], 1)
            people.append([round(v * GW / w, 1) for v in p["b"]])
        for hd in d.get("hands", []):
            hands.append([round(v * GW / w, 1) for v in hd["b"]] + [round(t, 3)])
            x0, y0, x1, y1 = hd["b"]; occ[int(max(y0, 0)):int(y1), int(max(x0, 0)):int(x1)] = np.maximum(occ[int(max(y0, 0)):int(y1), int(max(x0, 0)):int(x1)], 1)
        for f in d["faces"]:
            x0, y0, x1, y1 = f["b"]; pw, ph = (x1 - x0) * 0.35, (y1 - y0) * 0.45   # pad: hair + chin
            occ[int(max(y0 - ph, 0)):int(y1 + ph), int(max(x0 - pw, 0)):int(x1 + pw)] = 3
            faces.append([round(v * GW / w, 1) for v in f["b"]])
        if matte:
            m = vision.person_mask(img, 0); occ = np.maximum(occ, (m > 0.5).astype(np.float32))
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
        e = cv2.GaussianBlur(np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1)), (0, 0), 9)
        busy += e / len(frames); lum += g / len(frames)
    busy = np.clip(busy / (np.percentile(busy, 98) + 1e-6), 0, 1)
    face_cx = np.mean([(f[0] + f[2]) / 2 for f in faces]) if faces else (np.mean([(p[0] + p[2]) / 2 for p in people]) if people else GW / 2)
    free_side = "left" if face_cx > GW / 2 else "right"
    return dict(w=w, h=h, occ=occ, busy=busy, lum=lum, faces=faces, people=people, hands=hands, free_side=free_side,
                face_cx=float(face_cx), subs_top=subs_top, frames=frames)


def score_zone(A, rect):
    w, h = A["w"], A["h"]; x0, y0, x1, y1 = rect
    r = (int(x0 * w), int(y0 * h), int(x1 * w), int(min(y1, A["subs_top"]) * h))
    o = A["occ"][r[1]:r[3], r[0]:r[2]]
    if o.size == 0: return 99, {}
    face = float((o >= 3).mean()); body = float(((o >= 1) & (o < 3)).mean())
    busy = float(A["busy"][r[1]:r[3], r[0]:r[2]].mean()); lum = float(A["lum"][r[1]:r[3], r[0]:r[2]].mean())
    s = face * 20 + body * 4 + busy * 0.8
    side = "left" if (x0 + x1) / 2 < 0.5 else "right"
    if (x1 - x0) < 0.7 and side != A["free_side"] and (A["faces"] or A["people"]): s += 1.5   # r: opposite the face
    return s, dict(face=round(face, 3), body=round(body, 3), busy=round(busy, 3), lum=round(lum, 3))


def choose(A, prefer=None):
    names = prefer or list(ZONES)
    scored = {n: score_zone(A, ZONES[n]) for n in names}
    best = min(scored, key=lambda n: scored[n][0])
    x0, y0, x1, y1 = ZONES[best]
    return {"zone": best, "rect": [round(x0 * GW), round(y0 * GH), round(x1 * GW), round(min(y1, A["subs_top"]) * GH)],
            "faces": A["faces"][:6], "people": A["people"][:6], "free_side": A["free_side"], "face_cx": round(A["face_cx"], 1),
            "lum": scored[best][1].get("lum"), "busy": scored[best][1].get("busy"), "clear": scored[best][1].get("face", 1) == 0 and scored[best][1].get("body", 1) < 0.05,
            "scores": {n: [round(v[0], 3), v[1]] for n, v in scored.items()}}


def free_zone(video, start, end, prefer=None, n=5):
    A = analyse(video, start, end, n)
    return choose(A, prefer), A


def save_analysis(A, path):
    np.savez_compressed(path, occ=A["occ"], busy=A["busy"], lum=A["lum"],
                        meta=json.dumps({k: A.get(k) for k in ("w", "h", "faces", "people", "hands", "free_side", "face_cx", "subs_top")}))


def load_analysis(path):
    z = np.load(path, allow_pickle=False); A = json.loads(str(z["meta"]))
    A.update(occ=z["occ"], busy=z["busy"], lum=z["lum"], frames=[]); return A


def analyse_isolated(video, start, end, n=5, cache_dir=None, subs_top=SUBS_TOP):
    """Run the Apple Vision analysis in a SEPARATE process (pyobjc in the render process breaks fork-based parallel
    rendering: forked workers deadlock). Result cached as npz."""
    import hashlib, tempfile
    key = hashlib.sha1(("v3|%s|%s|%.3f|%.3f|%d|%.4f" % (video, os.path.getsize(video), start, end, n, subs_top)).encode()).hexdigest()[:16]
    d = cache_dir or tempfile.gettempdir(); os.makedirs(d, exist_ok=True); path = os.path.join(d, "zones_%s.npz" % key)
    if not os.path.exists(path):
        subprocess.run([sys.executable, os.path.abspath(__file__), video, "--start", str(start), "--end", str(end), "--n", str(n), "--npz", path, "--subs-top", str(subs_top)],
                       check=True, capture_output=True)
    return load_analysis(path)


def overlap_report(alpha_1920, A):
    """Self-check (not the critic): share of graphic pixels (alpha>0.2) sitting on a face / body box / subtitle band."""
    a = cv2.resize(alpha_1920, (A["w"], A["h"])) > 0.2
    if a.sum() == 0: return {"on_face": 0.0, "on_body": 0.0, "on_subs": 0.0}
    o = A["occ"]; sb = np.zeros_like(a); sb[int(A["subs_top"] * A["h"]):] = True
    return {"on_face": round(float((a & (o >= 3)).sum() / a.sum()), 4), "on_body": round(float((a & (o >= 1) & (o < 3)).sum() / a.sum()), 4),
            "on_subs": round(float((a & sb).sum() / a.sum()), 4)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--start", type=float, default=0); ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--prefer", default=None); ap.add_argument("--json"); ap.add_argument("--debug"); ap.add_argument("--npz"); ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--subs-top", type=float, default=SUBS_TOP)
    a = ap.parse_args()
    end = a.end if a.end is not None else a.start + 4
    if a.npz:
        save_analysis(analyse(a.video, a.start, end, a.n, a.subs_top), a.npz); sys.exit(0)
    z, A = free_zone(a.video, a.start, end, a.prefer.split(",") if a.prefer else None, a.n)
    print(json.dumps(z, indent=1))
    if a.json: json.dump(z, open(a.json, "w"), indent=1)
    if a.debug:
        img = A["frames"][len(A["frames"]) // 2][1].copy(); s = A["w"] / GW
        for f in z["faces"]: cv2.rectangle(img, (int(f[0] * s), int(f[1] * s)), (int(f[2] * s), int(f[3] * s)), (0, 0, 255), 2)
        for p in z["people"]: cv2.rectangle(img, (int(p[0] * s), int(p[1] * s)), (int(p[2] * s), int(p[3] * s)), (0, 200, 255), 1)
        r = z["rect"]; cv2.rectangle(img, (int(r[0] * s), int(r[1] * s)), (int(r[2] * s), int(r[3] * s)), (0, 255, 0), 3)
        cv2.line(img, (0, int(A["subs_top"] * A["h"])), (A["w"], int(A["subs_top"] * A["h"])), (255, 0, 255), 1)
        cv2.imwrite(a.debug, img)
