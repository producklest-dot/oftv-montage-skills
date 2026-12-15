#!/usr/bin/env python3
"""snd - shared, sample-exact audio helpers for eb-sound (no step may change length or add latency).

Every processing function takes a float32 array (n,) or (n, ch) and returns the SAME length.
`assert_aligned(ref, out, step)` must be called after every step: length equal and cross-correlation lag == 0.
"""
import os, sys, json, subprocess, math
import numpy as np
import soundfile as sf

SR = 48000
EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
sys.path.insert(0, os.path.join(EDITOR, "tools"))


# ---------------------------------------------------------------- io
def ff_extract(src, out, sr=SR, ch=1, ss=None, dur=None):
    """Decode audio of a media file to wav (float). ss/dur in seconds; sample-accurate (-ss after -i)."""
    has_a = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", src],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()
    if not has_a:   # e2e 2026-11-22: raw without an audio stream (F83) -> silence of the file's length (decode would crash)
        d = dur if dur is not None else float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                                                             capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()) - (ss or 0)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-t", "%.6f" % d, "-i", "anullsrc=r=%d:cl=%s" % (sr, "mono" if ch == 1 else "stereo"),
                        "-c:a", "pcm_f32le", out], check=True, stdin=subprocess.DEVNULL)
        return out
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "4", "-i", src]
    if ss is not None: cmd += ["-ss", "%.6f" % ss]
    if dur is not None: cmd += ["-t", "%.6f" % dur]
    cmd += ["-vn", "-ac", str(ch), "-ar", str(sr), "-c:a", "pcm_f32le", out]
    subprocess.run(cmd, check=True)
    return out


def read(path, mono=True):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    if mono: x = x.mean(1)
    return x, sr


def write(path, x, sr=SR, subtype="PCM_24"):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    sf.write(path, np.asarray(x, dtype="float32"), sr, subtype=subtype)
    return path


def fit_len(x, n):
    """Pad with zeros / trim to exactly n samples (used only where a tool returns +-few samples, then re-asserted)."""
    if len(x) == n: return x
    if len(x) > n: return x[:n]
    pad = np.zeros((n - len(x),) + x.shape[1:], dtype=x.dtype)
    return np.concatenate([x, pad])


# ---------------------------------------------------------------- alignment
def xcorr_lag(a, b, sr=SR, max_ms=200, win_s=3.0, points=4):
    """Lag (samples) of b relative to a, measured in `points` windows of loud content; returns list of lags.
    0 everywhere = sample-aligned. Uses FFT cross-correlation on band-limited (200-4000 Hz) envelopes-free signals."""
    a = a if a.ndim == 1 else a.mean(1); b = b if b.ndim == 1 else b.mean(1)
    n = min(len(a), len(b)); W = int(win_s * sr); M = int(max_ms / 1000 * sr)
    if n < W + 2 * M: W = max(int(0.5 * sr), n - 2 * M - 1)
    if W <= 0: return [0]
    # pick windows with most energy in a
    hop = max(1, (n - W - 2 * M) // 40)
    starts = list(range(M, max(M + 1, n - W - M), hop))
    # windows loud in BOTH signals (a muted region in b - e.g. removed foreign speech - must not be used)
    ea = np.array([float(np.sum(a[s:s + W] ** 2)) for s in starts]); eb = np.array([float(np.sum(b[s:s + W] ** 2)) for s in starts])
    en = list(np.minimum(ea / (ea.max() + 1e-20), eb / (eb.max() + 1e-20)))
    order = [starts[i] for i in np.argsort(en)[::-1]]
    chosen = []
    enmap = dict(zip(starts, en))
    for s in order:
        if enmap[s] < 0.05: break                       # only windows with real content in both signals
        if all(abs(s - c) > W for c in chosen): chosen.append(s)
        if len(chosen) >= points: break
    lags = []
    for s in sorted(chosen):
        x = a[s:s + W]; y = b[s - M:s + W + M]
        if np.sum(x ** 2) < 1e-10: continue
        L = 1 << int(math.ceil(math.log2(len(x) + len(y))))
        c = np.fft.irfft(np.fft.rfft(y, L) * np.conj(np.fft.rfft(x, L)), L)[:len(y) - len(x) + 1]
        # e2e 2026-11-22: NORMALISED cross-correlation - raw correlation peaked on a louder part of y (wordless ambience
        # clip with one loud event) and reported -5111 on an unchanged signal. Divide by each y window's energy.
        cs = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
        ey = cs[len(x):len(x) + len(c)] - cs[:len(c)]
        c = c / np.sqrt(np.maximum(ey, 1e-20) * float(np.sum(x.astype(np.float64) ** 2)))
        k = int(np.argmax(c))
        # e2e 2026-11-22: on stationary / periodic ambience (wordless teaser clips, hum) several peaks are equal within float
        # noise and argmax picked one 5111 samples away on an UNCHANGED signal (gain x1.0). Tie -> lag 0.
        if 0 <= M < len(c) and c[M] >= c[k] - 1e-6 * abs(c[k]): k = M
        lags.append(k - M)
    return lags or [0]


def assert_aligned(ref, out, step, log=None, sr=SR):
    """Hard gate after every step (lesson x_2 / level-only-desync): same length, xcorr lag 0 at every point."""
    rec = {"step": step, "len_ref": int(len(ref)), "len_out": int(len(out))}
    if len(ref) != len(out):
        rec["ok"] = False
        if log is not None: log.append(rec)
        raise AssertionError("%s: length changed %d -> %d samples" % (step, len(ref), len(out)))
    lags = xcorr_lag(ref, out, sr)
    rec["lags"] = lags; rec["ok"] = all(l == 0 for l in lags)
    if log is not None: log.append(rec)
    if not rec["ok"]:
        raise AssertionError("%s: sample offset %s (must be 0)" % (step, lags))
    return rec


# ---------------------------------------------------------------- loudness
def lufs(x, sr=SR):
    import pyloudnorm as pyln
    x = x if x.ndim == 2 else x[:, None]
    if len(x) < int(0.4 * sr): return -70.0
    v = pyln.Meter(sr).integrated_loudness(x.astype(np.float64))
    return float(v) if np.isfinite(v) else -70.0


def true_peak_db(x, sr=SR):
    """4x oversampled peak (ITU-R BS.1770 style approximation)."""
    from scipy.signal import resample_poly
    x = x if x.ndim == 1 else x.T
    y = resample_poly(x, 4, 1, axis=-1)
    p = float(np.max(np.abs(y))) if y.size else 0.0
    return 20 * math.log10(p + 1e-12)


def momentary(x, sr=SR, win=0.4, hop=0.1):
    """K-weighted loudness per window (LUFS-like, ungated) -> (times, values)."""
    from scipy.signal import lfilter
    x = x if x.ndim == 1 else x.mean(1)
    # K-weighting (BS.1770) biquads for 48k
    b1, a1 = [1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585]
    b2, a2 = [1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621]
    y = lfilter(b2, a2, lfilter(b1, a1, x)) if sr == 48000 else x
    W, H = int(win * sr), int(hop * sr)
    if len(y) < W: return np.array([0.0]), np.array([-70.0])
    c = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
    st = np.arange(0, len(y) - W + 1, H)
    ms = (c[st + W] - c[st]) / W
    return (st + W / 2) / sr, -0.691 + 10 * np.log10(ms + 1e-12)


def ebur_ffmpeg(path):
    """Reference measurement with ffmpeg ebur128 (I, LRA, TP) - same tool as oftv-sound/sound_check.py."""
    import re
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    s = r[r.rfind("Summary:"):]
    g = lambda k: float(re.search(k + r":\s*(-?[\d.]+|-inf)", s).group(1).replace("-inf", "-70"))
    return {"I": g("I"), "LRA": g("LRA"), "TP": g("Peak")}


# ---------------------------------------------------------------- zero-latency dynamics (offline, look-ahead without delay)
def smooth_gain(g, sr, attack_ms, release_ms):
    """One-pole smoothing of a gain curve, attack when gain falls, release when it rises; run forward+backward for
    look-ahead (the signal itself is never delayed)."""
    D = max(1, sr // 2000)                      # 0.5 ms control rate
    n = len(g); m = (n + D - 1) // D
    gp = np.concatenate([g, np.full(m * D - n, g[-1] if n else 1.0)])
    gc = gp.reshape(m, D).min(1)
    aa = math.exp(-1.0 / (2000 * attack_ms / 1000.0)); ar = math.exp(-1.0 / (2000 * release_ms / 1000.0))
    # backward pass: falls ahead of the peak (look-ahead = attack), never rises faster than instant
    b = gc.copy()
    for i in range(m - 2, -1, -1):
        b[i] = min(gc[i], aa * b[i + 1] + (1 - aa) * gc[i])
    # forward pass: rises slowly after the peak (release), falls instantly to b
    f = b.copy()
    for i in range(1, m):
        f[i] = min(b[i], ar * f[i - 1] + (1 - ar) * b[i]) if b[i] > f[i - 1] else b[i]
    return np.interp(np.arange(n), np.arange(m) * D + D / 2, f)


def limiter(x, ceiling_db=-1.0, sr=SR, attack_ms=2.0, release_ms=80.0, oversample=True, return_gain=False):
    """Offline peak limiter, zero latency by construction. Ceiling is checked on the 4x-oversampled signal."""
    thr = 10 ** (ceiling_db / 20)
    mono = x if x.ndim == 1 else np.max(np.abs(x), axis=1)
    pk = np.abs(mono)
    if oversample:
        from scipy.signal import resample_poly
        pk = np.max(np.abs(resample_poly(mono, 4, 1)).reshape(-1, 4), axis=1)[:len(mono)] if len(mono) else pk
    # peak hold over attack window so the gain reaches the target before the peak
    from scipy.ndimage import maximum_filter1d
    hold = maximum_filter1d(pk, size=max(1, int(sr * attack_ms / 1000) * 2 + 1))
    g = np.minimum(1.0, thr / np.maximum(hold, 1e-9))
    g = smooth_gain(g, sr, attack_ms, release_ms)
    g = np.minimum(g, np.minimum(1.0, thr / np.maximum(pk, 1e-9)))  # safety: never above ceiling
    y = (x * (g if x.ndim == 1 else g[:, None])).astype(np.float32)
    return (y, g) if return_gain else y


def level_rider(x, active, sr=SR, target_db=-20.0, max_up=10.0, max_down=12.0, win_s=0.4, smooth_ms=250.0):
    """'Radio-like' levelling: gain curve that brings the K-weighted short loudness of SPEECH to target_db.
    active: bool mask (len x) where speech is (from words.json or energy). Outside speech the gain is held
    (no pumping noise up in pauses). Zero latency: gain computed offline, applied sample-by-sample."""
    t, m = momentary(x, sr, win=win_s, hop=0.05)
    idx = np.clip((t * sr).astype(int), 0, len(x) - 1)
    act = active[idx]
    gain_db = np.where(act, np.clip(target_db - m, -max_down, max_up), np.nan)
    # hold last value through pauses
    if np.all(np.isnan(gain_db)): return x.copy(), np.zeros(len(x))
    last = np.nanmedian(gain_db)
    for i in range(len(gain_db)):
        if np.isnan(gain_db[i]): gain_db[i] = last
        else: last = gain_db[i]
    g = np.interp(np.arange(len(x)), idx, gain_db)
    from scipy.ndimage import uniform_filter1d
    g = uniform_filter1d(g, size=max(1, int(sr * smooth_ms / 1000)))
    return (x * (10 ** (g / 20))).astype(np.float32), g


def compressor(x, sr=SR, thr_db=-24.0, ratio=3.0, attack_ms=10.0, release_ms=150.0, knee_db=6.0):
    """Feed-forward RMS compressor, zero latency (offline envelope)."""
    from scipy.ndimage import uniform_filter1d
    p = uniform_filter1d((x if x.ndim == 1 else x.mean(1)).astype(np.float64) ** 2, size=max(1, int(sr * 0.01)))
    lv = 10 * np.log10(p + 1e-12)
    over = lv - thr_db
    gr = np.where(over <= -knee_db / 2, 0.0,
                  np.where(over >= knee_db / 2, over * (1 - 1 / ratio), (1 - 1 / ratio) * (over + knee_db / 2) ** 2 / (2 * knee_db)))
    g = 10 ** (-gr / 20)
    g = smooth_gain(g, sr, attack_ms, release_ms)
    return (x * (g if x.ndim == 1 else g[:, None])).astype(np.float32)


def _peak_sos(f0, gain_db, q, sr):
    A = 10 ** (gain_db / 40); w = 2 * math.pi * f0 / sr; al = math.sin(w) / (2 * q); c = math.cos(w)
    b = [1 + al * A, -2 * c, 1 - al * A]; a = [1 + al / A, -2 * c, 1 - al / A]
    return np.array([[b[0] / a[0], b[1] / a[0], b[2] / a[0], 1.0, a[1] / a[0], a[2] / a[0]]])


def eq_voice(x, sr=SR, hpf=80.0, low_mid_db=-2.5, presence_db=2.0, deess=True):
    """HPF 80 + -2.5 dB @250 + +2 dB @3.5k (oftv-sound chain), applied ZERO-PHASE (forward-backward, half gain per
    pass) so the cross-correlation lag stays 0. A minimum-phase IIR (pedalboard) measured -2 samples on F84."""
    from scipy.signal import butter, sosfiltfilt
    y = sosfiltfilt(butter(2, hpf, "highpass", fs=sr, output="sos"), x, axis=0)
    y = sosfiltfilt(_peak_sos(250, low_mid_db / 2, 1.0, sr), y, axis=0)
    y = sosfiltfilt(_peak_sos(3500, presence_db / 2, 1.0, sr), y, axis=0)
    if deess: y = deesser(y, sr)
    return y.astype(np.float32)


def deesser(x, sr=SR, f_lo=5500.0, thr_db=-30.0, max_cut_db=6.0):
    """Split-band de-esser: attenuate only the >5.5 kHz band when it dominates. Zero latency (zero-phase split)."""
    from scipy.signal import butter, sosfiltfilt
    from scipy.ndimage import uniform_filter1d
    sos = butter(4, f_lo, "highpass", fs=sr, output="sos")
    hi = sosfiltfilt(sos, x)
    lo = x - hi
    e = 10 * np.log10(uniform_filter1d(hi.astype(np.float64) ** 2, int(sr * 0.005)) + 1e-12)
    cut = np.clip(e - thr_db, 0, max_cut_db)
    cut = uniform_filter1d(cut, int(sr * 0.01))
    return (lo + hi * 10 ** (-cut / 20)).astype(np.float32)


# ---------------------------------------------------------------- measurements
def dnsmos(x, sr=SR):
    """DNSMOS P.835 (speechmos, local ONNX) on 16 kHz mono. Returns dict ovrl/sig/bak/p808 or None."""
    try:
        from speechmos import dnsmos as D
        from scipy.signal import resample_poly
        y = resample_poly(x if x.ndim == 1 else x.mean(1), 1, 3).astype(np.float32) if sr == 48000 else x
        if len(y) < 16000 * 1.0: return None
        pk = np.max(np.abs(y)) or 1.0
        r = D.run(np.clip(y / pk * 0.9, -1, 1), 16000)
        if hasattr(r, "to_dict"): r = {k: list(v.values())[0] if isinstance(v, dict) else v for k, v in r.to_dict().items()}
        return {"ovrl": round(float(r["ovrl_mos"]), 2), "sig": round(float(r["sig_mos"]), 2), "bak": round(float(r["bak_mos"]), 2),
                "p808": round(float(r["p808_mos"]), 2)}
    except Exception as e:
        return {"error": str(e)[:200]}


def ltas_bands(x, sr=SR, active=None):
    """Long-term average spectrum in 8 octave bands (63..8k), dB, over speech samples only -> tone fingerprint."""
    from scipy.signal import welch
    y = x if active is None else x[active[:len(x)]]
    if len(y) < sr // 2: y = x
    f, P = welch(y, sr, nperseg=4096)
    out = []
    for c in [63, 125, 250, 500, 1000, 2000, 4000, 8000]:
        m = (f >= c / 1.414) & (f < c * 1.414)
        out.append(10 * np.log10(P[m].mean() + 1e-20))
    out = np.array(out); return (out - out.mean()).round(2).tolist()


def hiss_metrics(x, sr=SR):
    """'Spray can' detector for SFX: spectral flatness (0 tonal .. 1 white noise) and share of energy above 6 kHz,
    measured over the loud part of the sound only."""
    from scipy.signal import stft
    y = x if x.ndim == 1 else x.mean(1)
    if len(y) < 4096: y = np.concatenate([y, np.zeros(4096 - len(y), y.dtype)])
    f, t, Z = stft(y, sr, nperseg=2048, noverlap=1536)
    P = np.abs(Z).astype(np.float64) ** 2 + 1e-20
    fr_e = P.sum(0); loud = fr_e > fr_e.max() * 0.1
    loud_s = float(loud.sum() * 512 / sr)
    P = P[:, loud] if loud.any() else P
    band = (f > 100) & (f < 16000)
    gm = np.exp(np.mean(np.log(P[band]), axis=0)); am = np.mean(P[band], axis=0)
    flat = float(np.median(gm / am))
    hi = float(P[f > 6000].sum() / P[f > 60].sum())
    cent = float((f[:, None] * P).sum() / P.sum())
    hb = (f > 4000) & (f < 16000)
    hf_flat = float(np.median(np.exp(np.mean(np.log(P[hb]), axis=0)) / np.mean(P[hb], axis=0)))
    return {"flatness": round(float(flat), 4), "hf_share": round(float(hi), 4), "centroid_hz": int(round(float(cent))), "hf_flatness": round(hf_flat, 4), "loud_s": round(loud_s, 3)}


def speech_mask_from_energy(x, sr=SR, floor_rel_db=-28.0):
    t, m = momentary(x, sr, win=0.1, hop=0.02)
    thr = np.percentile(m, 95) + floor_rel_db
    a = m > thr
    idx = np.clip((t * sr).astype(int), 0, len(x) - 1)
    return np.interp(np.arange(len(x)), idx, a.astype(float)) > 0.5


def jdump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(obj, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def click_candidates(x, sr=SR, ratio_db=24.0, max_ms=2.0):
    """Clicks = very short (< max_ms) broadband impulses: >3 kHz envelope peak that stands ratio_db above the 30-ms
    median around it and decays within max_ms (plosives/sibilants last 10-100 ms and are rejected by the duration test).
    Returns list of (time_s, ratio_db)."""
    from scipy.signal import butter, sosfiltfilt
    from scipy.ndimage import maximum_filter1d, median_filter
    hp = np.abs(sosfiltfilt(butter(4, 3000, "highpass", fs=sr, output="sos"), x))
    D = 24                                                       # 0.5 ms blocks
    n = len(hp) // D * D; blk = hp[:n].reshape(-1, D).max(1)
    bg = median_filter(blk, size=61) + 1e-6                      # 30 ms
    r = 20 * np.log10(blk / bg + 1e-12)
    k = int(max_ms / 0.5)
    out = []
    i = 0
    while i < len(r):
        if r[i] > ratio_db:
            j = i
            while j < len(r) and r[j] > ratio_db - 12: j += 1      # how long it stays high
            if j - i <= k: out.append((round(i * D / sr, 3), round(float(r[i:j].max()), 1)))
            i = j + 1
        else: i += 1
    return out


# ---------------------------------------------------------------- 2026-11-22 v2 (adaptive chain, edges, ear substitutes)
def snr_frames(x, speech, sr=SR):
    """Speech-to-floor: median 50-ms level inside speech minus the 10th percentile of all 50-ms frames.
    Returns (snr, speech_db, floor_db) or (None, None, None)."""
    H = int(0.05 * sr); n = len(x) // H * H
    if n < 10 * H: return None, None, None
    e = 10 * np.log10(np.mean(x[:n].reshape(-1, H).astype(np.float64) ** 2, 1) + 1e-12)
    sp = speech[:n].reshape(-1, H).mean(1) > 0.8
    if sp.sum() < 3: return None, None, None
    s_db, f_db = float(np.median(e[sp])), float(np.percentile(e, 10))
    return round(s_db - f_db, 1), round(s_db, 1), round(f_db, 1)


def floor_keep(y, ref, speech, sr=SR, max_cut_db=12.0, ramp_ms=40.0, pad_ms=80.0, ctx_s=1.5):
    """Dynamics (rider, compressor, EQ) lift the pauses between words more than the words - measured on Sakura C002: BAK
    3.14 -> 2.15, DNSMOS OVRL 2.81 -> 2.30. Floor keep = local downward expander: per 10-ms frame the gain the dynamics
    applied (level y - level ref, dB) is compared with the MEDIAN gain they applied to her speech within +-ctx_s; a pause
    frame (outside speech dilated by pad_ms) that got more is lowered by the excess (cap max_cut_db), smoothed with ramps.
    Speech frames are never touched. Zero latency (offline gain). Returns (out, median cut dB over pauses)."""
    from scipy.ndimage import binary_dilation, uniform_filter1d
    H = sr // 100; n = len(y) // H * H
    if n < 20 * H: return y.copy(), 0.0
    ly = 10 * np.log10(np.mean(y[:n].reshape(-1, H).astype(np.float64) ** 2, 1) + 1e-14)
    lr = 10 * np.log10(np.mean(ref[:n].reshape(-1, H).astype(np.float64) ** 2, 1) + 1e-14)
    gd = ly - lr
    spf = speech[:n].reshape(-1, H).mean(1) > 0.5
    pause = ~binary_dilation(spf, iterations=max(1, int(pad_ms / 10)))
    if not spf.any() or not pause.any(): return y.copy(), 0.0
    K = int(ctx_s * 100); idx = np.flatnonzero(spf); cut = np.zeros(len(gd))
    for i in np.flatnonzero(pause):
        lo, hi = np.searchsorted(idx, [i - K, i + K])
        ref_g = np.median(gd[idx[lo:hi]]) if hi > lo else np.median(gd[idx])
        cut[i] = min(max_cut_db, max(0.0, gd[i] - ref_g))
    if cut.max() <= 0.3: return y.copy(), 0.0
    k = max(1, int(ramp_ms / 10))
    c2 = uniform_filter1d(uniform_filter1d(np.maximum.reduce([np.roll(cut, s) for s in range(-k, k + 1)]) * pause, k), k)
    g = np.interp(np.arange(len(y)), np.arange(len(c2)) * H + H / 2, -c2)
    return (y * 10 ** (g / 20)).astype(np.float32), round(float(np.median(cut[pause])), 1)


def edge_fades(x, fade_in=True, fade_out=True, sr=SR, in_ms=(3.0, 10.0), out_ms=(10.0, 30.0), in_target=5.0, out_target=20.0):
    """Raised-cosine edge fades whose inner end lands on a zero crossing (nearest to the target length inside the allowed
    range) so the fade starts from silence-ish material. Joined edges (contiguous raw audio) pass fade_*=False.
    Returns (out, {"in_ms", "out_ms"}). Never changes length."""
    n = len(x); g = np.ones(n, np.float32); info = {"in_ms": 0.0, "out_ms": 0.0}
    sgn = np.signbit(x)
    def zc_near(lo, hi, target, from_end):
        lo, hi = int(lo * sr / 1000), int(hi * sr / 1000); t = int(target * sr / 1000)
        if hi >= n // 2: hi = max(lo, n // 2 - 1)
        idx = np.arange(lo, hi + 1)
        pos = (n - 1 - idx) if from_end else idx
        pos = pos[(pos > 0) & (pos < n)]
        if not len(pos): return t
        z = pos[sgn[pos] != sgn[pos - 1]]
        if not len(z): return t
        ks = (n - 1 - z) if from_end else z
        return int(ks[np.argmin(np.abs(ks - t))])
    if fade_in and n > 4:
        k = max(1, zc_near(in_ms[0], in_ms[1], in_target, False)); g[:k] = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, k)); info["in_ms"] = round(k / sr * 1000, 2)
    if fade_out and n > 4:
        k = max(1, zc_near(out_ms[0], out_ms[1], out_target, True)); g[n - k:] = np.minimum(g[n - k:], (0.5 + 0.5 * np.cos(np.linspace(0, np.pi, k))).astype(np.float32))
        info["out_ms"] = round(k / sr * 1000, 2)
    return (x * g).astype(np.float32), info


def room_tone(x, speech, sr=SR, dur=0.4):
    """Quietest `dur` window outside speech (the floor between words) of a processed clip -> (tone array, level dB) or (None, None)."""
    W = int(dur * sr); H = int(0.05 * sr)
    if len(x) < W + H: return None, None
    best = None
    for s in range(0, len(x) - W, H):
        if speech[s:s + W].any(): continue
        e = float(np.mean(x[s:s + W].astype(np.float64) ** 2))
        if e <= 0: continue                                   # bare digital silence is not room tone
        if best is None or e < best[0]: best = (e, s)
    if best is None: return None, None
    return x[best[1]:best[1] + W].copy(), round(10 * np.log10(best[0] + 1e-20), 1)


def click_detect(x, sr=SR, ratio_db=20.0, max_ms=1.5, hp_hz=2000.0):
    """Click / pop detector v2 (2026-11-22): first difference of the >hp_hz band (a click is a discontinuity, its derivative is a
    spike), 0.25-ms blocks, each block's peak compared with the 40-ms rolling median of block peaks; a spike that stands
    ratio_db above it and falls back within max_ms is a click candidate. Plosives/sibilants/hi-hats last 5-100 ms -> rejected
    by the duration test. Returns [(t_s, ratio_db)]. Calibrate with click_recall() on the same material."""
    from scipy.signal import butter, sosfiltfilt
    from scipy.ndimage import median_filter
    y = x if x.ndim == 1 else x.mean(1)
    hp = sosfiltfilt(butter(4, hp_hz, "highpass", fs=sr, output="sos"), y)
    d = np.abs(np.diff(hp, prepend=hp[:1]))
    D = max(1, sr // 4000)
    n = len(d) // D * D
    if n < D * 200: return []
    blk = d[:n].reshape(-1, D).max(1)
    bg = median_filter(blk, size=161) + 1e-7
    r = 20 * np.log10(blk / bg + 1e-12)
    k = int(max_ms / (1000.0 * D / sr))
    out, i = [], 0
    hits = np.flatnonzero(r > ratio_db)
    last = -10
    for i in hits:
        if i <= last: continue
        j = i
        while j < len(r) and r[j] > ratio_db - 10: j += 1
        if j - i <= k: out.append((round(i * D / sr, 4), round(float(r[i:j].max()), 1)))
        last = j + int(0.01 * sr / D)
    return out


def click_recall(x, sr=SR, n_inj=16, seed=7, detector=None, rel_db=(6.0, 20.0), mask=None):
    """Self-calibration of the click detector ON THIS MATERIAL: inject n_inj synthetic edit clicks (half 2-ms-decay
    discontinuities, half 0.2-ms impulses) rel_db ABOVE the local 100-ms RMS (an audible click), at random positions inside
    `mask` (e.g. her speech, or pauses), and report recall (found within 3 ms). Measured 2026-11-22 on Sakura e2e:
    click_detect_lpc k=12 -> 15/16 in speech and 14-15/16 in pauses (voice stem and master); click_detect v2 13/16."""
    det = detector or click_detect_lpc
    rng = np.random.default_rng(seed)
    y = (x if x.ndim == 1 else x.mean(1)).astype(np.float32)
    cand = np.flatnonzero(mask) if mask is not None and mask.sum() > n_inj else np.arange(int(0.2 * sr), len(y) - int(0.2 * sr))
    pos = np.sort(rng.choice(cand, n_inj, replace=False)) if len(cand) > n_inj else np.array([], int)
    z = y.copy(); kinds = []
    for i, p in enumerate(pos):
        w = y[max(0, p - sr // 20):p + sr // 20]; lr = float(np.sqrt(np.mean(w ** 2))) + 1e-7
        a = lr * 10 ** (rng.uniform(*rel_db) / 20) * (1 if i % 3 else -1)
        L = min(int(0.02 * sr), len(z) - p)
        if i % 2 == 0: z[p:p + L] += a * np.exp(-np.arange(L) / (0.002 * sr)); kinds.append("step")
        else: z[p:p + max(1, int(0.0002 * sr))] += a * 3; kinds.append("impulse")
    found = det(z, sr); ft = np.array([f[0] for f in found]) if found else np.array([])
    hit = [bool(len(ft)) and float(np.min(np.abs(ft - p / sr))) < 0.003 for p in pos]
    return {"injected": int(len(pos)), "found": int(sum(hit)), "recall": round(sum(hit) / max(1, len(pos)), 2),
            "by_kind": {k: int(sum(h for h, kk in zip(hit, kinds) if kk == k)) for k in ("step", "impulse")}, "level_above_local_db": list(rel_db)}


def band_lufs_curve(x, sr=SR, lo=300.0, hi=4000.0, win=0.4, hop=0.1):
    """Speech-band (lo..hi Hz, zero-phase) level per window in dB -> (times, values). For voice-over-music margins."""
    from scipy.signal import butter, sosfiltfilt
    y = x if x.ndim == 1 else x.mean(1)
    yb = sosfiltfilt(butter(4, [lo, hi], "bandpass", fs=sr, output="sos"), y)
    W, H = int(win * sr), int(hop * sr)
    if len(yb) < W: return np.array([0.0]), np.array([-120.0])
    c = np.concatenate([[0.0], np.cumsum(yb.astype(np.float64) ** 2)])
    st = np.arange(0, len(yb) - W + 1, H)
    return (st + W / 2) / sr, 10 * np.log10((c[st + W] - c[st]) / W + 1e-14)


def click_detect_lpc(x, sr=SR, k_mad=9.0, order=24, frame=1024, max_ms=1.0, min_gap_ms=20.0):
    """Click detector v3 (2026-11-22): linear-prediction residual (the classic de-clicker detector). Speech and music are
    predictable from the last `order` samples; a click / discontinuity is not, so it stands out in the residual even inside
    loud speech. Per 1024-sample frame (hop 512): LPC by autocorrelation, residual, robust sigma (1.4826*MAD); a residual
    burst above k_mad*sigma that is shorter than max_ms is a candidate. Returns [(t_s, ratio_db)] (ratio = burst/sigma)."""
    from scipy.linalg import solve_toeplitz
    from scipy.signal import lfilter
    y = (x if x.ndim == 1 else x.mean(1)).astype(np.float64)
    H = frame // 2; win = np.hanning(frame)
    flags = np.zeros(len(y), np.float32)
    for s in range(0, len(y) - frame, H):
        f = y[s:s + frame]
        if np.max(np.abs(f)) < 1e-5: continue
        fw = f * win
        r = np.correlate(fw, fw, "full")[frame - 1:frame + order]
        if r[0] <= 0: continue
        r[0] *= 1.0001
        try: a = solve_toeplitz(r[:order], r[1:order + 1])
        except Exception: continue
        e = lfilter(np.concatenate([[1.0], -a]), [1.0], f)[order:]
        sig = 1.4826 * np.median(np.abs(e - np.median(e))) + 1e-9
        rr = np.abs(e) / sig
        q = slice(s + order + H // 2 - order, s + H // 2 + H)          # keep the frame centre only (hop half)
        seg = rr[H // 2 - order: H // 2 - order + H] if H // 2 - order >= 0 else rr[:H]
        a0 = s + order + (H // 2 - order)
        flags[a0:a0 + len(seg)] = np.maximum(flags[a0:a0 + len(seg)], seg.astype(np.float32))
    hits = np.flatnonzero(flags > k_mad); out = []; last = -10 ** 9
    kmax = int(max_ms / 1000 * sr); gap = int(min_gap_ms / 1000 * sr)
    i = 0
    while i < len(hits):
        j = i
        while j + 1 < len(hits) and hits[j + 1] - hits[j] < int(0.0005 * sr): j += 1
        a0, b0 = hits[i], hits[j]
        if b0 - a0 <= kmax and a0 - last > gap:
            out.append((round(a0 / sr, 4), round(float(20 * np.log10(flags[a0:b0 + 1].max())), 1))); last = a0
        i = j + 1
    return out
