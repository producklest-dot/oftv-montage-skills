"""Shared helpers for eb-analyst scripts. Every script takes the project folder as its first argument."""
import json, os, subprocess, sys

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EDITOR, "tools"))
import ebio  # noqa: E402

MADE_BY = "eb-analyst"
CACHE = "50_build/cache/analyst"          # analyst-owned cache inside the project (wavs, asr, metrics, sheets, notes)


def project(argv):
    if len(argv) < 2:
        raise SystemExit("usage: %s <project_dir> [options]" % os.path.basename(argv[0]))
    P = ebio.Project(argv[1])
    os.makedirs(P.path(CACHE), exist_ok=True)
    return P


def cache(P, *parts):
    p = P.path(os.path.join(CACHE, *parts))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def sources(P):
    return P.load("10_analysis/sources.json")["files"]


def raw_path(P, f):
    return P.path(f["path"])


def video_for_frames(P, f):
    """1080p proxy if finished (no .tmp sibling), else the raw file."""
    px = f.get("proxy") and P.path(f["proxy"])
    if px and os.path.exists(px) and os.path.getsize(px) > 0 and not os.path.exists(px + ".tmp.mp4"):
        return px, True
    return raw_path(P, f), False


def ffmpeg(*args):
    cmd = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-y"] + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd), r.stderr[-800:]))


def wav16(P, f):
    """16 kHz mono wav of the RAW clip audio (raw time base, no trimming)."""
    out = cache(P, "wav", f["id"] + ".wav")
    if not os.path.exists(out):
        ffmpeg("-i", raw_path(P, f), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out + ".tmp.wav")
        os.replace(out + ".tmp.wav", out)
    return out


def jload(path, default=None):
    if not os.path.exists(path):
        return default
    return json.load(open(path, encoding="utf-8"))


def jsave(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(data, open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)
