"""Shared helpers for eb-cutter scripts (audio energy, VAD, words, sources, ffmpeg).
Every script takes the project folder as first argument. Writes only 20_plan/edl.json, edl.lock and 50_build/cache/cutter/."""
import json, os, subprocess, sys
import numpy as np

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EDITOR, "tools"))
import ebio  # noqa: E402

MADE_BY = "eb-cutter"
CACHE = "50_build/cache/cutter"
SR = 16000
HOP = 0.010          # energy frame hop (s)

# ---- thresholds (sources in SKILL.md "Numbers")
MARGIN_PREF = 0.20   # breath kept before onset / after offset (half of cutting-rhythm 0.4 s vlog target gap)
MARGIN_MIN = 0.10    # filler-removal: never cut closer than 0.1 s to a word
JOIN_GAP = 1.0       # cutting-rhythm min-gap (normal vlog): pauses under 1.0 s between consecutive phrases are kept whole
QUIET_DB = 6.0       # "quiet" = within 6 dB of the local noise floor
MIN_QUIET = 0.06     # a silence run must last >= 60 ms (shorter = stop-consonant closure inside a word)
STATIC_TALK_MAX = 12.0   # eb numbers dv_home_pace / profile d_pace: no static talk shot over 12 s
PUNCH = 1.25         # dv_home_motion: punch 120-140 %. e2e 2026-11-22: 1.20 read as "barely visible" (0:09-0:23 judged one static
                     # shot) -> 1.25 = the lowest VISIBLE punch (c_seam PUNCH_VISIBLE). 4K out from a 4K source: 1.25 = 3072 px crop
PUNCH_MAX = 1.30     # upscaled to 3840 - never more on a 4K output (open: c_quality has no punch-sharpness check yet, see SKILL.md)
BROLL_DUR = 2.5      # fix-static cutaway length (cutting-rhythm 2-4 s action / 3-6 s talk pieces)
STATIC_TARGET = 8.0  # fix-static splits a static run so pieces stay <= ~8 s (pace_3: angle/punch every 3-6 s; hard limit 12 s)


def project(argv):
    if len(argv) < 2:
        raise SystemExit("usage: %s <project_dir> [options]" % os.path.basename(argv[0]))
    P = ebio.Project(argv[1])
    os.makedirs(P.path(CACHE), exist_ok=True)
    return P


def cache(P, *parts):
    p = P.path(os.path.join(CACHE, *parts)); os.makedirs(os.path.dirname(p), exist_ok=True); return p


def sources(P):
    return {f["id"]: f for f in P.load("10_analysis/sources.json")["files"]}


def shots(P):
    return {s["id"]: s for s in P.load("10_analysis/shots.json")["shots"]}


def words_by_file(W):
    out = {}
    for w in W.values(): out.setdefault(w["f"], []).append(w)
    for f in out: out[f].sort(key=lambda w: w["s"])
    return out


def ffmpeg(*args):
    cmd = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-y"] + [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd), r.stderr[-800:]))


def wav(P, fid):
    """16 kHz mono float32 of the RAW clip audio (raw time base). Reuses the analyst wav if present."""
    for rel in ("50_build/cache/analyst/wav/%s.wav" % fid, CACHE + "/wav/%s.wav" % fid):
        if P.exists(rel): path = P.path(rel); break
    else:
        f = sources(P)[fid]; path = cache(P, "wav", fid + ".wav")
        ffmpeg("-i", P.path(f["path"]), "-map", "0:a:0", "-ac", "1", "-ar", SR, "-c:a", "pcm_s16le", path + ".tmp.wav")
        os.replace(path + ".tmp.wav", path)
    import soundfile as sf
    a, sr = sf.read(path, dtype="float32")
    if a.ndim > 1: a = a.mean(1)
    assert sr == SR, "wav must be 16 kHz: " + path
    return a


_env = {}
def energy_db(P, fid):
    """Band-passed (150-4000 Hz) short-time energy in dB, one value per 10 ms (25 ms window)."""
    if fid in _env: return _env[fid]
    from scipy.signal import butter, sosfiltfilt
    a = wav(P, fid)
    a = sosfiltfilt(butter(4, [150, 4000], btype="band", fs=SR, output="sos"), a)
    hop, win = int(HOP * SR), int(0.025 * SR)
    n = max(1, (len(a) - win) // hop + 1)
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    e = 10 * np.log10(np.mean(a[idx] ** 2, axis=1) + 1e-10)
    _env[fid] = e
    return e


def fr(t): return int(round(t / HOP))
def tm(i): return round(i * HOP + 0.0125, 3)   # centre of the 25 ms window


def local_levels(e, t, span=3.0):
    a, b = max(0, fr(t - span)), min(len(e), fr(t + span))
    seg = e[a:b] if b > a else e
    floor = float(np.percentile(seg, 10)); peak = float(np.percentile(seg, 97))
    return floor, peak


def quiet_runs(e, lo, hi, quiet_level, min_len=MIN_QUIET):
    """[(t0, t1)] runs of frames below quiet_level inside [lo, hi] lasting >= min_len."""
    a, b = max(0, fr(lo)), min(len(e), fr(hi))
    runs, start = [], None
    for i in range(a, b):
        q = e[i] < quiet_level
        if q and start is None: start = i
        if (not q or i == b - 1) and start is not None:
            end = i if not q else i + 1
            if (end - start) * HOP >= min_len: runs.append((tm(start) - 0.0125, tm(end) - 0.0125))
            start = None
    return runs


def speech_regions(P, fid):
    """Silero VAD (bundled with faster-whisper) speech regions in raw seconds, cached."""
    p = cache(P, "vad", fid + ".json")
    if os.path.exists(p): return json.load(open(p))
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    a = wav(P, fid)
    ts = get_speech_timestamps(a, VadOptions(min_silence_duration_ms=120, speech_pad_ms=0))
    reg = [[round(x["start"] / SR, 3), round(x["end"] / SR, 3)] for x in ts]
    json.dump(reg, open(p, "w")); return reg


def in_speech(reg, t):
    return any(s <= t <= e for s, e in reg)


def jload(p, default=None):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default


def jsave(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(d, open(p + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(p + ".tmp", p)
