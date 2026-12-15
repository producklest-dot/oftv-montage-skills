"""Shared helpers for eb-vfx: probing, frame decode/encode through ffmpeg pipes, clip hashing, cache paths."""
import hashlib, json, os, subprocess
import numpy as np

CACHE = "/Volumes/CLAUDE/3_Work/cache/eb-vfx"
EDITOR_TOOLS = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools"


def probe(path):
    """Size AFTER rotation (what ffmpeg decodes), fps, duration, colour transfer."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate,color_transfer:stream_side_data=rotation:format=duration",
                          "-of", "json", path], capture_output=True, text=True).stdout
    d = json.loads(out); s = d["streams"][0]
    w, h = s["width"], s["height"]
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd: rot = int(sd["rotation"])
    if abs(rot) in (90, 270): w, h = h, w
    n, dd = s["r_frame_rate"].split("/")
    return {"w": w, "h": h, "fps": float(n) / float(dd), "dur": float(d["format"]["duration"]),
            "transfer": s.get("color_transfer", ""), "rotation": rot}


def clip_hash(path):
    """Fast content hash: size + first and last 4 MB (raw clips are read-only, this is stable)."""
    st = os.stat(os.path.realpath(path)); h = hashlib.sha1(str(st.st_size).encode())
    with open(path, "rb") as f:
        h.update(f.read(4 << 20))
        if st.st_size > 8 << 20:
            f.seek(-(4 << 20), 2); h.update(f.read())
    return h.hexdigest()[:16]


def read_frames(path, s=None, e=None, size=None, fps=None):
    """Yield RGB uint8 frames (H,W,3). size=(w,h) scales; s/e in clip seconds (accurate seek)."""
    info = probe(path)
    w, h = size or (info["w"], info["h"])
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4"]
    if s is not None: cmd += ["-ss", "%.3f" % s]
    cmd += ["-i", path]
    if e is not None: cmd += ["-t", "%.3f" % (e - (s or 0.0))]
    vf = []
    if fps: vf.append("fps=%s" % fps)
    if size: vf.append("scale=%d:%d:flags=area" % (w, h))
    if vf: cmd += ["-vf", ",".join(vf)]
    cmd += ["-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n: break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close(); p.wait()


class Writer:
    """Pipe RGB frames into ffmpeg. codec: 'h264' (review), 'prores' (ProRes 422 HQ master), 'png' (sequence dir)."""
    def __init__(self, out, w, h, fps, codec="h264", audio_from=None, audio_ss=None, audio_t=None):
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h),
               "-r", "%g" % fps, "-i", "-"]
        if audio_from:
            cmd += ["-ss", "%.3f" % (audio_ss or 0), "-t", "%.3f" % audio_t, "-i", audio_from, "-map", "0:v", "-map", "1:a?", "-c:a", "aac", "-b:a", "192k"]
        cmd += ["-threads", "4"]
        if codec == "prores":
            cmd += ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p"]
        cmd += [out]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, rgb): self.p.stdin.write(np.ascontiguousarray(rgb, np.uint8).tobytes())

    def close(self): self.p.stdin.close(); self.p.wait()


def save_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"; json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, path)
