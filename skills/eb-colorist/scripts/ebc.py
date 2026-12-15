#!/usr/bin/env python3
"""ebc - shared helpers for eb-colorist (colour / stab / look). Not run directly.

Target addressing (every script takes --target):
  C001            a clip of the locked EDL (raw range from ebio.clip_raw_range) -> writes into <project>/30_elements/...
  F12             a whole raw file                                      -> needs --out (scratch); key = F12
  F12:3.5-9.0     a raw range (raw seconds)                             -> needs --out (scratch); key = F12_3.5-9.0
Raw files never get written into 30_elements (clip ids do not exist before the cutter locks the EDL).

Input normalisation: iPhone HLG / Dolby Vision 10-bit (bt2020 + arib-std-b67, e.g. Sakura F84-F88) is tone-mapped to
SDR bt709 BEFORE anything is measured or graded. Default = VideoToolbox (Apple's own HDR->SDR, hardware, looks like the
phone shows it); fallback = zscale+tonemap=mobius (software, ~5x slower at 4K). SDR bt709 sources pass unchanged.
"""
import json, os, re, subprocess, sys
import numpy as np, cv2

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, EDITOR + "/tools")
OFTV_COLOR = os.path.expanduser("~/.claude/skills/oftv-color/scripts")
sys.path.insert(0, OFTV_COLOR)
import ebio  # noqa: E402
from color_check import skin_mask, face_region, small, lab, skin_pixels  # noqa: E402,F401  (reused, not rewritten)

PY = os.path.expanduser("~/Apps/_venvs/engine/bin/python")
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FF = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4"]

VT_IN = ["-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld"]
VT_NORM = "scale_vt=color_matrix=bt709:color_primaries=bt709:color_transfer=bt709,hwdownload,format=p010le"
SW_NORM = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p10le"


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,pix_fmt,color_transfer,color_primaries,r_frame_rate:stream_side_data=rotation",
                          "-of", "json", path], capture_output=True, text=True).stdout
    s = json.loads(out)["streams"][0]
    n, d = s.get("r_frame_rate", "30/1").split("/")
    return {"w": s["width"], "h": s["height"], "pix_fmt": s.get("pix_fmt"), "trc": s.get("color_transfer"),
            "prim": s.get("color_primaries"), "fps": float(n) / float(d),
            "hdr": s.get("color_transfer") in ("arib-std-b67", "smpte2084")}


class Target:
    """One clip (C###) or raw range (F##[:s-e]) with everything needed to read its frames."""

    def __init__(self, project, spec, out=None):
        self.P = ebio.Project(project)
        src = {f["id"]: f for f in self.P.load("10_analysis/sources.json")["files"]}
        m = re.match(r"^(F\d+)(?::([\d.]+)-([\d.]+))?$", spec)
        if spec.startswith("C"):
            edl = self.P.load("20_plan/edl.json")
            c = next((c for c in edl["clips"] if c["id"] == spec), None)
            if not c: raise SystemExit("clip %s not in edl.json" % spec)
            self.f = c["f"]; self.s, self.e = self.P.clip_raw_range(c); self.key = spec; self.clip = spec
            self.outdir = self.P.path("30_elements")
            self.shot = c.get("shot")
        elif m:
            self.f = m.group(1); self.clip = None; self.shot = None
            fd = src[self.f]["dur"]
            self.s = float(m.group(2)) if m.group(2) else 0.0
            self.e = float(m.group(3)) if m.group(3) else fd
            self.key = self.f if not m.group(2) else "%s_%s-%s" % (self.f, m.group(2), m.group(3))
            if not out: raise SystemExit("raw targets need --out <scratch dir> (never write raw ids into 30_elements)")
            self.outdir = os.path.abspath(out)
        else:
            raise SystemExit("bad --target %s (C001 | F12 | F12:3.5-9.0)" % spec)
        self.src = src[self.f]
        self.path = self.P.path(self.src["path"])
        self.info = probe(self.path)
        self.fps = self.info["fps"]
        self.hdr = self.info["hdr"]

    # ---- ids for contract files: K/T/L share the clip number (C014 -> K014/T014/L014); raw tests use the raw key
    def fid(self, prefix):
        return prefix + self.clip[1:] if self.clip else "%s_%s" % (prefix, self.key)

    def rel(self, sub, name):
        p = os.path.join(self.outdir, sub, name); os.makedirs(os.path.dirname(p), exist_ok=True); return p

    def daypart(self):
        """from shots.json (analyst) when present, else None (scripts then measure)."""
        if self.shot and self.P.exists("10_analysis/shots.json"):
            for r in self.P.load("10_analysis/shots.json")["shots"]:
                if r["id"] == self.shot: return (r.get("look") or {}).get("daypart")
        return None

    # ---- input normalisation: returns (input args before -i, filter prefix)
    def norm(self, hw=True):
        if not self.hdr: return ([], "")
        return (VT_IN, VT_NORM) if hw else ([], SW_NORM)

    def norm_desc(self):
        return {"hdr": self.hdr, "trc": self.info["trc"], "vt": {"input_args": VT_IN, "filter": VT_NORM} if self.hdr else None,
                "sw": SW_NORM if self.hdr else None}

    def frame(self, t, vf="", width=None, hw=True):
        """BGR uint8 frame at raw time t (seconds) after input normalisation + optional extra filter."""
        ia, nf = self.norm(hw)
        chain = ",".join(x for x in [nf, vf, ("scale=%d:-2" % width) if width else "", "format=bgr24"] if x)
        p = subprocess.run(FF + ia + ["-ss", "%.3f" % t, "-i", self.path, "-frames:v", "1", "-vf", chain,
                                      "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        img = cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            if hw and self.hdr: return self.frame(t, vf, width, hw=False)
            raise RuntimeError("no frame at %.2f in %s: %s" % (t, self.path, p.stderr.decode()[-300:]))
        return img

    def sample_times(self, n=5, margin=0.08):
        d = self.e - self.s; m = min(0.5, d * margin)
        return [self.s + m + (d - 2 * m) * (i + 0.5) / n for i in range(n)]


def save_json(path, data, schema, made_by="eb-colorist"):
    import datetime
    data = dict(data); data["schema"] = schema; data["made_by"] = made_by
    data["saved"] = datetime.datetime.now().isoformat(timespec="seconds")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(data, open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(path + ".tmp", path)
    return path


def skin_stats(bgr):
    """face-gated skin stats on the shared MEAS_W frame (oftv-color definition). None when no dominant face."""
    px, L = skin_pixels(bgr)
    if px is None: return None
    mu = px.mean(0)
    return {"lab": [round(float(x), 2) for x in mu], "hue": round(float(np.degrees(np.arctan2(mu[2], mu[1])) % 360), 1),
            "chroma": round(float(np.hypot(mu[1], mu[2])), 2), "n": int(len(px))}


def frame_stats(bgr):
    s = small(bgr); g = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
    L = lab(s); C = np.hypot(L[..., 1], L[..., 2]); n = (C < 12) & (L[..., 0] > 20) & (L[..., 0] < 90)
    r = {"luma": round(float(g.mean() / 255), 4), "clip_hi_pct": round(float((g >= 250).mean() * 100), 2),
         "clip_lo_pct": round(float((g <= 5).mean() * 100), 2)}
    if n.mean() > 0.02: r["cast_ab"] = [round(float(L[n][:, 1].mean()), 2), round(float(L[n][:, 2].mean()), 2)]
    return r


def dE00(a, b):
    import colour
    return round(float(colour.delta_E(np.array(a, float), np.array(b, float), method="CIE 2000")), 2)


def apply_cube(bgr, cube_path):
    import colour
    lut = colour.read_LUT(cube_path)
    o = np.clip(lut.apply(bgr[..., ::-1].astype(np.float64) / 255.0), 0, 1)
    return (o[..., ::-1] * 255 + 0.5).astype(np.uint8)


def load_ref(ref_json):
    r = json.load(open(ref_json))
    return r


def sun_elevation(path):
    """Sun elevation (deg) at capture time + place from the iPhone's own metadata (CreationDate with tz + GPS), or None.
    Used to tell night/dusk from day without guessing from pixels (a lit plaza at 19:18 measured luma 0.40 = 'day').
    GPS is read locally and never written to any output - only the elevation is kept."""
    import datetime, math
    out = subprocess.run(["exiftool", "-s3", "-n", "-CreationDate", "-GPSCoordinates", path], capture_output=True, text=True).stdout.split("\n")
    try:
        dt = datetime.datetime.strptime(out[0].strip()[:25], "%Y:%m:%d %H:%M:%S%z").astimezone(datetime.timezone.utc)
        lat, lon = [float(x) for x in out[1].split()[:2]]
    except Exception:
        return None
    doy = dt.timetuple().tm_yday; hr = dt.hour + dt.minute / 60 + dt.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hr - 12) / 24)
    decl = 0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    tst = hr * 60 + eqt + 4 * lon; ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return round(math.degrees(math.asin(max(-1, min(1, cz)))), 1)


# ---- camera kind per raw file (2026-11-22, brain k_ref_34/36/63: action cam / 360 / drone / fisheye vs the main camera)
CAM_KINDS = [("360", r"insta360|theta|360|qoocam|max\b"), ("action", r"gopro|hero\d|osmo action|action ?\d|akaso|sjcam|insta360 (one )?r"),
             ("drone", r"\bfc\d{3,4}|mavic|dji mini|dji air|phantom|avata|autel"), ("fisheye", r"fisheye|fish-eye"),
             ("ultrawide", r"ultra ?wide"), ("front", r"front")]


def camera(P, f):
    """{"make","model","lens","kind"} of raw file f (exiftool, cached in 50_build/cache/colorist/cameras.json).
    kind: main | ultrawide | front | action | 360 | drone | fisheye (first regex match on make+model+lens)."""
    cp = P.path("50_build/cache/colorist/cameras.json"); os.makedirs(os.path.dirname(cp), exist_ok=True)
    cache = json.load(open(cp)) if os.path.exists(cp) else {}
    if f in cache: return cache[f]
    src = P.sources().get(f, {}); path = P.path(src.get("path", ""))
    out = subprocess.run(["exiftool", "-T", "-Make", "-Model", "-LensModel", path], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    mk, md, ln = (out.stdout.strip().split("\t") + ["-", "-", "-"])[:3]
    txt = " ".join([mk, md, ln]).lower(); kind = "main"
    for k, rx in CAM_KINDS:
        if re.search(rx, txt): kind = k; break
    cache[f] = {"make": mk, "model": md, "lens": ln, "kind": kind}
    json.dump(cache, open(cp, "w"), indent=1)
    return cache[f]
