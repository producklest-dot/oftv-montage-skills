#!/usr/bin/env python3
"""asm - library of eb-assembler (the "puzzle with a cache"). Used by assemble.py; not run directly.

Pipeline (one pass, nothing patched):
  timeline (ebio, frame-accurate)  ->  per-clip mezzanine from RAW (content-hashed cache)  ->  layers resolved through the
  timeline (B clips, in-frame VFX, inserts, graphics behind/over, subtitles)  ->  audio (sound master / stems / raw guide)
  with exactly the video's sample count  ->  ONE final encode  ->  decode scan + boundary-frame check  ->  eb-sync.
"""
import glob, hashlib, json, math, os, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, EDITOR + "/tools")
import ebio  # noqa: E402

VERSION = "asm-1"           # bump when the mezzanine recipe changes -> every clip re-renders once
SK = os.path.expanduser("~/.claude/skills")
PRIV = SK + "/eb-privacy/scripts"
SYNC = SK + "/eb-sync/scripts/sync_check.py"
GUARD = SK + "/eb-conductor/scripts/heavy_guard.sh"
PY = os.path.expanduser("~/Apps/_venvs/engine/bin/python")
FF = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-y"]

# input normalisation (same strings as eb-colorist ebc.py: iPhone HLG/Dolby Vision -> SDR bt709 by VideoToolbox)
VT_IN = ["-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld"]
VT_NORM = "scale_vt=color_matrix=bt709:color_primaries=bt709:color_transfer=bt709,hwdownload,format=p010le"
SDR_IN = ["-hwaccel", "videotoolbox"]          # SDR HEVC/H.264: hardware decode, frames come back as nv12
TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]

# measured 2026-11-22 (SKILL.md "Codec choice"): HEVC main10 VT at 120 Mbit/s for 4K60 = PSNR 57.8 dB / SSIM 0.9994 vs
# ProRes 422 HQ, 6.5 s vs 9.3 s per 6 s clip, 77 MB vs 1244 MB.  Bitrate scales with pixel rate.
MEZZ_BPS_4K60 = 120e6
FINAL_BPS_4K60 = 50e6       # OFTV checker floor: 25 Mbit/s at 4K, 8 Mbit/s at 1080 (oftv-checker rules.py) -> 2x margin
PROXY_SIZE = (1280, 720)
THUMB = (320, 180)


# ----------------------------------------------------------------------------------------------------------- small helpers
def sha_bytes(b): return hashlib.sha1(b).hexdigest()


def sha_file(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""): h.update(blk)
    return h.hexdigest()[:16]


def sha_obj(o): return sha_bytes(json.dumps(o, sort_keys=True, ensure_ascii=False).encode())[:16]


def run(cmd, **kw):
    if "input" not in kw: kw.setdefault("stdin", subprocess.DEVNULL)   # never let a child eat a caller's stdin (batch-loop lesson)
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode: raise RuntimeError("command failed (%d): %s\n%s" % (r.returncode, " ".join(cmd)[:600], r.stderr[-1500:]))
    return r


def probe_v(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height,pix_fmt,color_transfer,r_frame_rate,nb_frames:stream_side_data=rotation", "-of", "json", path]).stdout
    s = json.loads(out)["streams"][0]; n, d = s.get("r_frame_rate", "30/1").split("/")
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd: rot = int(sd["rotation"])
    return {"w": s["width"], "h": s["height"], "fps": float(n) / float(d), "trc": s.get("color_transfer"),
            "hdr": s.get("color_transfer") in ("arib-std-b67", "smpte2084"), "rot": rot, "nb": int(s.get("nb_frames") or 0),
            "pix_fmt": s.get("pix_fmt")}


def durations(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration,nb_frames", "-of", "json", path]).stdout
    v = a = None; nb = None
    for s in json.loads(out)["streams"]:
        if s["codec_type"] == "video": v = float(s.get("duration") or 0); nb = int(s.get("nb_frames") or 0)
        if s["codec_type"] == "audio": a = float(s.get("duration") or 0)
    return v, a, nb


def heavy_guard():
    if not os.path.exists(GUARD): return True, "no guard script"
    r = subprocess.run([GUARD], capture_output=True, text=True)
    return r.returncode != 3, (r.stdout + r.stderr).strip()


# ----------------------------------------------------------------------------------------------------------- the project
class Build:
    def __init__(self, project, proxy=False):
        self.P = ebio.Project(project)
        self.root = self.P.root
        self.proxy = proxy
        self.notes = []          # human-readable notes (skipped layers, fallbacks) -> build.json + stdout
        self.warn = []
        self.src = {f["id"]: f for f in self.P.load("10_analysis/sources.json")["files"]}
        self.edl = self.P.load("20_plan/edl.json")
        self.edl_by = {c["id"]: c for c in self.edl["clips"]}
        pj = self.P.load("project.json", default={})
        self.fps = float(self.edl.get("fps") or pj.get("fps") or 0)
        if not self.fps: raise SystemExit("edl.json has no fps - the timeline cannot be frame-accurate (cutter must set it)")
        size = self.edl.get("size") or pj.get("size")
        if not size:   # r48: 4K out when the raw is 4K, else 1920x1080
            big = max((max(f["w"], f["h"]) for f in self.src.values()), default=1920)
            size = [3840, 2160] if big >= 3840 else [1920, 1080]
        self.W, self.H = (PROXY_SIZE if proxy else tuple(size))
        self.out_size_full = tuple(size)
        self.cache = self.P.path("50_build/cache/clips_proxy" if proxy else "50_build/cache/clips")
        os.makedirs(self.cache, exist_ok=True)
        self._probe = {}; self._pts = {}

    # ---- raw sources
    def raw_path(self, f): return self.P.path(self.src[f]["path"])

    def proxy_path(self, f):
        p = self.src[f].get("proxy") or "50_build/cache/proxy/%s.mp4" % f
        return self.P.path(p)

    def probe(self, path):
        if path not in self._probe: self._probe[path] = probe_v(path)
        return self._probe[path]

    def raw_pts(self, f, path):
        """Presentation times (s) of every frame of a source file - cached per file (size+mtime). iPhone files are VFR: one
        19-tick step in F84 shifts every later frame by 1/600 s off the nominal grid, so seeking uses the REAL pts."""
        key = (f, path)
        if key in self._pts: return self._pts[key]
        st = os.stat(path); stamp = "%d_%d" % (st.st_size, int(st.st_mtime))
        cp = self.P.path("50_build/cache/pts/%s%s.json" % (f, "_proxy" if path != self.raw_path(f) else ""))
        if os.path.exists(cp):
            j = json.load(open(cp))
            if j.get("stamp") == stamp:
                self._pts[key] = np.array(j["pts"]); return self._pts[key]
        out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", path]).stdout
        pts = np.array(sorted(float(x) for x in out.split() if x.strip() and x.strip() != "N/A"))
        os.makedirs(os.path.dirname(cp), exist_ok=True)
        json.dump({"stamp": stamp, "pts": [round(x, 6) for x in pts]}, open(cp, "w"))
        self._pts[key] = pts; return pts

    # ---- timeline
    def timeline(self, write=True):
        tl = self.P.timeline(write=False)
        if "fps" not in tl: raise SystemExit("ebio.timeline is not frame-accurate (old ebio.py?)")
        self.tl = tl
        self.tl_by = {c["id"]: c for c in tl["clips"]}
        self.total = int(tl["frames"])
        return tl

    def word_frame(self, wid, offset=0.0):
        w = self.tl["words"].get(wid)
        if not w: return None
        return int(round((w[0] + offset) * self.fps))

    # ---- per-clip elements (colorist / privacy)
    def elem(self, sub, prefix, clip):
        p = self.P.path("30_elements/%s/%s%s.json" % (sub, prefix, clip[1:]))
        return (json.load(open(p)), p) if os.path.exists(p) else (None, None)


# ----------------------------------------------------------------------------------------------------------- clip planning
def split_k_vf(vf):
    """K filter.vf = normalise[,lut3d=...]  -> (normalise part, lut3d part). lut3d must come AFTER vidstab (colorist order)."""
    if not vf: return "", ""
    parts = vf.split(","); i = next((k for k, x in enumerate(parts) if x.startswith("lut3d")), None)
    if i is None: return vf, ""
    return ",".join(parts[:i]), ",".join(parts[i:])


def files_in_graph(g, root):
    out = []
    for m in re.finditer(r"(?:movie|file|input)='([^']+)'", g or ""):
        p = m.group(1); p = p if os.path.isabs(p) else os.path.join(root, p)
        out.append(p)
    return out



def adapt_look_rotwrong(L, ri, cid, B):
    """Pipeline fix 2026-11-22 (Sakura Israel C069): sources with rotation_tag_wrong are decoded as coded (landscape, no turn),
    but eb-colorist built the look graph on the autorotated (upright portrait) frame: its scale sizes are WxH swapped and its
    PNG masks are portrait -> maskedmerge size mismatch. Map the graph back to coded geometry: swap the swapped scale sizes and
    turn every movie= mask by the INVERSE of the autorotate turn (autorotate turns by -rot; inverse turns by +rot)."""
    g = L.get("filter_complex") or ""
    W, H = ri["w"], ri["h"]
    if not g or ("%d:%d" % (H, W)) not in g: return L
    inv = {90: "transpose=clock", 270: "transpose=cclock", 180: "hflip,vflip"}.get(int(ri["rot"]) % 360)
    if not inv: return L
    g2 = g.replace("scale=%d:%d" % (H, W), "scale=%d:%d" % (W, H)).replace("scale=%d:%d" % (H // 2, W // 2), "scale=%d:%d" % (W // 2, H // 2))
    g2 = re.sub(r"(movie='[^']+\.png',format=gray)", r"\1," + inv, g2)
    L = dict(L); L["filter_complex"] = g2
    B.notes.append("%s: look graph built on the upright frame of a rotation_tag_wrong source -> sizes swapped and masks turned (%s) to coded geometry" % (cid, inv))
    return L


def big_box(t, B):
    """True if any polygon of this track is >= FAST_BLUR_FH high at raw size (track coords scaled by raw h / track h)."""
    sz = t.get("size") or [1920, 1080]
    for e in t.get("track") or []:
        P = e.get("poly")
        if not P: continue
        ys = [q[1] for q in P]
        if (max(ys) - min(ys)) * 2160.0 / float(sz[1]) >= FAST_BLUR_FH: return True
    return False

def plan_clip(B, row):
    """Everything that decides one clip's pixels -> dict with a content hash and per-part hashes (for 'why re-rendered')."""
    cid, f = row["id"], row["f"]; c = B.edl_by[cid]
    S = B.src[f]; raw = B.raw_path(f)
    use_proxy_src = False
    K, Kp = B.elem("color", "K", cid); T, Tp = B.elem("stab", "T", cid); L, Lp = B.elem("look", "L", cid)
    stab_on = bool(T and T.get("decision") == "stab" and T.get("filter"))
    if B.proxy and os.path.exists(B.proxy_path(f)):
        pi = B.probe(B.proxy_path(f)); ri = B.probe(raw)
        if pi["nb"] and abs(pi["nb"] - ri["nb"]) <= 1 and abs(pi["fps"] - ri["fps"]) < 0.01 and not L:
            use_proxy_src = True
    path = B.proxy_path(f) if use_proxy_src else raw
    info = B.probe(path); fs = info["fps"]
    pts = B.raw_pts(f, path)
    rs, re_ = row["raw"]; n = int(row["n"]); sp = float(c.get("speed", 1.0) or 1.0)
    j0 = int(np.argmin(np.abs(pts - rs)))
    if abs(pts[j0] - rs) > 0.5 / fs:
        raise SystemExit("%s: no source frame near raw %.4f in %s" % (cid, rs, f))
    start = float(pts[j0])
    parts = {"raw": {"f": f, "sha1_16": S.get("sha1_16"), "src": "proxy" if use_proxy_src else "raw",
                     "src_sha": ("%d_%d" % (os.stat(path).st_size, int(os.stat(path).st_mtime))) if use_proxy_src else S.get("sha1_16")},
             "range": {"start": round(start, 5), "n": n, "fps_out": B.fps, "speed": sp},
             "out": {"w": B.W, "h": B.H, "proxy": B.proxy, "version": VERSION}}
    # colour
    if K:
        kf = K.get("filter") or {}
        cube = os.path.join(B.root, "30_elements/color", os.path.basename(Kp)[:-5] + ".cube")
        parts["color"] = {"input_args": kf.get("input_args"), "vf": kf.get("vf"), "cube": sha_file(cube) if os.path.exists(cube) else None}
    # stab
    if stab_on:
        trf = os.path.join(B.root, "30_elements", T["trf"]) if T.get("trf") else None
        parts["stab"] = {"filter": T["filter"], "trf": sha_file(trf) if trf and os.path.exists(trf) else None,
                         "raw": T.get("raw")}
    # look (full mode only; graph is written for the output size)
    if L and not B.proxy and S.get("rotation_tag_wrong") and B.probe(raw).get("rot"):
        L = adapt_look_rotwrong(L, B.probe(raw), cid, B)
    if L and not B.proxy:
        parts["look"] = {"graph": L.get("filter_complex"), "files": {os.path.basename(p): sha_file(p) for p in files_in_graph(L.get("filter_complex"), B.root) if os.path.exists(p)}}
    elif L and B.proxy:
        B.notes.append("%s: look L%s not applied in proxy mode (graph is built for %dx%d)" % (cid, cid[1:], *B.out_size_full))
    # blur (privacy): tracks keyed by raw file + raw time
    tracks = []
    if os.path.isdir(B.P.path("30_elements/blur")):
        sys.path.insert(0, PRIV); import plib
        tracks = plib.load_tracks(B.root, f, start, start + n / B.fps * sp)
        if tracks:
            parts["blur"] = {t["id"]: sha_obj({k: t.get(k) for k in ("track", "size", "rot", "fps", "style", "retired")}) for t in tracks}
            parts["blur_code"] = sha_file(os.path.join(PRIV, "plib.py"))
            if any(big_box(t, B) for t in tracks): parts["blur_fast"] = FAST_BLUR_FH
    # vertical / rotation
    w, h = info["w"], info["h"]
    rot = 0 if S.get("rotation_tag_wrong") else (info["rot"] if not use_proxy_src else 0)
    if rot % 180: w, h = h, w
    vert = c.get("vertical") or ("vt_frame" if (S.get("vertical") or h > w) else None)
    crop = None
    if vert:   # r40/r119 (DUCK): never black bars, never blurred sides -> crop-to-fill 16:9 with a subject-aware window
        crop = vertical_window(B, c, f, start, n, sp, w, h)
        parts["vertical"] = {"mode": vert, "rot": rot, "fill": "crop", "cx": crop["cx"], "cy": crop["cy"], "method": crop["method"]}
    elif rot: parts["rotation"] = {"rot": rot, "turn": (-rot) % 360}   # key changed with the 2026-11-22 rotation-direction fix
    # pipeline fix 2026-11-22 (Sakura Israel): ffmpeg 9 copies the source display matrix into the mezzanine although the pixels
    # are already turned (or the tag is wrong) -> the final pass would autorotate those clips. Input -display_rotation 0 drops it.
    if info.get("rot"): parts["out"]["strip_rot_tag"] = True
    # static punch-cut (eb-cutter edl field punch {scale, cx, cy}; cx/cy 0..1 of the upright picture) - CONTRACTS v2
    punch = c.get("punch") if (c.get("punch") and float(c["punch"].get("scale", 1.0)) > 1.001 and not vert) else None
    if punch: parts["punch"] = {k: punch.get(k) for k in ("scale", "cx", "cy")}
    key = sha_obj(parts)[:12]
    d = {"id": cid, "track": row["track"], "f": f, "path": path, "proxy_src": use_proxy_src, "info": info, "fs": fs,
         "start": start, "n": n, "speed": sp, "rot": rot, "vertical": vert, "crop": crop, "punch": punch, "K": K, "T": T if stab_on else None,
         "L": L if (L and not B.proxy) else None, "tracks": tracks, "parts": parts, "key": key,
         "file": os.path.join(B.cache, "%s_%s.mov" % (cid, key)), "meta": os.path.join(B.cache, "%s_%s.json" % (cid, key))}
    if use_proxy_src and stab_on:
        d["T"] = dict(T); d["T"]["filter"] = scaled_trf_filter(B, T, B.probe(raw)["w"], info["w"], cid)
    return d


def vertical_window(B, c, f, start, n, sp, w, h):
    """Crop window centre (cx, cy as fractions of the UPRIGHT picture) for a portrait / non-16:9 source filled to 16:9.
    Priority: 1) EDL override c["crop"] = {"cx","cy"} (cutter) 2) shots.json shot "subject_box"/"person_box" [x0,y0,x1,y1]
    (fractions, upright) 3) Apple Vision (ebvision) on 3 frames of the clip from the upright proxy: largest face -> face at
    38 % of the crop height; else largest person box (head end) 4) centre. Cached per clip range in cache/vertical/."""
    W, H = B.W, B.H
    band = min(1.0, (w / float(h)) * H / float(W))     # crop height as a fraction of the source height (portrait 9:16 -> 0.316)
    bandw = min(1.0, (h / float(w)) * W / float(H))    # crop width fraction (only < 1 for sources wider than 16:9)
    def place_face(fcx, fcy):
        return fcx, min(1 - band / 2, max(band / 2, fcy + band * (0.5 - 0.38)))
    o = c.get("crop") or {}
    if o.get("cy") is not None or o.get("cx") is not None:
        return {"cx": round(float(o.get("cx", 0.5)), 4), "cy": round(float(o.get("cy", 0.5)), 4), "method": "edl crop override"}
    try:
        shot = next((x for x in B.P.load("10_analysis/shots.json").get("shots", []) if x.get("id") == c.get("shot")), None)
    except (Exception, SystemExit): shot = None
    bx = (shot or {}).get("subject_box") or (shot or {}).get("person_box")
    if bx:
        cx, cy = (bx[0] + bx[2]) / 2.0, bx[1] + 0.25 * (bx[3] - bx[1])     # head end of the person box
        cx, cy = place_face(cx, cy)
        return {"cx": round(cx, 4), "cy": round(cy, 4), "method": "shots.json %s box" % shot.get("id")}
    key = "%s_%.3f_%d_%g" % (f, start, n, sp)
    cp = B.P.path("50_build/cache/vertical/%s.json" % key)
    if os.path.exists(cp):
        try: return json.load(open(cp))
        except Exception: pass
    res = {"cx": 0.5, "cy": 0.5, "method": "centre (no subject found)"}
    try:
        sys.path.insert(0, EDITOR + "/tools"); import ebvision, cv2
        src = B.proxy_path(f) if os.path.exists(B.proxy_path(f)) else B.raw_path(f)   # proxies are upright (CONTRACTS r132)
        faces, people = [], []
        for k in (0.25, 0.5, 0.75):
            t = start + k * n / B.fps * sp
            r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-ss", "%.3f" % t, "-i", src,
                                "-frames:v", "1", "-vf", "scale=-2:960", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, stdin=subprocess.DEVNULL)
            if r.returncode or not r.stdout: continue
            img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
            if img is None: continue
            ih, iw = img.shape[:2]
            if (ih > iw) != (h > w): continue   # proxy orientation differs from the geometry we crop -> do not trust it
            dv = ebvision.detect(img, ocr=False, faces=True, people=True, hands=False, salient=False)
            nb = lambda b: [b[0] / iw, b[1] / ih, b[2] / iw, b[3] / ih]
            if dv.get("faces"): faces.append(nb(max(dv["faces"], key=lambda x: (x["b"][2] - x["b"][0]) * (x["b"][3] - x["b"][1]))["b"]))
            if dv.get("people"): people.append(nb(max(dv["people"], key=lambda x: (x["b"][2] - x["b"][0]) * (x["b"][3] - x["b"][1]))["b"]))
        if faces:
            fx = float(np.median([(b[0] + b[2]) / 2 for b in faces])); fy = float(np.median([(b[1] + b[3]) / 2 for b in faces]))
            cx, cy = place_face(fx, fy); res = {"cx": round(cx, 4), "cy": round(cy, 4), "method": "ebvision face (%d/3 frames)" % len(faces)}
        elif people:
            px = float(np.median([(b[0] + b[2]) / 2 for b in people])); py = float(np.median([b[1] + 0.25 * (b[3] - b[1]) for b in people]))
            cx, cy = place_face(px, py); res = {"cx": round(cx, 4), "cy": round(cy, 4), "method": "ebvision person (%d/3 frames)" % len(people)}
    except Exception as e:
        res["method"] = "centre (subject detection failed: %s)" % str(e)[:80]
    res["band"] = round(band, 4); res["bandw"] = round(bandw, 4)
    os.makedirs(os.path.dirname(cp), exist_ok=True); json.dump(res, open(cp, "w"))
    if res["method"].startswith("centre"): B.warn.append("%s: vertical source, %s -> centre crop; set edl crop {cx,cy} if the subject is off-centre" % (c["id"], res["method"]))
    return res


def scaled_trf_filter(B, T, w_raw, w_proxy, cid):
    """vidstab trf local motions are in 4K pixels; on a 1080p proxy they must be scaled (same trick as eb-colorist stab.py)."""
    k = w_proxy / float(w_raw); src = os.path.join(B.root, "30_elements", T["trf"])
    dst = os.path.join(B.cache, "%s_%s.trf" % (cid, sha_file(src)[:8]))
    if not os.path.exists(dst):
        def _s(m):
            v = m.group(1).split(); v[:5] = [str(int(round(int(x) * k))) for x in v[:5]]; return "(LM " + " ".join(v) + ")"
        open(dst, "w").write(re.sub(r"\(LM ([^)]*)\)", _s, open(src).read()))
    f = re.sub(r"input='[^']*'", "input='%s'" % dst, T["filter"])
    f = re.sub(r"maxshift=(\d+)", lambda m: "maxshift=%d" % int(int(m.group(1)) * k), f)
    return f


# ----------------------------------------------------------------------------------------------------------- mezzanine render
def mezz_encoder(B):
    if B.proxy:
        return ["-c:v", "h264_videotoolbox", "-b:v", "8M", "-profile:v", "high", "-g", "30"], "nv12"
    bps = MEZZ_BPS_4K60 * (B.W * B.H * B.fps) / (3840 * 2160 * 60.0)
    return ["-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "%dM" % max(20, int(bps / 1e6)), "-tag:v", "hvc1", "-g", "30"], "p010le"


def clip_filters(B, d):
    """-> (input_args, pre-blur chain, graph builder) following eb-colorist's order:
    input_args -> trim -> normalise -> [blur, raw geometry] -> vidstabtransform -> lut3d -> look graph -> rotate/vertical -> fps -> size"""
    hdr = d["info"]["hdr"] and not d["proxy_src"]
    if d["K"] and not d["proxy_src"]:
        kf = d["K"].get("filter") or {}
        ia = list(kf.get("input_args") or (SDR_IN if not hdr else VT_IN))
        norm, lut = split_k_vf(kf.get("vf", ""))
    else:
        ia = VT_IN if hdr else SDR_IN
        norm = VT_NORM if hdr else ""
        lut = split_k_vf((d["K"].get("filter") or {}).get("vf", ""))[1] if d["K"] else ""
    setp = "setpts=(PTS-STARTPTS)/%g" % d["speed"] if d["speed"] != 1.0 else "setpts=PTS-STARTPTS"
    pre = [x for x in (norm, setp) if x]
    mid = [x for x in ((d["T"] or {}).get("filter", ""), lut) if x]
    return ia, pre, mid


def post_graph(B, d, inl, fmt):
    """rotation / vertical handling -> fps conform -> output size. Returns graph text ending in [v]."""
    W, H = B.W, B.H; g = []; cur = inl
    rot = d["rot"] % 360
    # display-matrix rotation r: the picture must be turned by theta = -r (ffmpeg autorotate convention). e2e 2026-11-22:
    # the old map used r itself -> iPhone portrait (r=-90) came out upside down vs autorotate / the proxy (checked on F34).
    theta = (-d["rot"]) % 360
    tr = {90: "transpose=clock", 270: "transpose=cclock", 180: "hflip,vflip"}.get(theta)
    if tr: g.append("%s%s[r]" % (cur, tr)); cur = "[r]"
    if d["vertical"]:
        # crop-to-fill: scale so the picture COVERS WxH, then a WxH window centred on the subject (cx, cy = fractions of the
        # upright picture, clamped inside it). No blurred background, no bars (DUCK r40/r119). Static window per clip.
        if d["vertical"] not in ("vt_frame", "vt_crop"):
            B.notes.append("%s: vertical mode %s not implemented in the assembler -> subject-aware crop-to-fill used" % (d["id"], d["vertical"]))
        cx, cy = d["crop"]["cx"], d["crop"]["cy"]
        g.append("%sscale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,crop=%d:%d:'max(0,min(iw-%d,%g*iw-%d))':'max(0,min(ih-%d,%g*ih-%d))'[vv]"
                 % (cur, W, H, W, H, W, cx, W // 2, H, cy, H // 2)); cur = "[vv]"
    if d.get("punch"):   # static punch-cut: crop around (cx, cy) by 1/scale, scaled back to the output size below
        pu = d["punch"]; sc = float(pu["scale"]); cx = float(pu.get("cx", 0.5)); cy = float(pu.get("cy", 0.5))
        g.append("%scrop=w='trunc(iw/%g/2)*2':h='trunc(ih/%g/2)*2':x='max(0,min(iw-ow,%g*iw-ow/2))':y='max(0,min(ih-oh,%g*ih-oh/2))'[pc]"
                 % (cur, sc, sc, cx, cy)); cur = "[pc]"
    tail = ["fps=%g" % B.fps]
    if d.get("punch") and not d["vertical"]:
        tail.append("scale=%d:%d:flags=lanczos" % (W, H))
    elif not d["vertical"]:
        iw, ih = (d["info"]["h"], d["info"]["w"]) if rot % 180 else (d["info"]["w"], d["info"]["h"])
        if (iw, ih) != (W, H): tail.append("scale=%d:%d:flags=lanczos" % (W, H))
    tail.append("format=%s" % fmt)
    g.append("%s%s[v]" % (cur, ",".join(tail)))
    return ";".join(g)


def render_mezz(B, d):
    """Render ONE clip from its source into the cache (exactly n frames at the project fps). Returns timing dict."""
    t0 = time.time()
    ia, pre, mid = clip_filters(B, d)
    enc, fmt = mezz_encoder(B)
    fs = d["fs"]; seek = max(0.0, d["start"] - 0.25 / fs)
    tmp = d["file"] + ".part.mov"
    n = d["n"]
    look = (d["L"] or {}).get("filter_complex")
    def body(inl):
        g = []
        chain = ",".join(mid)
        if look:
            # e2e 2026-11-22: the look graph merges full-range PNG masks (movie=...png) -> the output frame is TAGGED pc although
            # its values are still limited-range video; mezzanines came out color_range=pc, the final pass re-read them with a
            # different range and the boundary check failed (MAD 6 on every look clip). Re-tag (no value change).
            g.append("%s%s[in]" % (inl, chain or "null")); g.append(look + ";[out]setparams=range=limited[outtv]"); g.append(post_graph(B, d, "[outtv]", fmt))
        else:
            if chain: g.append("%s%s[m]" % (inl, chain)); g.append(post_graph(B, d, "[m]", fmt))
            else: g.append(post_graph(B, d, inl, fmt))
        return ";".join(g)
    common_out = ["-map", "[v]", "-frames:v", str(n), "-an"] + enc + TAGS + ["-f", "mov", tmp]
    if not d["tracks"]:
        graph = "[0:v]%s[p];" % (",".join(pre) or "null") + body("[p]")
        cmd = FF + ia + ["-noautorotate"] + (["-display_rotation", "0"] if d["info"].get("rot") else []) + ["-ss", "%.6f" % seek, "-i", d["path"], "-filter_complex", graph] + common_out
        run(cmd)
    else:
        render_mezz_blur(B, d, ia, pre, body, common_out, seek)
    nb, thumbs = mezz_thumbs(tmp, n)
    if nb != n:
        raise RuntimeError("%s: mezzanine has %d frames, expected %d" % (d["id"], nb, n))
    os.replace(tmp, d["file"])
    np.savez_compressed(d["file"][:-4] + "_thumbs.npz", **thumbs)
    meta = {"id": d["id"], "key": d["key"], "parts": d["parts"], "frames": n, "fps": B.fps, "size": [B.W, B.H],
            "render_s": round(time.time() - t0, 1), "src": os.path.relpath(d["path"], B.root), "start": d["start"]}
    json.dump(meta, open(d["meta"], "w"), indent=1)
    return meta



FAST_BLUR_FH = 600   # px (frame coords); above this plib full-res gaussian costs seconds per frame at 4K (2400 px box: 20 s)


def fast_blur_frame(plib, f, polys):
    """Pipeline fix 2026-11-22 (Sakura Israel, approved by the conductor): plib.blur_frame runs GaussianBlur sigma=fh/4 on the
    full-res float ROI; a 2400 px box at 4K took 20 s/frame (C073 = hours). For big boxes do the same operations in the
    mosaic domain: mosaic cells (block = fh/6) -> gaussian with sigma/block ON THE CELL IMAGE -> upscale. Coverage is identical
    (hard alpha 1.0 inside the polygon, feather only outside, mask built at 1/4 res and upscaled); obscuring is equal or
    stronger (the cell image carries no detail finer than a cell). Small boxes go through plib.blur_frame unchanged."""
    import cv2
    small = [q for q in polys if max(q[1], 8.0) < FAST_BLUR_FH]
    if small: f = plib.blur_frame(f, small)
    H, W = f.shape[:2]
    for P, fh, a in polys:
        fh = max(fh, 8.0)
        if a <= 0 or fh < FAST_BLUR_FH: continue
        feather = max(2.0, fh * 0.06); pad = int(feather * 3 + 4)
        x0, y0 = np.floor(P.min(0)).astype(int) - pad; x1, y1 = np.ceil(P.max(0)).astype(int) + pad
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        if x1 - x0 < 4 or y1 - y0 < 4: continue
        rw, rh = x1 - x0, y1 - y0
        roi = f[y0:y1, x0:x1].astype(np.float32)
        blk = max(6, int(fh / 6))
        cells = cv2.resize(roi, (max(1, rw // blk), max(1, rh // blk)), interpolation=cv2.INTER_AREA)
        cells = cv2.GaussianBlur(cells, (0, 0), 1.1 * max(8.0, fh / 4.0) / blk, borderType=cv2.BORDER_REPLICATE)
        bl = cv2.resize(cells, (rw, rh), interpolation=cv2.INTER_LINEAR)
        q = 4; mw, mh = max(1, rw // q), max(1, rh // q)
        hard_s = np.zeros((mh, mw), np.float32)
        cv2.fillPoly(hard_s, [np.round((P - [x0, y0]) / q).astype(np.int32)], 1.0)
        k = int(feather * 2 / q) + 1
        soft_s = cv2.GaussianBlur(cv2.dilate(hard_s, np.ones((k, k), np.uint8)), (0, 0), max(0.5, feather / q))
        soft = cv2.resize(soft_s, (rw, rh), interpolation=cv2.INTER_LINEAR)
        hard = np.zeros((rh, rw), np.float32)
        cv2.fillPoly(hard, [np.round(P - [x0, y0]).astype(np.int32)], 1.0)
        m = np.maximum(hard, soft)[..., None] * a
        f[y0:y1, x0:x1] = np.clip(roi * (1 - m) + bl * m, 0, 255).astype(np.uint8)
    return f

def render_mezz_blur(B, d, ia, pre, body, common_out, seek):
    """Clips with privacy blur: decode+normalise -> rawvideo -> plib.blur_frame per frame (raw geometry, raw time = the
    frame's real pts) -> second ffmpeg runs stab/lut/look/fps/encode. 8-bit inside the blur pipe (plib works on uint8)."""
    sys.path.insert(0, PRIV); import plib
    info = d["info"]; w, h = info["w"], info["h"]; fs = d["fs"]
    pts = B.raw_pts(d["f"], d["path"]); j0 = int(np.argmin(np.abs(pts - d["start"])))
    n_src = int(math.ceil(d["n"] / B.fps * fs * d["speed"])) + 3
    # pipeline fix 2026-11-22 (Sakura Israel C030, speed 0.8372 + blur): the rawvideo pipe drops timestamps, so a speed setpts
    # in the decoder was lost and the clip came out short (255 of 301 frames). Decode at source timing and give the pipe the
    # slowed rate instead (-r fs*speed) - the encoder's fps conform then repeats frames exactly like the non-blur path.
    pre = ["setpts=PTS-STARTPTS" if x.startswith("setpts=(PTS-STARTPTS)/") else x for x in pre]
    rate_in = fs * d["speed"]
    dec = FF + ia + ["-noautorotate"] + (["-display_rotation", "0"] if d["info"].get("rot") else []) + ["-ss", "%.6f" % seek, "-i", d["path"], "-vf", ",".join(pre + ["format=bgr24"]),
                     "-frames:v", str(n_src), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    # e2e 2026-11-22: vidstabtransform on the packed bgr24 pipe crashed ffmpeg (SIGBUS after 2 frames, C021 = blur + stab);
    # convert to planar YUV first, with an explicit bt709 matrix (an untagged rgb->yuv conversion defaults to bt601).
    graph = "[0:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv444p[bp];" + body("[bp]")
    enc = FF + ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "%dx%d" % (w, h), "-r", "%.6f" % rate_in, "-i", "-",
                "-filter_complex", graph] + common_out
    k = d["tracks"][0].get("rot", 0)
    pd = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=w * h * 3 * 2)
    pe = subprocess.Popen(enc, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    fsz = w * h * 3; i = 0; blurred = 0
    try:
        while True:
            buf = pd.stdout.read(fsz)
            if len(buf) < fsz: break
            fr = np.frombuffer(buf, np.uint8).reshape(h, w, 3).copy()
            t = float(pts[min(j0 + i, len(pts) - 1)])
            up = plib.rot(fr, k) if k else fr
            polys = plib.polys_at(d["tracks"], t, up.shape)
            if polys:
                up = fast_blur_frame(plib, up, polys); blurred += 1
                fr = plib.rot(up, k, back=True) if k else up
            try: pe.stdin.write(np.ascontiguousarray(fr).tobytes())
            except BrokenPipeError: break
            i += 1
    finally:
        try: pe.stdin.close()
        except Exception: pass
        pd.kill(); pd.wait(); pe.wait()
    if pe.returncode: raise RuntimeError("%s blur pipe encode failed (rc %s, frames written %d): %s\nENC: %s\nDEC stderr: %s" % (
        d["id"], pe.returncode, i, pe.stderr.read().decode()[-800:], " ".join(enc)[-1500:], pd.stderr.read().decode()[-400:]))
    d["blurred_frames"] = blurred


def decode_small(path, frames=None, hw=True, ss=None, nframes=None):
    """Yield (index, rgb uint8 THUMB) of a video at 320x180; frames=None -> all. ss (s) + nframes = only that range (accurate
    input seek; the index restarts at 0 for the first decoded frame)."""
    W, H = THUMB
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4"] + (["-hwaccel", "videotoolbox"] if hw else []) + \
          (["-ss", "%.6f" % ss] if ss else []) + ["-i", path, "-vf", "scale=%d:%d:flags=area,format=rgb24" % (W, H)] + \
          (["-frames:v", str(nframes)] if nframes else []) + ["-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=W * H * 3 * 8)
    fsz = W * H * 3; i = 0
    try:
        while True:
            b = p.stdout.read(fsz)
            if len(b) < fsz: break
            yield i, np.frombuffer(b, np.uint8).reshape(H, W, 3), p
            i += 1
    finally:
        if p.poll() is None: p.kill()
        p.wait()


def mezz_thumbs(path, n):
    keep = {0, 1, max(0, n - 2), max(0, n - 1)}; out = {}; nb = 0
    for i, fr, _ in decode_small(path):
        if i in keep: out["f%d" % i] = fr.copy()
        nb = i + 1
    out["n"] = np.array(nb)
    return nb, out


# ----------------------------------------------------------------------------------------------------------- layers
def resolve_layers(B):
    """Overlay layers in FIXED order: picture (A) -> B clips -> in-frame VFX -> inserts -> graphics behind -> graphics over
    -> subtitles. Anchors (word id / clip id / raw position) are resolved through the timeline NOW (r11: they ride along)."""
    L = {"vfx": [], "inserts": [], "gfx_behind": [], "gfx_over": [], "subs": None}
    fo = B.fps
    # in-frame VFX (eb-vfx renders a composited plate: opaque unless it has alpha)
    for sp in sorted(glob.glob(B.P.path("30_elements/vfx/V*/spec.json"))):
        s = json.load(open(sp)); vid = s.get("id") or os.path.basename(os.path.dirname(sp))
        rf = (s.get("files") or {}).get("render") or "render.mp4"
        rp = rf if os.path.isabs(rf) else os.path.join(os.path.dirname(sp), os.path.basename(rf))
        if not os.path.exists(rp): B.notes.append("vfx %s: no render file -> skipped (owner eb-vfx)" % vid); continue
        F = None; src = s.get("src") or {}
        if src.get("f") is not None and src.get("s") is not None:     # place by raw position inside the clip that shows it
            for c in B.tl["clips"]:
                if c.get("f") == src["f"] and c.get("raw") and c["raw"][0] - 1e-3 <= src["s"] < c["raw"][1]:
                    F = c["tl_f"] + int(round((src["s"] - c["raw"][0]) * fo)); break
        if F is None and (s.get("anchor") or {}).get("word"):
            F = B.word_frame(s["anchor"]["word"], float(s["anchor"].get("offset", 0)))
        if F is None: B.warn.append("vfx %s: its plate/anchor is not on the timeline -> skipped" % vid); continue
        pv = B.probe(rp); n = int(round(pv["nb"] / pv["fps"] * fo)) if pv["nb"] else int(round(float(s.get("dur", 3)) * fo))
        alpha = (pv.get("pix_fmt") or "").startswith(("yuva", "rgba", "argb", "bgra", "gbrap"))
        if not alpha and pv["w"] < B.W:
            B.warn.append("vfx %s: opaque baked plate %dx%d placed over a %dx%d timeline - softer and NOT graded like its neighbours (eb-vfx should export an alpha layer)" % (vid, pv["w"], pv["h"], B.W, B.H))
        L["vfx"].append({"id": vid, "file": rp, "F": F, "n": n, "alpha": alpha, "sha": sha_file(rp), "fps": pv["fps"], "size": [pv["w"], pv["h"]]})
    # inserts
    for ip in sorted(glob.glob(B.P.path("30_elements/inserts/I*.json"))):
        s = json.load(open(ip)); iid = s.get("id") or os.path.basename(ip)[:-5]
        fp = B.P.path(s.get("file", "")) if s.get("file") else None
        if not fp or not os.path.exists(fp): B.notes.append("insert %s: file missing -> skipped" % iid); continue
        F = B.word_frame((s.get("anchor") or {}).get("word"), float((s.get("anchor") or {}).get("offset", 0))) if (s.get("anchor") or {}).get("word") else None
        if F is None: B.warn.append("insert %s: anchor word not on the timeline -> skipped" % iid); continue
        img = fp.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        L["inserts"].append({"id": iid, "file": fp, "F": F, "n": int(round(float(s.get("dur", 3)) * fo)), "image": img, "sha": sha_file(fp)})
    # graphics
    for sp in sorted(glob.glob(B.P.path("30_elements/gfx/G*/spec.json"))):
        s = json.load(open(sp)); gid = s.get("id") or os.path.basename(os.path.dirname(sp))
        rp = os.path.join(os.path.dirname(sp), "render.mov"); rj = os.path.join(os.path.dirname(sp), "render.json")
        if not os.path.exists(rp): B.notes.append("gfx %s: no render.mov yet -> skipped (owner eb-motion)" % gid); continue
        rjd = json.load(open(rj)) if os.path.exists(rj) else {}
        a = s.get("anchor") or {}
        if a.get("word"): F = B.word_frame(a["word"], float(a.get("offset", 0)))
        elif a.get("clip") and a["clip"] in B.tl_by: F = B.tl_by[a["clip"]]["tl_f"] + int(round(float(a.get("offset", 0)) * fo))
        else: F = None
        if F is None: B.warn.append("gfx %s: anchor %s not on the timeline (word cut out?) -> skipped, owner eb-motion" % (gid, a)); continue
        gfps = float(rjd.get("fps") or B.probe(rp)["fps"]); gfr = int(rjd.get("frames") or B.probe(rp)["nb"])
        n = int(round(gfr / gfps * fo))
        size = rjd.get("size") or [B.probe(rp)["w"], B.probe(rp)["h"]]
        if tuple(size) != (B.W, B.H) and not B.proxy:
            B.warn.append("gfx %s rendered at %dx%d, timeline is %dx%d -> scaled in the assembler" % (gid, size[0], size[1], B.W, B.H))
        if abs(gfps - fo) > 0.01: B.notes.append("gfx %s at %g fps conformed to %g fps" % (gid, gfps, fo))
        # anchor word must still sit inside the graphic's own plate range (render_gfx picks the plate by the word too)
        row = {"id": gid, "file": rp, "F": F, "n": n, "fps": gfps, "size": size, "layer": s.get("layer", "over"),
               "sha": rjd.get("hash") or sha_file(rp), "anchor": a, "tl_s": round(F / fo, 3)}
        L["gfx_behind" if s.get("layer") in ("behind_model", "on_surface") else "gfx_over"].append(row)
    # subtitles
    sj = B.P.path("30_elements/subs/subs.json")
    if os.path.exists(sj):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import subs_render
        L["subs"] = subs_render.build(B)
    else:
        B.notes.append("subs: 30_elements/subs/subs.json not present -> no subtitles in this build")
    if not glob.glob(B.P.path("30_elements/gfx/G*/spec.json")): B.notes.append("gfx: no graphics yet -> skipped")
    return L


# ----------------------------------------------------------------------------------------------------------- .srt sidecar
def srt_cues(B, layers):
    """[(F0, F1, [lines])] - the subtitle cues exactly as they are burned in: eb-subber's subs.mov timing (render.json cues f0/f1)
    when that overlay is used, else the assembler's own placed cues. Text = the CORRECTED cue lines from subs.json."""
    sub = layers.get("subs") or {}
    if not sub: return [], "no subtitles in this build"
    sj = B.P.load("30_elements/subs/subs.json", default={}) if B.P.exists("30_elements/subs/subs.json") else {}
    by = {q["id"]: q for q in sj.get("cues", [])}
    if str(sub.get("mode", "")).startswith("subber"):
        rj = B.P.load("30_elements/subs/render.json", default={})
        rows = [(int(c["f0"]), int(c["f1"]), c["id"]) for c in rj.get("cues", []) if c.get("f1", 0) > c.get("f0", 0)]
        src = "eb-subber render.json cue frames"
    else:
        rows = [(int(c["tl_f"]), int(c["tl_f"]) + int(c["n"]), c["id"]) for c in sub.get("cues", []) if c.get("n", 0) > 0]
        src = "assembler-placed cues"
    out = []
    for F0, F1, qid in sorted(rows):
        q = by.get(qid) or {}
        lines = [l.strip() for l in (q.get("lines") or [q.get("text", "")]) if l and l.strip()]
        if lines: out.append((F0, min(F1, B.total), lines, qid))
    return out, src


def _srt_tc(sec):
    ms = int(round(sec * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s_, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s_, ms)


def write_srt(B, layers, out_rel="50_build/FINAL.srt"):
    """oftv-check wants an .srt next to the final: one SRT entry per on-screen subtitle cue (its corrected lines, 1-2 lines
    exactly as burned in), timeline times from frames. Rewritten on every full build. Returns info for build.json."""
    cues, src = srt_cues(B, layers)
    p = B.P.path(out_rel)
    if not cues:
        if os.path.exists(p):   # stale sidecar of an older build must not survive (moved, never deleted)
            rj = B.P.path("50_build/cache/_rejected"); os.makedirs(rj, exist_ok=True)
            os.replace(p, os.path.join(rj, "%s_FINAL.srt" % time.strftime("%Y%m%d-%H%M%S")))
        return {"file": None, "why": src}
    L = []
    for i, (F0, F1, lines, qid) in enumerate(cues, 1):
        L += [str(i), "%s --> %s" % (_srt_tc(F0 / B.fps), _srt_tc(F1 / B.fps))] + lines + [""]
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write("\n".join(L))
    os.replace(tmp, p)
    return {"file": out_rel, "cues": len(cues), "source": src, "sha": sha_file(p)}


# ----------------------------------------------------------------------------------------------------------- audio
def read_audio(path, start=None, dur=None, sr=48000):
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if start is not None: cmd += ["-ss", "%.6f" % start]
    cmd += ["-i", path]
    if dur is not None: cmd += ["-t", "%.6f" % (dur + 0.05)]
    cmd += ["-map", "0:a:0", "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode: raise RuntimeError("audio read failed %s: %s" % (path, r.stderr.decode()[-400:]))
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2)


def build_audio(B, plans):
    """-> (path of a float32 stereo 48k raw file with EXACTLY total_frames/fps*48000 samples, info). No audio filter of any
    kind (no limiter, no resampling filter with delay): sound skill's master is taken as is, only padded/trimmed at the END."""
    sr = 48000; total = int(round(B.total / B.fps * sr))
    master = B.P.path("30_elements/music/mix_master.wav")
    stems = [B.P.path(x) for x in ("30_elements/voice/stem_voice.wav", "30_elements/voice/stem_amb.wav",
                                   "30_elements/music/stem_music.wav", "30_elements/sfx/stem_sfx.wav")]
    info = {}
    if os.path.exists(master):
        a = read_audio(master); info = {"source": "30_elements/music/mix_master.wav", "sha": sha_file(master)}
    elif any(os.path.exists(s) for s in stems):
        have = [s for s in stems if os.path.exists(s)]; a = None
        for s in have:
            x = read_audio(s); a = x if a is None else (np.pad(a, ((0, max(0, len(x) - len(a))), (0, 0)))[:max(len(a), len(x))] + np.pad(x, ((0, max(0, len(a) - len(x))), (0, 0))))
        info = {"source": "stems summed (no master yet)", "stems": [os.path.relpath(s, B.root) for s in have], "sha": sha_obj([sha_file(s) for s in have])}
        B.notes.append("audio: no mix_master.wav - stems summed without gain (sound skill should deliver the master)")
    else:
        # raw guide: each A clip's own camera audio, sample-exact on the same frames as the picture (+ B clips with keep_audio)
        parts = []; a = np.zeros((total, 2), np.float32)
        for d in plans:
            if d["track"] != "A" and not B.edl_by[d["id"]].get("keep_audio"): continue
            row = B.tl_by[d["id"]]; s0 = int(round(row["tl_f"] / B.fps * sr)); ns = int(round(d["n"] / B.fps * sr))
            x = read_audio(B.raw_path(d["f"]), d["start"], ns / sr)[:ns]
            if len(x) < ns: x = np.pad(x, ((0, ns - len(x)), (0, 0)))
            if d["track"] == "A": a[s0:s0 + ns] = x
            else: a[s0:s0 + ns] += x
            parts.append([d["id"], d["f"], round(d["start"], 5), ns])
        info = {"source": "raw guide (camera audio of the A clips, unprocessed)", "parts": parts, "sha": sha_obj(parts)}
        B.notes.append("audio: no sound stems/master yet -> RAW camera audio of the A clips as a sync guide (not mixed, not levelled)")
    diff = len(a) - total
    # CONTRACTS v2: every stem and the master are EXACTLY frames/fps*48000 samples (ebio.Project.audio_samples); any difference is
    # a contract break by the sound skill (reported per file), the assembler only pads/trims the END so the final stays valid.
    if info.get("source", "").startswith(("30_elements", "stems")):
        for rel in ["30_elements/music/mix_master.wav"] + ["30_elements/%s" % x for x in ("voice/stem_voice.wav", "voice/stem_amb.wav", "music/stem_music.wav", "sfx/stem_sfx.wav")]:
            if B.P.exists(rel):
                ok_, msg = B.P.check_stem(rel, sr, B.tl)
                info.setdefault("stem_lengths", {})[rel] = msg
                if not ok_: B.warn.append("audio CONTRACT: " + msg)
    if diff and abs(diff) > sr / B.fps: B.warn.append("audio: sound master is %+d samples (%.0f ms) off the video length - padded/trimmed at the end; sound was built on another timeline?" % (diff, diff / sr * 1000))
    elif diff: B.warn.append("audio: sound master is %+d samples off the exact length (contract: 0) - padded/trimmed at the end" % diff)
    a = a[:total] if diff > 0 else np.pad(a, ((0, -diff), (0, 0)))
    info.update({"samples": total, "length_fix_samples": int(-diff)})
    peak = float(np.abs(a).max()) if len(a) else 0.0
    if peak > 1.0: B.warn.append("audio: sample peak %.2f > 1.0 - will clip in AAC (sound skill's master must stay under the corridor)" % peak)
    p = B.P.path("50_build/cache/audio/final_%s.f32" % ("proxy" if B.proxy else "full"))
    os.makedirs(os.path.dirname(p), exist_ok=True); a.astype("<f4").tofile(p)
    return p, info


# ----------------------------------------------------------------------------------------------------------- final pass
def final_encoder(B, codec):
    if B.proxy: return ["-c:v", "h264_videotoolbox", "-b:v", "6M", "-profile:v", "high"], "nv12"
    bps = FINAL_BPS_4K60 * (B.W * B.H * B.fps) / (3840 * 2160 * 60.0); bps = max(bps, 16e6 if B.W >= 3840 else 12e6)
    if codec == "h264": return ["-c:v", "h264_videotoolbox", "-b:v", "%dM" % int(bps / 1e6), "-profile:v", "high"], "nv12"
    return ["-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "%dM" % int(bps / 1e6), "-tag:v", "hvc1"], "p010le"


def final_pass(B, plans, layers, audio_path, out, codec="hevc"):
    fo = B.fps; inputs = []; g = []
    A = [d for d in plans if d["track"] == "A"]
    lst = os.path.join(B.cache, "_concat_A.txt")
    with open(lst, "w") as f:
        f.write("ffconcat version 1.0\n")
        for d in A: f.write("file '%s'\nduration %.9f\n" % (d["file"], d["n"] / fo))
    inputs += ["-hwaccel", "videotoolbox", "-f", "concat", "-safe", "0", "-i", lst]
    g.append("[0:v]setpts=N/(%g*TB),format=yuv420p10le[b0]" % fo)       # exact frame clock (no container rounding)
    cur, k, idx = "[b0]", 0, 1
    def ov(label, F, n, opaque):
        nonlocal cur, k
        k += 1; o = "[o%d]" % k
        g.append("%s[%s]overlay=eof_action=pass:repeatlast=0:format=yuv420p10:enable='between(n,%d,%d)'%s" % (cur, label, F, F + n - 1, o))
        cur = o
    for d in [d for d in plans if d["track"] != "A"]:
        row = B.tl_by[d["id"]]
        inputs += ["-hwaccel", "videotoolbox", "-i", d["file"]]
        g.append("[%d:v]setpts=N/(%g*TB)+%d/(%g*TB),format=yuv420p10le[s%d]" % (idx, fo, row["tl_f"], fo, idx))
        ov("s%d" % idx, row["tl_f"], d["n"], True); idx += 1
    order = layers["vfx"] + layers["inserts"] + layers["gfx_behind"] + layers["gfx_over"]
    for it in order:
        fmt = "yuva420p10le" if it.get("alpha", True) else "yuv420p10le"
        if it.get("image"): inputs += ["-loop", "1", "-framerate", "%g" % fo, "-t", "%.6f" % (it["n"] / fo), "-i", it["file"]]
        else: inputs += ["-i", it["file"]]
        chain = []
        if not it.get("image") and abs(it.get("fps", fo) - fo) > 0.01: chain.append("fps=%g" % fo)
        sz = it.get("size")
        if it.get("image") or (sz and tuple(sz) != (B.W, B.H)):
            chain.append("scale=%d:%d:force_original_aspect_ratio=decrease:flags=lanczos,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black@0" % (B.W, B.H, B.W, B.H))
        chain.append("setpts=N/(%g*TB)+%d/(%g*TB)" % (fo, it["F"], fo)); chain.append("format=%s" % fmt)
        g.append("[%d:v]%s[s%d]" % (idx, ",".join(chain), idx)); ov("s%d" % idx, it["F"], it["n"], False); idx += 1
    if layers.get("subs") and layers["subs"].get("file") and not layers["subs"].get("concat"):
        inputs += ["-i", layers["subs"]["file"]]
        g.append("[%d:v]fps=%g,setpts=N/(%g*TB),format=yuva420p10le[s%d]" % (idx, fo, fo, idx))
        ov("s%d" % idx, 0, B.total, False); idx += 1
    if layers.get("subs") and layers["subs"].get("concat"):
        inputs += ["-f", "concat", "-safe", "0", "-i", layers["subs"]["concat"]]
        g.append("[%d:v]fps=%g,setpts=N/(%g*TB),format=yuva420p10le[s%d]" % (idx, fo, fo, idx))
        ov("s%d" % idx, 0, B.total, False); idx += 1
    enc, fmt = final_encoder(B, codec)
    fade_n = int(os.environ.get("EB_FADE_OUT_FRAMES", "0") or 0)       # optional end fade-to-black over the last n frames (2026-11-23, Sakura v12)
    g.append("%s%sformat=%s[vout]" % (cur, ("fade=t=out:s=%d:n=%d," % (B.total - fade_n, fade_n)) if fade_n > 0 else "", fmt))
    inputs += ["-f", "f32le", "-ar", "48000", "-ac", "2", "-i", audio_path]
    graph = ";".join(g)
    gp = os.path.join(B.cache, "_final_graph.txt"); open(gp, "w").write(graph)
    cmd = FF + inputs + ["-/filter_complex", gp, "-map", "[vout]", "-map", "%d:a" % idx, "-frames:v", str(B.total)] + enc + TAGS + \
          ["-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-movflags", "+faststart", "-f", "mp4", out]
    t0 = time.time(); run(cmd)
    return {"sec": round(time.time() - t0, 1), "graph": os.path.relpath(gp, B.root), "inputs": idx + 1}


# ----------------------------------------------------------------------------------------------------------- checks
def merge_ranges(rs, total):
    out = []
    for a, b in sorted((max(0, a), min(total, b)) for a, b in rs if b > a):
        if out and a <= out[-1][1]: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return out


def scan_final(B, path, plans, layers, ranges=None):
    """Full decode of EVERY frame (decoder errors, frame count, black/flash frames) + boundary check: first/last frame of every
    clip in the final vs the same frame of its mezzanine (median |diff| of luma at 320x180: overlays like subtitles/cards change
    < 50 % of the pixels so the median ignores them; a black, flash or neighbouring-shot frame does not)."""
    t0 = time.time()
    want = {}
    cover = {}   # final frame index -> top opaque picture clip id
    for d in plans:
        row = B.tl_by[d["id"]]
        for i in range(row["tl_f"], row["tl_f"] + d["n"]):
            if d["track"] != "A" or i not in cover: cover[i] = d["id"]
    for d in plans:
        row = B.tl_by[d["id"]]; F0, F1 = row["tl_f"], row["tl_f"] + d["n"] - 1
        for F, which in ((F0, "first"), (F1, "last")):
            if cover.get(F) == d["id"]: want.setdefault(F, []).append((d, which))
    luma, frames, err = {}, {}, ""
    spans = merge_ranges(ranges, B.total) if ranges else [[0, None]]
    if ranges:   # scoped scan (rebuild without --final): only the changed clips/layers + their seams are decoded
        want = {F: v for F, v in want.items() if any(a <= F < b for a, b in spans)}
    for a, b in spans:
        p = None
        it = decode_small(path, hw=False) if b is None else decode_small(path, hw=False, ss=a / B.fps, nframes=b - a)
        for j, fr, p in it:
            i = a + j
            y = fr.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
            luma[i] = (float(y.mean()), float(y.std()))
            if i in want or (i - 1) in want or (i + 1) in want: frames[i] = fr.copy()
        if p is not None and p.stderr: err += p.stderr.read().decode(errors="replace")
    n = len(luma)
    expect_dec = sum((b if b is not None else B.total) - a for a, b in spans)
    res = {"scope": "scoped" if ranges else "full", "ranges": spans if ranges else None,
           "frames_decoded": n, "frames_expected": expect_dec if ranges else B.total, "decoder_errors": [l for l in err.splitlines() if l.strip()][:20]}
    if ranges:
        _, _, nb_all = durations(path); res["frames_in_container"] = nb_all
    idx = sorted(luma)
    lmd = {i: luma[i][0] for i in idx}; sdd = {i: luma[i][1] for i in idx}
    lm = np.array([lmd.get(i, 128.0) for i in range(max(idx) + 1)]) if idx else np.zeros(0)   # gaps (not decoded) = neutral
    sd = np.array([sdd.get(i, 50.0) for i in range(max(idx) + 1)]) if idx else np.zeros(0)
    n_all = len(lm)
    res["black_frames"] = [int(i) for i in np.where((lm < 16) & (sd < 6))[0]][:50]
    fl = []
    for i in range(1, n_all - 1):
        if not (i in lmd and i - 1 in lmd and i + 1 in lmd): continue
        if (lm[i] - lm[i - 1] > 40 and lm[i] - lm[i + 1] > 40) or (lm[i - 1] - lm[i] > 40 and lm[i + 1] - lm[i] > 40): fl.append(i)
    res["flash_frames"] = fl[:50]
    bnd = []
    def mad(a, b):
        ya = a.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        yb = b.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        return float(np.median(np.abs(ya - yb)))
    for F, lst in sorted(want.items()):
        for d, which in lst:
            th = np.load(d["file"][:-4] + "_thumbs.npz")
            m_n = int(th["n"]); ref = th["f0"] if which == "first" else th["f%d" % (m_n - 1)]
            nb = th["f1"] if which == "first" else th["f%d" % (m_n - 2)]
            fr = frames.get(F)
            if fr is None: bnd.append({"clip": d["id"], "frame": F, "which": which, "result": "FAIL", "why": "frame not decoded"}); continue
            m0 = mad(fr, ref); m1 = mad(fr, nb)
            other = frames.get(F - 1 if which == "first" else F + 1)
            mo = mad(fr, other) if other is not None else None
            ok = m0 <= 6.0 and not (mo is not None and mo + 0.5 < m0 and m0 > 2.0)
            bnd.append({"clip": d["id"], "frame": F, "tl": round(F / B.fps, 3), "which": which, "mad_vs_mezz": round(m0, 2),
                        "mad_vs_mezz_neighbour": round(m1, 2), "mad_vs_final_neighbour": None if mo is None else round(mo, 2),
                        "luma": round(float(lm[F]), 1) if F < len(lm) else None, "result": "PASS" if ok else "FAIL"})
    res["boundaries"] = bnd
    res["sec"] = round(time.time() - t0, 1)
    v, a, nbf = durations(path)
    res["video_dur"], res["audio_dur"] = v, a
    res["av_len_diff_ms"] = None if (v is None or a is None) else round((a - v) * 1000, 1)
    fails = []
    if res["decoder_errors"]: fails.append("decoder errors")
    if not ranges and n != B.total: fails.append("frame count %d != %d" % (n, B.total))
    if ranges and (n != expect_dec or res.get("frames_in_container") != B.total):
        fails.append("scoped scan: decoded %d of %d range frames, container has %s of %d" % (n, expect_dec, res.get("frames_in_container"), B.total))
    if res["black_frames"]: fails.append("black frames %s" % res["black_frames"][:5])
    if any(b["result"] == "FAIL" for b in bnd): fails.append("boundary frames %s" % [b["clip"] + ":" + b["which"] for b in bnd if b["result"] == "FAIL"])
    if res["av_len_diff_ms"] is not None and abs(res["av_len_diff_ms"]) > 1000 / B.fps + 1: fails.append("audio length != video length (%s ms)" % res["av_len_diff_ms"])
    res["flash_note"] = "flash frames are reported, not failed (real flashes exist in footage); look at them" if fl else ""
    res["verdict"] = "FAIL" if fails else "PASS"; res["fails"] = fails
    return res


def run_sync(B, video, out=None, clips=None):
    cmd = ["nice", "-n", "10", PY, SYNC, "check", B.root, video, "--checked", "proxy" if B.proxy else "final"]
    if out: cmd += ["--out", out]
    if clips: cmd += ["--clips", ",".join(clips)]       # scoped re-check: other clips reuse their rows (coverage scope "scoped")
    t0 = time.time(); r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    js = out or B.P.path(ebio.check_rel("c_sync", "final"))   # CONTRACTS v2: 40_checks/c_sync__final.json
    j = json.load(open(js)) if os.path.exists(js) else {}
    return {"verdict": j.get("verdict", "FAIL" if r.returncode else "?"), "file": os.path.relpath(js, B.root), "sec": round(time.time() - t0, 1),
            "stderr_tail": r.stderr[-3000:], "json": j}
