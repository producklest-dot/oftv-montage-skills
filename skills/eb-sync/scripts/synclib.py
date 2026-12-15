"""synclib - A/V sync measurement against RAW camera clips (eb-sync / critic c_sync).

All times are PRESENTATION seconds (stream pts incl. start_time), never "sample index / sr" alone.
Audio: ffmpeg -> 16 kHz mono float32 (cached per raw clip in <project>/50_build/cache/sync/).
Picture: PyAV, exact frame pts (never `-vf fps=..`, which misreads files with DTS collisions).

Sign convention:  a_off = raw_time(audio heard at t) - t ;  v_off = raw_time(picture shown at t) - t
                  av_ms = (v_off - a_off) * 1000   ->  > 0: audio late (picture early);  < 0: PICTURE LATE (audio early)
"""
import json, os, subprocess, hashlib
import numpy as np
from scipy import signal, ndimage

SR = 16000
HOP = 160            # 10 ms feature hop
NFFT = 512
NB = 40              # log-spaced bands 80..7600 Hz
FFMPEG = "ffmpeg"


# ------------------------------------------------------------------ probing / decoding
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, text=True).stdout
    d = json.loads(out)
    r = {"v_start": 0.0, "a_start": 0.0, "v_dur": None, "a_dur": None, "fps": None, "rotation": 0, "w": None, "h": None,
         "nb_frames": None, "a_sr": None}
    for s in d.get("streams", []):
        if s["codec_type"] == "video" and r["w"] is None:
            r["w"], r["h"] = s.get("width"), s.get("height")
            r["v_start"] = float(s.get("start_time", 0) or 0)
            r["v_dur"] = float(s["duration"]) if s.get("duration") else None
            n, dd = s.get("avg_frame_rate", "0/1").split("/")
            r["fps"] = float(n) / float(dd) if float(dd) else None
            r["nb_frames"] = int(s["nb_frames"]) if s.get("nb_frames") else None
            rot = 0
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd: rot = int(round(float(sd["rotation"])))
            if "rotate" in (s.get("tags") or {}): rot = -int(s["tags"]["rotate"])
            r["rotation"] = rot
        elif s["codec_type"] == "audio" and r["a_sr"] is None:
            r["a_start"] = float(s.get("start_time", 0) or 0)
            r["a_dur"] = float(s["duration"]) if s.get("duration") else None
            r["a_sr"] = int(s.get("sample_rate", 0))
    r["dur"] = float(d.get("format", {}).get("duration", 0) or 0)
    return r


def decode_audio(path, sr=SR, ss=None, t=None):
    cmd = [FFMPEG, "-nostdin", "-v", "error", "-threads", "4"]
    if ss is not None: cmd += ["-ss", "%.6f" % ss]
    cmd += ["-i", path]
    if t is not None: cmd += ["-t", "%.6f" % t]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


# ------------------------------------------------------------------ audio features + cache
_BANDS = None


def _band_matrix():
    global _BANDS
    if _BANDS is None:
        freqs = np.fft.rfftfreq(NFFT, 1.0 / SR)
        edges = np.geomspace(80, 7600, NB + 2)
        M = np.zeros((NB, len(freqs)), np.float32)
        for b in range(NB):
            lo, c, hi = edges[b], edges[b + 1], edges[b + 2]
            up = (freqs - lo) / (c - lo); dn = (hi - freqs) / (hi - c)
            M[b] = np.clip(np.minimum(up, dn), 0, None)
        _BANDS = M
    return _BANDS


def features(x):
    """(NB, T) log band energies; frame k starts at sample k*HOP."""
    if len(x) < NFFT: x = np.pad(x, (0, NFFT - len(x)))
    n = 1 + (len(x) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx] * np.hanning(NFFT).astype(np.float32)[None, :]
    P = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    E = P @ _band_matrix().T
    return np.log10(E.T + 1e-9).astype(np.float32)


def cache_dir(project):
    d = os.path.join(project, "50_build", "cache", "sync"); os.makedirs(d, exist_ok=True); return d


def raw_audio(project, f):
    """f = sources.json file entry. Returns dict(x, feat, a_start, v_start, rotation, fps). Cached."""
    cd = cache_dir(project)
    src = f.get("src") or os.path.join(project, f["path"])
    st = os.stat(src)
    key = "%s_%d_%d" % (f["id"], st.st_size, int(st.st_mtime))
    meta_p = os.path.join(cd, f["id"] + ".json")
    xa_p, ft_p = os.path.join(cd, f["id"] + ".a16.npy"), os.path.join(cd, f["id"] + ".feat.npy")
    if os.path.exists(meta_p) and os.path.exists(xa_p) and os.path.exists(ft_p):
        meta = json.load(open(meta_p))
        if meta.get("key") == key:
            return dict(meta, x=np.load(xa_p, mmap_mode="r"), feat=np.load(ft_p))
    pr = probe(src)
    x = decode_audio(src)
    np.save(xa_p, x); np.save(ft_p, features(x))
    meta = {"key": key, "id": f["id"], "src": src, "a_start": pr["a_start"], "v_start": pr["v_start"], "rotation": pr["rotation"],
            "fps": pr["fps"], "nb_frames": pr["nb_frames"], "v_dur": pr["v_dur"]}
    json.dump(meta, open(meta_p, "w"), indent=1)
    return dict(meta, x=np.load(xa_p, mmap_mode="r"), feat=np.load(ft_p))


# ------------------------------------------------------------------ audio matching
def band_ncc(Q, R):
    """Local normalised cross-correlation of query feats Q (NB,n) over R (NB,m), averaged over bands -> (m-n+1,)."""
    n, m = Q.shape[1], R.shape[1]
    if m < n: return np.zeros(0)
    q = Q - Q.mean(1, keepdims=True)
    qn = np.linalg.norm(q, axis=1, keepdims=True); q = q / (qn + 1e-9)
    num = signal.fftconvolve(R, q[:, ::-1], mode="valid", axes=1)
    c1 = np.concatenate([np.zeros((R.shape[0], 1)), np.cumsum(R, 1, dtype=np.float64)], 1)
    c2 = np.concatenate([np.zeros((R.shape[0], 1)), np.cumsum(R.astype(np.float64) ** 2, 1)], 1)
    s1 = c1[:, n:] - c1[:, :-n]; s2 = c2[:, n:] - c2[:, :-n]
    var = np.clip(s2 - s1 ** 2 / n, 0, None)
    ncc = num / (np.sqrt(var) + 1e-6)
    w = (qn[:, 0] > 1e-3).astype(np.float64)          # ignore flat bands of the query
    return (ncc * w[:, None]).sum(0) / max(w.sum(), 1)


def gcc_phat(q, seg, maxlag, lo=150, hi=4000, sr=SR):
    """Best k (0..2*maxlag) with q ~ seg[k:k+len(q)], sub-sample (parabolic). Returns (k, peak_ratio)."""
    n = 1 << int(np.ceil(np.log2(len(q) + len(seg))))
    F = np.fft.rfft(seg, n) * np.conj(np.fft.rfft(q, n))
    F /= np.abs(F) + 1e-12
    fr = np.fft.rfftfreq(n, 1.0 / sr); F[(fr < lo) | (fr > hi)] = 0
    cc = np.fft.irfft(F, n)[: 2 * maxlag + 1]
    k = int(np.argmax(cc))
    sub = 0.0
    if 0 < k < len(cc) - 1:
        a, b, c = cc[k - 1], cc[k], cc[k + 1]; d = a - 2 * b + c
        if d != 0: sub = 0.5 * (a - c) / d
    side = np.delete(cc, range(max(0, k - 8), k + 9))
    ratio = float(cc[k] / (np.abs(side).max() + 1e-12)) if len(side) else 0.0
    return k + sub, ratio


def locate_audio(fx, fa_start, t0, dur, raws, restrict=None, cand_range=None):
    """Find which raw clip/time the final audio [t0, t0+dur) comes from.
    raws: {fid: raw_audio dict}; restrict: list of fids; cand_range: (fid, raw_lo, raw_hi) to search only there.
    Returns dict or None."""
    s0 = int(round((t0 - fa_start) * SR)); L = int(round(dur * SR))
    if s0 < 0 or s0 + L > len(fx): return None
    q = np.asarray(fx[s0:s0 + L], np.float32)
    if np.sqrt(np.mean(q ** 2)) < 1e-4: return {"status": "silent"}
    Q = features(q)
    best = []  # (score, fid, k)
    for fid, ra in raws.items():
        if restrict and fid not in restrict: continue
        R = ra["feat"]; off = 0
        if cand_range and cand_range[0] == fid:
            lo = max(0, int((cand_range[1] - ra["a_start"]) * SR / HOP)); hi = int((cand_range[2] - ra["a_start"]) * SR / HOP) + Q.shape[1]
            R = R[:, lo:hi]; off = lo
        elif cand_range:
            continue
        sc = band_ncc(Q, R)
        if len(sc) == 0: continue
        k = int(np.argmax(sc)); best.append((float(sc[k]), fid, k + off))
        # second peak inside the same file, >= 1 s away
        mask = np.ones(len(sc), bool); mask[max(0, k - 100):k + 101] = False
        if mask.any():
            k2 = int(np.argmax(np.where(mask, sc, -9))); best.append((float(sc[k2]), fid, k2 + off))
    if not best: return None
    best.sort(reverse=True)
    sc1, fid, k = best[0]
    sc2 = next((b[0] for b in best[1:] if not (b[1] == fid and abs(b[2] - k) < 100)), 0.0)
    ra = raws[fid]
    # sample-accurate refinement with GCC-PHAT on the waveform (+-60 ms around the coarse hit)
    D = int(0.06 * SR); r0 = k * HOP
    lo = r0 - D
    if lo < 0 or r0 + L + D > len(ra["x"]):
        kk, ratio = float(D), 0.0
    else:
        seg = np.asarray(ra["x"][lo:r0 + L + D], np.float32)
        kk, ratio = gcc_phat(q, seg, D)
    r_exact = lo + kk
    raw_t = ra["a_start"] + r_exact / SR
    fin_t = fa_start + s0 / SR
    # waveform correlation at the refined lag (information only: music/ducking lowers it)
    ri = int(round(r_exact))
    wcorr = None
    if 0 <= ri and ri + L <= len(ra["x"]):
        rr = np.asarray(ra["x"][ri:ri + L], np.float32)
        wcorr = float(np.corrcoef(q, rr)[0, 1]) if rr.std() > 0 and q.std() > 0 else 0.0
    return {"status": "ok", "f": fid, "score": round(sc1, 3), "margin": round(sc1 - sc2, 3), "gcc_ratio": round(ratio, 2),
            "wave_corr": None if wcorr is None else round(wcorr, 3), "raw_t": raw_t, "fin_t": fin_t, "a_off": raw_t - fin_t}


def measure_audio_at(x, x_start, t0, dur, ra, expect_raw_t0, search=0.25):
    """EDL mode: audio of the checked track x (presentation start x_start) over [t0, t0+dur) vs raw clip `ra`, searched only
    +-search s around the raw time the EDL expects. Returns dict(a_off, score, gcc_ratio) or a status."""
    s0 = int(round((t0 - x_start) * SR)); L = int(round(dur * SR))
    if s0 < 0 or s0 + L > len(x): return {"status": "outside_audio"}
    q = np.asarray(x[s0:s0 + L], np.float32)
    if np.sqrt(np.mean(q ** 2)) < 1e-4: return {"status": "silent"}
    D = int(search * SR); r0 = int(round((expect_raw_t0 - ra["a_start"]) * SR))
    lo = r0 - D
    if lo < 0 or r0 + L + D > len(ra["x"]):
        lo = max(0, lo); D = min(D, r0 - lo, len(ra["x"]) - r0 - L)
        if D < int(0.02 * SR): return {"status": "raw_range_short"}
        lo = r0 - D
    seg = np.asarray(ra["x"][lo:r0 + L + D], np.float32)
    k, ratio = gcc_phat(q, seg, D)
    ri = lo + k
    # band-NCC at the found lag = how sure we are this IS the raw audio (music lowers it)
    fr = int(round(ri / HOP))
    Q = features(q); R = ra["feat"][:, max(0, fr - 3): fr + Q.shape[1] + 3]
    sc = band_ncc(Q, R); score = float(sc.max()) if len(sc) else 0.0
    raw_t = ra["a_start"] + ri / SR; fin_t = x_start + s0 / SR
    return {"status": "ok", "a_off": raw_t - fin_t, "score": round(score, 3), "gcc_ratio": round(ratio, 2), "at_edge": bool(min(k, 2 * D - k) < 0.01 * SR)}


def stem_alignment(stem, final, sr=SR, points=5, win=3.0, maxlag=0.2):
    """Lag (ms) of the voice stem vs the final mix at a few loud windows (stem must sit sample-aligned in the mix)."""
    L = int(win * sr); D = int(maxlag * sr); n = min(len(stem), len(final)); out = []
    for p in np.linspace(D + 1, n - L - D - 1, points * 3).astype(int):
        q = stem[p:p + L]
        if np.sqrt(np.mean(q ** 2)) < 3e-3: continue
        k, ratio = gcc_phat(q, final[p - D:p + L + D], D)
        out.append({"at_s": round(p / sr, 2), "lag_ms": round((D - k) / sr * 1000, 2), "ratio": ratio})
        if len(out) >= points: break
    return out


# ------------------------------------------------------------------ picture
def read_frames(path, t0, t1, size, rotation=0):
    """Exact-pts frames in [t0, t1] as (times, gray float32 images). size=(w,h) of the CODED frame scaled; rotation applied after."""
    import av
    out_t, out_i, seen = [], [], set()
    with av.open(path) as c:
        vs = c.streams.video[0]; vs.thread_type = "AUTO"
        tb = float(vs.time_base)
        c.seek(int(max(0.0, t0 - 1.0) / tb), stream=vs, backward=True)
        for fr in c.decode(vs):
            if fr.pts is None: continue
            t = fr.pts * tb
            if fr.pts in seen: continue      # duplicate pts (DTS collision artefacts) - keep the first
            seen.add(fr.pts)
            if t < t0 - 1e-6: continue
            if t > t1 + 1e-6: break
            img = fr.reformat(width=size[0], height=size[1], format="gray").to_ndarray().astype(np.float32)
            if rotation in (-90, 270): img = np.rot90(img, -1)
            elif rotation in (90, -270): img = np.rot90(img, 1)
            elif rotation in (180, -180): img = np.rot90(img, 2)
            out_t.append(t); out_i.append(np.ascontiguousarray(img))
    o = np.argsort(out_t)
    return np.array(out_t)[o], [out_i[i] for i in o]


def edge(img):
    b = ndimage.gaussian_filter(img, 0.8)
    gy, gx = np.gradient(b)
    return np.hypot(gx, gy)


def crop_resize(img, rect, out_wh):
    """rect = (x0, y0, w, h) in fractions of img; bilinear resample to out_wh."""
    H, W = img.shape
    x0, y0, w, h = rect
    ow, oh = out_wh
    ys = (y0 + (np.arange(oh) + 0.5) / oh * h) * H - 0.5
    xs = (x0 + (np.arange(ow) + 0.5) / ow * w) * W - 0.5
    yy, xx = np.meshgrid(ys, xs, indexing="ij")
    return ndimage.map_coordinates(img, [yy, xx], order=1, mode="nearest")


def _z(a, m=None):
    a = a if m is None else a[m]
    a = a - a.mean(); n = np.linalg.norm(a)
    return a / n if n > 0 else a


FIN_WH = (128, 72)


def geometry_candidates(raw_portrait):
    """(final_rect, raw_rect) pairs. Landscape: raw zoomed/cropped fills the frame. Portrait raw: crop to 16:9 or pillarbox."""
    c = []
    if not raw_portrait:
        for z in (1.0, 1.04, 1.08, 1.12, 1.17, 1.25, 1.35, 1.5):
            w = h = 1.0 / z
            for cx in np.linspace(w / 2, 1 - w / 2, 5 if z > 1 else 1):
                for cy in np.linspace(h / 2, 1 - h / 2, 5 if z > 1 else 1):
                    c.append(((0, 0, 1, 1), (cx - w / 2, cy - h / 2, w, h)))
    else:
        # vt_crop: 16:9 window of the portrait frame (full width), variable height position and zoom
        for z in (1.0, 1.1, 1.25):
            w = 1.0 / z; h = w * (9 / 16) * (9 / 16)   # portrait W/H = 9/16 -> 16:9 window height in fractions
            for cy in np.linspace(h / 2, 1 - h / 2, 7):
                c.append(((0, 0, 1, 1), (0.5 - w / 2, cy - h / 2, w, h)))
        # vt_frame: whole portrait centred, full height (and slightly smaller)
        for s in (1.0, 0.9, 0.8):
            fw = s * (9 / 16) * (9 / 16); fh = s
            c.append(((0.5 - fw / 2, 0.5 - fh / 2, fw, fh), (0, 0, 1, 1)))
    return c


def _desc(img, rect, wh, mask_bottom=None):
    e = edge(crop_resize(img, rect, wh))
    return e


def match_picture(final_path, raw_path, rotation, fin_t0, fin_t1, raw_center_off, search=1.0, raw_size=(320, 180)):
    """Find v_off such that final frame at t shows raw time t+v_off. Searches raw_center_off +- search seconds.
    Returns dict with v_off, score, sharpness, geometry or status."""
    ft, fimgs = read_frames(final_path, fin_t0, fin_t1, (256, 144))
    if len(ft) < 6: return {"status": "no_final_frames"}
    r0 = fin_t0 + raw_center_off - search - 0.1; r1 = fin_t1 + raw_center_off + search + 0.1
    rt, rimgs = read_frames(raw_path, max(0.0, r0), r1, raw_size, rotation)
    portrait = rimgs[0].shape[0] > rimgs[0].shape[1] if rimgs else False
    if len(rt) < 6: return {"status": "no_raw_frames"}
    # final descriptors (subtitle band y > 0.8 masked out)
    fm = np.ones((FIN_WH[1], FIN_WH[0]), bool); fm[int(FIN_WH[1] * 0.8):, :] = False
    # ---- geometry: middle final frame vs raw frames near the expected time
    mid = len(ft) // 2
    cand = geometry_candidates(portrait)
    near = [j for j in range(len(rt)) if abs(rt[j] - (ft[mid] + raw_center_off)) <= search][:: max(1, int(round(0.08 * len(rt) / (rt[-1] - rt[0] + 1e-9))))]
    best = (-9, None)
    for flip in (False, True):                       # the edit may mirror a shot (old Sakura edit: 'flip')
        fsrc = fimgs[mid][:, ::-1] if flip else fimgs[mid]
        for (frect, rrect) in cand:
            if flip: frect_f = (1 - frect[0] - frect[2], frect[1], frect[2], frect[3])
            else: frect_f = frect
            fw = (max(8, int(round(FIN_WH[0] * frect[2]))), max(8, int(round(FIN_WH[1] * frect[3]))))
            fd = edge(crop_resize(fsrc, frect_f, fw))
            fmask = crop_resize(fm.astype(np.float32), frect, fw) > 0.5
            fz = _z(fd, fmask)
            for j in near:
                rd = edge(crop_resize(rimgs[j], rrect, fw))
                sc = float(np.dot(fz, _z(rd, fmask)))
                if sc > best[0]: best = (sc, (frect_f, rrect, fw, flip))
            if best[0] > 0.9: break                  # unmistakable geometry: stop the grid early (speed)
        if best[0] > 0.8: break                      # clear match without mirroring
    gscore, (frect, rrect, fw, flip) = best
    if gscore < 0.45:
        return {"status": "picture_not_from_clip", "geom_score": round(gscore, 3)}
    if flip: fimgs = [im[:, ::-1] for im in fimgs]
    fmask = crop_resize(fm.astype(np.float32), frect, fw) > 0.5
    F = np.stack([edge(crop_resize(im, frect, fw))[fmask] for im in fimgs])
    R = np.stack([edge(crop_resize(im, rrect, fw))[fmask] for im in rimgs])
    dF = np.diff(F, axis=0); dF = dF.ravel() - dF.mean(); dF /= np.linalg.norm(dF) + 1e-9
    motion = float(np.abs(np.diff(F, axis=0)).mean() / (np.abs(F).mean() + 1e-9))
    Fa = F.ravel() - F.mean(); Fa /= np.linalg.norm(Fa) + 1e-9

    def score(v):
        tt = ft + v
        if tt[0] < rt[0] or tt[-1] > rt[-1]: return np.nan, np.nan
        j = np.clip(np.searchsorted(rt, tt) - 1, 0, len(rt) - 2)
        a = ((tt - rt[j]) / (rt[j + 1] - rt[j]))[:, None]
        Ri = R[j] * (1 - a) + R[j + 1] * a
        d = np.diff(Ri, axis=0).ravel(); d = d - d.mean()
        x = Ri.ravel() - Ri.mean()
        return float(np.dot(dF, d) / (np.linalg.norm(d) + 1e-9)), float(np.dot(Fa, x) / (np.linalg.norm(x) + 1e-9))

    # coarse 8 ms grid, then 1 ms around the best coarse peak (same result as a 1-2 ms grid, ~6x faster)
    coarse = np.arange(raw_center_off - search, raw_center_off + search + 1e-9, 0.008)
    cs = [score(v) for v in coarse]
    cd = np.array([c[0] for c in cs])
    if np.all(np.isnan(cd)): return {"status": "raw_range_short"}
    kc = int(np.nanargmax(cd))
    fine = np.arange(coarse[kc] - 0.010, coarse[kc] + 0.0101, 0.001)
    fs = [score(v) for v in fine]
    grid = np.concatenate([coarse, fine]); sd = [c[0] for c in cs] + [c[0] for c in fs]; sa = [c[1] for c in cs] + [c[1] for c in fs]
    o = np.argsort(grid); grid = grid[o]; sd = list(np.array(sd)[o]); sa = list(np.array(sa)[o])
    sd, sa = np.array(sd), np.array(sa)
    if np.all(np.isnan(sd)): return {"status": "raw_range_short"}
    k = int(np.nanargmax(sd)); v = grid[k]
    # sharpness: drop of the diff-score 67 ms (4 raw frames @60) away from the peak
    far = np.abs(grid - v) >= 0.067
    near_far = np.abs(grid - v) <= 0.2
    sharp = float(sd[k] - np.nanmax(np.where(far & near_far, sd, -9)))
    at_edge = abs(v - raw_center_off) > search - 0.02
    return {"status": "ok", "v_off": float(v), "diff_score": round(float(sd[k]), 3), "abs_score": round(float(sa[k]), 3),
            "sharpness": round(sharp, 3), "geom_score": round(gscore, 3), "motion": round(motion, 3), "at_edge": bool(at_edge),
            "geometry": {"final_rect": [round(float(x), 3) for x in frect], "raw_rect": [round(float(x), 3) for x in rrect], "flip": bool(flip)},
            "n_final_frames": int(len(ft))}


# ------------------------------------------------------------------ WAV vs WAV (sound skill, after every processing step)
def wav_compare(src, out, points=6, win=2.0, maxlag_ms=250, len_tol=0):
    """Sample-accurate check that `out` (processed) keeps the timing of `src`. Same sample rate required.
    Returns dict(pass, len_src, len_out, len_diff, lags_samples[], lag_ms_max)."""
    import soundfile as sf
    a, sra = sf.read(src, dtype="float32", always_2d=True); b, srb = sf.read(out, dtype="float32", always_2d=True)
    res = {"src": src, "out": out, "sr_src": sra, "sr_out": srb, "len_src": len(a), "len_out": len(b), "len_diff": len(b) - len(a)}
    if sra != srb:
        res.update({"pass": False, "problem": "sample rate changed %d -> %d" % (sra, srb)}); return res
    a, b = a.mean(1), b.mean(1)
    L = int(win * sra); D = int(maxlag_ms / 1000 * sra)
    lags = []
    n = min(len(a), len(b))
    for p in np.linspace(D + 1, max(D + 2, n - L - D - 1), points):
        p = int(p)
        q = b[p:p + L]
        if len(q) < L or np.sqrt(np.mean(q ** 2)) < 1e-4: continue
        seg = a[p - D:p + L + D]
        if len(seg) < L + 2 * D: continue
        k, ratio = gcc_phat(q, seg, D, lo=100, hi=min(8000, sra / 2 - 1), sr=sra)
        lags.append({"at_s": round(p / sra, 3), "lag_samples": round(D - k, 2), "peak_ratio": round(ratio, 2)})
        # lag_samples > 0: processed audio is LATE vs source
    mx = max([abs(l["lag_samples"]) for l in lags], default=None)
    res["lags"] = lags
    res["lag_ms_max"] = None if mx is None else round(mx / sra * 1000, 3)
    res["pass"] = bool(abs(res["len_diff"]) <= len_tol and lags and mx <= 1.0)
    if not lags: res["problem"] = "no measurable (non-silent) windows"
    elif abs(res["len_diff"]) > len_tol: res["problem"] = "length changed by %d samples" % res["len_diff"]
    elif mx > 1.0: res["problem"] = "timing shifted by up to %.2f samples (%.2f ms)" % (mx, mx / sra * 1000)
    return res
