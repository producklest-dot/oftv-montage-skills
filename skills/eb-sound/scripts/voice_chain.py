#!/usr/bin/env python3
"""eb-sound voice chain v2 (2026-11-22): ADAPTIVE per clip run -> 30_elements/voice/C###.wav + voice.json.

usage: voice_chain.py <project> [--clips C001,C002] [--target -18] [--ceiling -2] [--no-sep] [--quick]

Why v2: the v1 chain (same treatment for every clip) made the clean home lavalier WORSE - Sakura e2e C002 DNSMOS OVRL
2.81 -> 2.32, BAK 3.14 -> 2.15. Measured cause (scratch/eb-sound/exp/why_worse.py): the level rider + 2:1 compressor + EQ
raise the noise floor relative to speech; DeepFilterNet itself was neutral or better (2.81 -> 2.84).

v2 logic
  * WORDLESS clips (teaser / title / B-roll on track A, no w_in): no voice chain at all (v1 wasted ~8 of 18 min on DFN +
    separation of plane noise). C###.wav = silence (keeps the contract: one file per A clip, exact samples) and
    C###_amb.wav = the raw place sound (HPF 60 Hz, 20 ms edge fades, normalised to -26 LUFS) -> mixed as ambience.
  * VOICED clips are grouped in RUNS (consecutive A clips of one raw file, raw gap < 1 s) so contiguous audio gets ONE
    treatment (no noise-floor jump in the middle of a sentence).
  * Input measured per clip: DNSMOS OVRL/SIG/BAK, noise floor between words, SNR.
  * Treatment ladder, every candidate measured per clip AFTER the full post chain (gain + limiter included):
      denoise: none | dfn6 | dfn12 | dfn100 (DeepFilterNet3 attenuation limit, dB) | dfnX+dry30 (70 % DFN + 30 % dry, added
               when DFN costs SIG > 0.05) | sep, sep+dfn12 (BS-Roformer, only for hard noise: SNR < 12 dB or BAK < 2.5 or
               foreign speech)
      post   : full (zero-phase EQ + de-ess + level rider + 2:1 comp + FLOOR KEEP) | light (de-ess + floor keep) | none
    FLOOR KEEP = downward expander in pauses that gives back exactly the speech-to-floor ratio the dynamics took away.
  * Score = DNSMOS SIG + OVRL. Rule "never ship worse than the input": a candidate is eligible only if NO clip of the run
    scores below its own input (raw slice, same gain + limiter) by more than 0.02; the eligible candidate with the best
    duration-weighted mean gain wins; within 0.03 of it the simpler denoise wins (ties prefer post full > light > none,
    because DUCK's rule r61 wants the voice radio-even). The untouched input is always eligible, so the result can never
    measure worse than the input.
  * Every step of the chosen chain asserts same length + cross-correlation lag 0 vs its input (lesson x_2); end-to-end vs
    the RAW clip audio. Edge fades 3-10 ms in / 10-30 ms out ending on a zero crossing, NO fade on joined edges.
  * Foreign speech: muted when it does not overlap her words (r18); overlapping -> voice.json for_cutter (r120).
Writes ONLY 30_elements/voice/* and 50_build/cache/eb-sound/*.
"""
import os, sys, json, argparse, subprocess, glob, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snd
from snd import SR

DFN = os.path.expanduser("~/Apps/_venvs/audio/bin/deepFilter")
PY_SEP = os.path.expanduser("~/Apps/_venvs/engine/bin/python")
CTX_S = 1.0           # processing context around a run (rider / compressor / floor keep edge effects)
AMB_TARGET = -26.0    # LUFS of a wordless clip's place sound before the mixer's ambience dial


def log(*a): print("[voice]", *a, flush=True)


def ffprobe_offsets(src):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time", "-of", "json", src], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    st = {}
    for s in json.loads(r.stdout or "{}").get("streams", []):
        st.setdefault(s["codec_type"], float(s.get("start_time") or 0))
    return round(st.get("audio", 0) - st.get("video", 0), 4)


def run_dfn(x, cache, tag, atten):
    """DeepFilterNet3 via its CLI (delay-compensated). Returns (same-length array, tool length)."""
    inp = os.path.join(cache, tag + "_dfn_in.wav"); outdir = os.path.join(cache, tag + "_dfn_a%s" % atten)
    found = glob.glob(os.path.join(outdir, tag + "_dfn_in*.wav"))
    if not found:
        if not os.path.exists(inp): snd.write(inp, x, SR, "FLOAT")
        os.makedirs(outdir, exist_ok=True)
        subprocess.run(["nice", "-n", "10", DFN, "-m", "DeepFilterNet3", inp, "--atten-lim", str(atten), "-o", outdir], check=True, capture_output=True, stdin=subprocess.DEVNULL)
        found = glob.glob(os.path.join(outdir, tag + "_dfn_in*.wav"))
    y, sr = snd.read(found[0])
    assert sr == SR, "DFN returned %d Hz" % sr
    return snd.fit_len(y, len(x)), len(y)


def run_sep(x, cache, tag):
    """BS-Roformer vocals/instrumental, resampled to 48k, length fitted (then asserted by xcorr)."""
    from scipy.signal import resample_poly
    from math import gcd
    inp = os.path.join(cache, tag + "_sep_in.wav")
    if not os.path.exists(inp): snd.write(inp, x, SR, "FLOAT")
    r = subprocess.run([PY_SEP, os.path.join(os.path.dirname(os.path.abspath(__file__)), "sep.py"), inp, os.path.join(cache, tag + "_sep")],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode: raise RuntimeError(r.stdout[-500:] + r.stderr[-1000:])
    p = json.loads(r.stdout.strip().splitlines()[-1]); outs = []
    for k in ("vocals", "instrumental"):
        y, sr = snd.read(p[k])
        if sr != SR: g = gcd(SR, sr); y = resample_poly(y, SR // g, sr // g).astype(np.float32)
        outs.append(snd.fit_len(y, len(x)))
    return outs


def mask_from_words(words, f, n, pad=0.06):
    m = np.zeros(n, bool)
    for w in words:
        if w["f"] != f or "foreign" in (w.get("flags") or []) or w.get("s") is None or w.get("e") is None: continue
        a, b = int(max(0, w["s"] - pad) * SR), int(min(n / SR, w["e"] + pad) * SR)
        m[a:b] = True
    return m


def score(d):
    return round(d["sig"] + d["ovrl"], 3) if d and "ovrl" in d else None


# ------------------------------------------------------------------ post chains (on a run range with context)
def post(y, ref, sp, kind, steps=None):
    """kind: full | light | none. ref = the signal before post (floor keep target). steps: list -> assert every step."""
    def A(a, b, name):
        if steps is not None: snd.assert_aligned(a, b, name, steps)
    info = {}
    if kind == "none": return y.copy(), info
    if kind == "full":
        z = snd.eq_voice(y); A(y, z, "eq_deess"); y = z
        z, g = snd.level_rider(y, sp, SR, target_db=-20.0); A(y, z, "level_rider"); y = z
        info["rider_gain_db"] = [round(float(np.percentile(g, 5)), 1), round(float(np.percentile(g, 95)), 1)] if len(g) else None
        z = snd.compressor(y, SR, thr_db=-20.0, ratio=2.0); A(y, z, "compressor_2to1"); y = z
    else:
        z = snd.deesser(y); A(y, z, "deess"); y = z
    z, cut = snd.floor_keep(y, ref, sp); A(y, z + 1e-9 * y, "floor_keep"); y = z
    info["floor_keep_db"] = cut
    return y, info


def finish_clip(seg, sp, target, ceiling, steps=None):
    """clip gain to target LUFS (on speech) + zero-latency limiter. Returns (out, gain_db)."""
    L = snd.lufs(seg[sp]) if sp.sum() > SR else snd.lufs(seg)
    gain = float(np.clip((target - L) if L > -60 else 0.0, -12, 18))
    z = (seg * 10 ** (gain / 20)).astype(np.float32)
    if steps is not None: snd.assert_aligned(seg, z, "clip_gain", steps)
    z2 = snd.limiter(z, ceiling)
    if steps is not None: snd.assert_aligned(z, z2, "limiter", steps)
    return z2, gain


# ------------------------------------------------------------------ one run of voiced clips
def process_run(run, R, words, foreign, args, cache, out_steps):
    """run = list of (clip, i0, i1) on one raw file. R = raw dict (x0, speech, f). Returns per clip results + run info."""
    f = R["f"]; x0 = R["x0"]; speech = R["speech"]; n = len(x0)
    a = max(0, min(i0 for _, i0, _ in run) - int(CTX_S * SR)); b = min(n, max(i1 for _, _, i1 in run) + int(CTX_S * SR))
    sp = speech[a:b]
    # ---- input measurements per clip (raw slice + same gain + limiter = what "doing nothing" ships)
    inp = {}
    for c, i0, i1 in run:
        seg0 = x0[i0:i1]; s0 = speech[i0:i1]
        fin, _ = finish_clip(seg0, s0, args.target, args.ceiling)
        d = snd.dnsmos(fin); sn = snd.snr_frames(seg0, s0)
        inp[c["id"]] = {"dnsmos": d, "score": score(d), "snr_db": sn[0], "speech_db": sn[1], "floor_db": sn[2], "dur": (i1 - i0) / SR}
    snr_run = np.median([v["snr_db"] for v in inp.values() if v["snr_db"] is not None] or [99])
    bak_run = np.median([v["dnsmos"]["bak"] for v in inp.values() if v["dnsmos"] and "bak" in v["dnsmos"]] or [5])
    fsp = [s for s in foreign if s["f"] == f and s["s"] < b / SR and s["e"] > a / SR]
    hard = (snr_run < 12 or bak_run < 2.5 or bool(fsp)) and not args.no_sep
    # ---- denoise candidates (full raw arrays, cached on disk)
    den = {"none": (x0, None)}
    for at in (6, 12, 100):
        y_, L_ = run_dfn(x0, cache, f, at); den["dfn%d" % at] = (y_, L_)
    if hard:
        log(f, "hard noise (snr %.1f, bak %.2f, foreign %d) -> separation candidates" % (snr_run, bak_run, len(fsp)))
        v_, amb_ = run_sep(x0, cache, f)
        R["sep"] = (v_, amb_); den["sep"] = (v_, None)
        y_, L_ = run_dfn(v_, cache, f + "_sep", 12); den["sep+dfn12"] = (y_, L_)
    # ---- foreign mute gain (r18) on the run range, same for every candidate
    g_mute = np.ones(n, np.float32); unsav = []; muted = []
    for s in fsp:
        if s.get("overlaps_her"): unsav.append(s); continue
        i, j = int(s["s"] * SR), int(s["e"] * SR); k = int(0.015 * SR); i0_, j0_ = max(0, i - k), min(n, j + k)
        g_mute[i0_:j0_] = 0.0
        g_mute[max(0, i0_ - k):i0_] = np.linspace(1, 0, i0_ - max(0, i0_ - k)); g_mute[j0_:min(n, j0_ + k)] = np.linspace(0, 1, min(n, j0_ + k) - j0_)
        muted.append(s)
    # ---- ladder
    sig_raw = {cid: (v["dnsmos"] or {}).get("sig", 0) for cid, v in inp.items()}
    def measure(y_full, pk):
        ys = (y_full[a:b] * g_mute[a:b]).astype(np.float32)
        yp, _ = post(ys, ys, sp, pk)
        res = {}
        for c, i0, i1 in run:
            fin, _ = finish_clip(yp[i0 - a:i1 - a], speech[i0:i1], args.target, args.ceiling)
            d = snd.dnsmos(fin) or {"ovrl": 3.0, "sig": 3.0, "bak": 3.0}; res[c["id"]] = {"ovrl": d.get("ovrl"), "sig": d.get("sig"), "bak": d.get("bak"), "score": score(d)}
        return res
    order_den = ["none", "dfn6", "dfn12", "dfn100"]
    cands = {}
    t0 = time.time()
    for dk in order_den:
        for pk in (["full", "light", "none"] if not args.quick else ["full", "light"]):
            cands[(dk, pk)] = measure(den[dk][0], pk)
    # dry-mix variants where DFN cost SIG (per-run mean over clips, post light)
    for dk in ("dfn6", "dfn12", "dfn100"):
        lost = np.mean([sig_raw[c] - (cands[(dk, "light")][c]["sig"] or 0) for c in sig_raw])
        if lost > 0.05:
            yd = (0.7 * den[dk][0] + 0.3 * x0).astype(np.float32); name = dk + "+dry30"; den[name] = (yd, den[dk][1]); order_den.append(name)
            for pk in ("full", "light"): cands[(name, pk)] = measure(yd, pk)
    if hard:
        for dk in ("sep", "sep+dfn12"):
            order_den.append(dk)
            for pk in ("full", "light"): cands[(dk, pk)] = measure(den[dk][0], pk)
    # ---- choose
    dur = {cid: v["dur"] for cid, v in inp.items()}; W = sum(dur.values())
    table = []
    for (dk, pk), res in cands.items():
        deltas = {cid: (res[cid]["score"] or 0) - (inp[cid]["score"] or 0) for cid in res}
        mean = sum(deltas[c] * dur[c] for c in deltas) / W
        table.append({"denoise": dk, "post": pk, "mean_delta": round(mean, 3), "min_delta": round(min(deltas.values()), 3),
                      "eligible": min(deltas.values()) >= -0.02, "rank": (order_den.index(dk), ["full", "light", "none"].index(pk)), "per_clip": res})
    el = [t for t in table if t["eligible"]] or [t for t in table if t["denoise"] == "none" and t["post"] == "none"]
    best = max(t["mean_delta"] for t in el)
    pick = sorted([t for t in el if t["mean_delta"] >= best - 0.03], key=lambda t: t["rank"])[0]
    why = "best eligible mean gain %+.3f (SIG+OVRL); chosen %s/%s %+.3f within 0.03 -> simplest denoise, post full>light>none on ties" % (
        best, pick["denoise"], pick["post"], pick["mean_delta"])
    log(f, "run %s: %d candidates in %.0f s -> %s/%s (mean %+.3f, min %+.3f)" % ([c["id"] for c, _, _ in run], len(table), time.time() - t0,
                                                                              pick["denoise"], pick["post"], pick["mean_delta"], pick["min_delta"]))
    # ---- apply the chosen chain for real, every step asserted
    steps = []
    dk, pk = pick["denoise"], pick["post"]
    y_full = den[dk][0]
    if dk != "none":
        ref = R["sep"][0] if dk == "sep+dfn12" else x0
        if dk.endswith("+dry30"): snd.assert_aligned(x0, den[dk.replace("+dry30", "")][0], "route_" + dk.replace("+dry30", ""), steps)
        if dk.startswith("sep"):
            snd.assert_aligned(x0, R["sep"][0], "separate_vocals", steps)
            snd.assert_aligned((x0 - R["sep"][0]).astype(np.float32), R["sep"][1], "separate_ambience(vs raw-vocals)", steps)
        snd.assert_aligned(ref, y_full, "route_" + dk, steps)
        if den[dk][1] is not None: steps[-1]["tool_len"] = den[dk][1]
    ys = y_full[a:b]
    if fsp and muted:
        z = (ys * g_mute[a:b]).astype(np.float32); snd.assert_aligned(ys, z + 1e-9 * ys, "mute_foreign", steps); ys = z
    yp, pinfo = post(ys, ys, sp, pk, steps)
    # ambience bed (sample-aligned): separation instrumental, or what DFN removed; none -> no bed (ambience is in the voice)
    if dk.startswith("sep"): amb = R["sep"][1][a:b]; amb_from = "separation_instrumental"
    elif dk != "none": amb = (x0[a:b] - y_full[a:b]).astype(np.float32); amb_from = "dfn_residual"
    else: amb = None; amb_from = None
    out_steps.extend(steps)
    run_info = {"clips": [c["id"] for c, _, _ in run], "raw": f, "range_s": [round(a / SR, 3), round(b / SR, 3)], "snr_median": float(snr_run),
                "bak_median": float(bak_run), "hard_noise": bool(hard), "chosen": {"denoise": dk, "post": pk, **pinfo}, "why": why,
                "ladder": [{k: v for k, v in t.items() if k != "rank"} for t in sorted(table, key=lambda t: -t["mean_delta"])],
                "input": inp, "foreign_muted": muted, "steps": steps, "amb_from": amb_from}
    return {"a": a, "y": yp, "amb": amb, "info": run_info, "unsav": unsav, "pick": pick}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project"); ap.add_argument("--clips"); ap.add_argument("--target", type=float, default=-18.0)
    ap.add_argument("--ceiling", type=float, default=-2.0); ap.add_argument("--no-sep", action="store_true")
    ap.add_argument("--quick", action="store_true", help="ladder without post 'none' (faster)")
    a = ap.parse_args()
    import ebio
    P = ebio.Project(a.project)
    edl = P.load("20_plan/edl.json"); Wd = P.load("10_analysis/words.json"); src = {s["id"]: s for s in P.load("10_analysis/sources.json")["files"]}
    words = Wd["words"]; wid = {w["id"]: w for w in words}
    clipsA = [c for c in edl["clips"] if c.get("track", "A") == "A" or c.get("keep_audio")]
    todo = set(a.clips.split(",")) if a.clips else None
    cache = P.path("50_build/cache/eb-sound"); os.makedirs(cache, exist_ok=True)
    os.makedirs(P.path("30_elements/voice"), exist_ok=True)
    foreign = []
    for w in words:
        if "foreign" in (w.get("flags") or []) and w.get("s") is not None:
            if foreign and foreign[-1]["f"] == w["f"] and w["s"] - foreign[-1]["e"] < 0.6: foreign[-1]["e"] = w["e"]; foreign[-1]["w"].append(w["id"])
            else: foreign.append({"f": w["f"], "s": w["s"], "e": w["e"], "w": [w["id"]]})
    for s in foreign:
        s["overlaps_her"] = any(w["f"] == s["f"] and "foreign" not in (w.get("flags") or []) and w.get("s") is not None and w["s"] < s["e"] and w["e"] > s["s"] for w in words)
    out = P.load("30_elements/voice/voice.json", default={"clips": {}})
    retired = {r.get("id") for r in edl.get("retired", [])}
    out["clips"] = {k: v for k, v in out.get("clips", {}).items() if k in {c["id"] for c in clipsA} and k not in retired}
    out.update({"version": 2, "chain": ["wordless clip -> ambience only (no voice chain)", "voiced: per-run ladder denoise {none, dfn6, dfn12, dfn100, dfn+dry30, sep, sep+dfn12} x post {full, light, none}",
                                         "score DNSMOS SIG+OVRL per clip after gain+limiter; never worse than input (min delta >= -0.02)",
                                         "post full = zero-phase EQ + de-ess + level rider + comp 2:1 + floor keep; light = de-ess + floor keep",
                                         "clip_gain(target)", "limiter(zero latency, %.1f dBTP)" % a.ceiling, "edge fades 3-10 ms in / 10-30 ms out on zero crossings, none on joined edges"],
                "target_lufs": a.target, "ceiling_dbtp": a.ceiling, "for_cutter": [x for x in out.get("for_cutter", []) if not todo or x.get("clip") not in todo],
                "raws": out.get("raws", {}), "runs": out.get("runs", {})})
    # ---- raw ranges + runs
    rows = []
    for c in clipsA:
        rs, re_ = P.clip_raw_range(c, wid); rows.append({"c": c, "rs": rs, "re": re_, "voiced": bool(c.get("w_in"))})
    runs, cur = [], []
    for r in rows:
        if not r["voiced"]:
            if cur: runs.append(cur); cur = []
            continue
        if cur and cur[-1]["c"]["f"] == r["c"]["f"] and abs(r["rs"] - cur[-1]["re"]) < 1.0: cur.append(r)
        else:
            if cur: runs.append(cur)
            cur = [r]
    if cur: runs.append(cur)
    raws = {}
    def raw(f):
        if f not in raws:
            p = os.path.join(cache, f + "_48k.wav")
            if not os.path.exists(p): snd.ff_extract(P.path(src[f]["path"]), p, SR, 1)
            x0, _ = snd.read(p)
            raws[f] = {"f": f, "x0": x0, "speech": mask_from_words(words, f, len(x0)) if any(w["f"] == f for w in words) else np.zeros(len(x0), bool)}
            out["raws"].setdefault(f, {})["av_offset_s"] = ffprobe_offsets(P.path(src[f]["path"]))
        return raws[f]
    t_start = time.time()
    # ---- wordless clips: ambience only
    for r in rows:
        c = r["c"]
        if r["voiced"] or (todo and c["id"] not in todo): continue
        R = raw(c["f"]); i0, i1 = int(round(r["rs"] * SR)), int(round(r["re"] * SR)); i1 = min(i1, len(R["x0"]))
        seg0 = R["x0"][i0:i1]; steps = []
        has_audio = bool(src[c["f"]].get("audio", True)) and float(np.max(np.abs(seg0))) > 1e-5 if len(seg0) else False
        snd.write(P.path("30_elements/voice/%s.wav" % c["id"]), np.zeros(i1 - i0, np.float32))
        rec = {"file": "voice/%s.wav" % c["id"], "f": c["f"], "kind": "ambience", "raw_s": round(i0 / SR, 3), "raw_e": round(i1 / SR, 3), "samples": int(i1 - i0),
               "gain_db": 0.0, "offset_ms": 0, "offset_check": {"lags_samples": [0], "steps": [], "all_zero": True}, "amb": None,
               "note": "wordless clip: voice file is silence; place sound in the _amb file (r30 music rises here, d_ambience)"}
        if has_audio:
            from scipy.signal import butter, sosfiltfilt
            z = sosfiltfilt(butter(2, 60, "highpass", fs=SR, output="sos"), seg0).astype(np.float32); snd.assert_aligned(seg0, z, "amb_hpf60_zero_phase", steps)
            L = snd.lufs(z); g = float(np.clip(AMB_TARGET - L, -20, 12)) if L > -60 else 0.0
            z2, fi = snd.edge_fades(z * 10 ** (g / 20), sr=SR, in_ms=(10, 30), out_ms=(10, 30), in_target=20, out_target=20)
            snd.assert_aligned(z, z2, "amb_gain_fades", steps)
            snd.write(P.path("30_elements/voice/%s_amb.wav" % c["id"]), z2)
            rec.update({"amb": "voice/%s_amb.wav" % c["id"], "amb_lufs_raw": round(L, 1), "amb_gain_db": round(g, 1), "offset_check": {"lags_samples": steps[-1]["lags"], "steps": [s["step"] for s in steps], "all_zero": True}})
        out["clips"][c["id"]] = rec
        log(c["id"], c["f"], "wordless -> ambience only%s" % ("" if has_audio else " (no audio)"))
    # ---- voiced runs
    for run in runs:
        ids = [r["c"]["id"] for r in run]
        if todo and not (set(ids) & todo): continue
        f = run[0]["c"]["f"]; R = raw(f)
        items = [(r["c"], int(round(r["rs"] * SR)), min(int(round(r["re"] * SR)), len(R["x0"]))) for r in run]
        res = process_run(items, R, words, foreign, a, cache, [])
        out["runs"]["+".join(ids)] = json.loads(json.dumps(res["info"], default=float))
        for k, (c, i0, i1) in enumerate(items):
            steps = list(res["info"]["steps"])
            seg0 = R["x0"][i0:i1]; seg = res["y"][i0 - res["a"]:i1 - res["a"]].copy(); sp = R["speech"][i0:i1]
            seg, gain = finish_clip(seg, sp, a.target, a.ceiling, steps)
            # joined edge = previous / next clip of the same run continues the raw audio sample-exactly
            j_in = k > 0 and abs(items[k - 1][2] - i0) <= 1
            j_out = k < len(items) - 1 and abs(items[k + 1][1] - i1) <= 1
            z, fi = snd.edge_fades(seg, fade_in=not j_in, fade_out=not j_out); snd.assert_aligned(seg, z, "edge_fades", steps); seg = z
            e2e = snd.xcorr_lag(seg0, seg); ok = all(l == 0 for l in e2e) and len(seg0) == len(seg)
            steps.append({"step": "END_TO_END_vs_RAW", "len_ref": len(seg0), "len_out": len(seg), "lags": e2e, "ok": ok})
            if not ok: raise AssertionError("%s end-to-end offset %s" % (c["id"], e2e))
            snd.write(P.path("30_elements/voice/%s.wav" % c["id"]), seg)
            amb_rel = None
            if res["amb"] is not None:
                ab = res["amb"][i0 - res["a"]:i1 - res["a"]]
                ab, _ = snd.edge_fades(ab, fade_in=not j_in, fade_out=not j_out, in_ms=(10, 30), out_ms=(10, 30), in_target=20, out_target=20)
                amb_rel = "voice/%s_amb.wav" % c["id"]; snd.write(P.path("30_elements/" + amb_rel), ab)
            elif os.path.exists(P.path("30_elements/voice/%s_amb.wav" % c["id"])):
                # stale bed from an earlier treatment must not be mixed in: move it aside (never delete)
                dst = "/Volumes/CLAUDE/3_Work/_to_delete/eb-sound_stale_amb"; os.makedirs(dst, exist_ok=True)
                os.replace(P.path("30_elements/voice/%s_amb.wav" % c["id"]), os.path.join(dst, "%s_%s_amb.wav" % (os.path.basename(P.root), c["id"])))
            inp = res["info"]["input"][c["id"]]; ch = res["pick"]["per_clip"][c["id"]]
            rec = {"file": "voice/%s.wav" % c["id"], "f": c["f"], "kind": "voice", "run": "+".join(ids), "raw_s": round(i0 / SR, 3), "raw_e": round(i1 / SR, 3),
                   "samples": int(i1 - i0), "gain_db": round(gain, 2), "lufs": round(snd.lufs(seg[sp]) if sp.sum() > SR else snd.lufs(seg), 2),
                   "tp": round(snd.true_peak_db(seg), 2), "treatment": {"denoise": res["pick"]["denoise"], "post": res["pick"]["post"],
                   "score_in": inp["score"], "score_out": ch["score"], "delta": round((ch["score"] or 0) - (inp["score"] or 0), 3)},
                   "edges": {"joined_in": j_in, "joined_out": j_out, **fi},
                   "before": {"lufs": round(snd.lufs(seg0), 2), "tp": round(snd.true_peak_db(seg0), 2), "dnsmos": inp["dnsmos"], "snr_db": inp["snr_db"], "floor_db": inp["floor_db"]},
                   "offset_ms": 0, "offset_check": {"lags_samples": e2e, "steps": [s["step"] for s in steps], "all_zero": True},
                   "ltas": snd.ltas_bands(seg, SR, sp), "amb": amb_rel}
            t_, m_ = snd.momentary(seg, SR, 1.0, 0.25); idx = np.clip((t_ * SR).astype(int), 0, len(seg) - 1); ms = m_[sp[idx]] if sp.any() else m_
            rec["speech_st_p10_p90"] = [round(float(np.percentile(ms, 10)), 1), round(float(np.percentile(ms, 90)), 1)] if len(ms) else None
            pk_ = np.max(np.abs(seg)) + 1e-9; rms = np.sqrt(np.mean(seg[sp] ** 2)) if sp.any() else np.sqrt(np.mean(seg ** 2))
            rec["plr_db"] = round(float(20 * np.log10(pk_ / (rms + 1e-9))), 1)
            rec["dnsmos"] = snd.dnsmos(seg) or {}; sn = snd.snr_frames(seg, sp); rec["snr_db"] = sn[0]; rec["floor_db"] = sn[2]
            out["clips"][c["id"]] = rec
            for s in res["unsav"]:
                if s["s"] < i1 / SR and s["e"] > i0 / SR:
                    item = {"clip": c["id"], "words": s["w"], "raw": [s["s"], s["e"]], "why": "foreign speech under her voice - cannot be separated (r120: cut the phrase)"}
                    if item not in out["for_cutter"]: out["for_cutter"].append(item)
            log(c["id"], f, "%s/%s  DNSMOS %s -> %s  score %s -> %s  lag %s" % (rec["treatment"]["denoise"], rec["treatment"]["post"],
                (inp["dnsmos"] or {}).get("ovrl"), rec["dnsmos"].get("ovrl"), inp["score"], ch["score"], e2e))
    # tone continuity between neighbouring VOICED clips (EDL order)
    ids = [c["id"] for c in clipsA if (out["clips"].get(c["id"]) or {}).get("kind", "voice") == "voice" and c["id"] in out["clips"]]
    tone = []
    for p, q in zip(ids, ids[1:]):
        d = np.abs(np.array(out["clips"][p]["ltas"]) - np.array(out["clips"][q]["ltas"]))
        tone.append({"pair": [p, q], "max_band_diff_db": round(float(d[1:7].max()), 1), "mean_diff_db": round(float(d[1:7].mean()), 1)})
    out["tone_continuity"] = tone; out["elapsed_s"] = round(time.time() - t_start, 1)
    P.save("30_elements/voice/voice.json", json.loads(json.dumps(out, default=float)), schema="voice/2", made_by="eb-sound")
    print(json.dumps({"clips": len(out["clips"]), "elapsed_s": out["elapsed_s"], "for_cutter": out["for_cutter"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
