#!/usr/bin/env python3
"""eb-sound mixer: voice + ambience + music spans (ducked) + silences + SFX events -> stems + master for the assembler.

usage: mix.py <project> [--amb-db -4] [--target -14] [--ceiling -7.0] [--tp-max -6.5] [--no-master]
v2 2026-11-22: master true-peak ceiling DECISION (DUCK, final): <= -6.5 dBTP measured by ffmpeg ebur128 (OFTV check wants
<= -6.0, DUCK corridor <= -5); the internal 4x-oversampled limiter runs at -7.0 and is lowered in 0.3 dB steps until ffmpeg
agrees. Room tone under every real cut between voiced clips (no bare digital silence); wordless clips' place sound as
ambience; music levelled under her voice (spread), lifted in long voiceless stretches (r30), back-timed to a musical ending;
SFX levelled relative to her speech loudness. Master asserted sample-aligned with the pre-master and exactly frames/fps*48k.
Reads : 20_plan/edl.json (via ebio timeline, NOT written), 10_analysis/words.json, 30_elements/voice/voice.json + C###.wav,
        30_elements/music/music.json, 30_elements/sfx/sfx.json, 30_elements/gfx/G*/spec.json (anchors), library index files.
Writes: 30_elements/voice/stem_voice.wav, voice/stem_amb.wav, music/stem_music.wav, sfx/stem_sfx.wav,
        music/mix_master.wav (+ music/mix.json with every gain/position and the sync assertion).
All positions are integer samples derived from timeline seconds; voice in the master is asserted lag 0 vs the voice stem.
"""
import os, sys, json, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd
from snd import SR


def S(t): return int(round(t * SR))


def load_audio(path, ch=2):
    tmp = "/Volumes/CLAUDE/3_Work/scratch/eb-sound/cache_decode"; os.makedirs(tmp, exist_ok=True)
    out = os.path.join(tmp, "%s_%d.wav" % (os.path.basename(path).replace(" ", "_"), ch))
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(path): snd.ff_extract(path, out, SR, ch)
    x, _ = snd.read(out, mono=(ch == 1)); return x


def place(buf, x, at, gain=1.0):
    a = max(0, at); b = min(len(buf), at + len(x))
    if b > a: buf[a:b] += x[a - at:b - at] * gain


def env_follow(active, attack_s=0.15, release_s=0.6, min_gap_s=0.8):
    """Ducking envelope 0..1 (1 = voice present). Gaps shorter than min_gap stay ducked (no pumping). Look-ahead attack."""
    a = active.astype(bool).copy(); n = len(a); g = int(min_gap_s * SR)
    idx = np.flatnonzero(np.diff(np.concatenate([[0], a.astype(int), [0]])))
    starts, ends = idx[0::2], idx[1::2]
    for e, s in zip(ends[:-1], starts[1:]):
        if s - e < g: a[e:s] = True
    from scipy.ndimage import uniform_filter1d
    D = SR // 100; m = (n + D - 1) // D
    c = np.concatenate([a, np.zeros(m * D - n, bool)]).reshape(m, D).max(1).astype(float)
    ka, kr = max(1, int(attack_s * 100)), max(1, int(release_s * 100))
    out = np.zeros(m)
    # look-ahead attack (ramp up BEFORE speech) and slow release after it
    for i in range(m):
        out[i] = c[i]
    for i in range(m - 2, -1, -1): out[i] = max(out[i], out[i + 1] - 1.0 / ka)
    for i in range(1, m): out[i] = max(out[i], out[i - 1] - 1.0 / kr)
    return np.interp(np.arange(n), np.arange(m) * D, out)


MUSIC_SLEW_DB_PER_200MS = 4.5   # c_balance k_balance_4 limit is 6 dB / 200 ms; keep margin


def slew_db(g, per_200ms):
    """Limit how fast a gain curve (dB, one value per sample) may change: max per_200ms dB in any 200 ms. Only LOWERS the curve
    (rises start later, falls start earlier), so the music is never louder than the plan - ducking still lands before speech."""
    D = SR // 100; m = (len(g) + D - 1) // D
    c = np.concatenate([g, np.full(m * D - len(g), g[-1] if len(g) else 0.0)]).reshape(m, D).min(1)
    d = per_200ms / 20.0
    for i in range(1, m): c[i] = min(c[i], c[i - 1] + d)
    for i in range(m - 2, -1, -1): c[i] = min(c[i], c[i + 1] + d)
    return np.minimum(g, np.interp(np.arange(len(g)), np.arange(m) * D + D / 2, c)) if len(g) else g


PHRASE_MAX_DB = 4.0


def phrase_level(voice, speech, gap_s=0.20, ramp_s=0.06):
    """Gentle per-PHRASE level matching (round 2, c_balance k_balance_x0): one static gain per phrase (speech bridged over gaps
    < 0.30 s) toward the median phrase loudness, +-4 dB, 80 ms ramps placed in the pauses. No attack/release on syllables, so it
    neither pumps nor lifts the floor between words (the old level_rider did both). Edits `voice` in place, returns a report."""
    idx = np.flatnonzero(np.diff(np.concatenate([[0], speech.astype(int), [0]])))
    st, en = list(idx[0::2]), list(idx[1::2]); ph = []
    for a_, b_ in zip(st, en):
        if ph and a_ - ph[-1][1] < S(gap_s): ph[-1][1] = b_
        else: ph.append([a_, b_])
    ph = [p for p in ph if p[1] - p[0] >= S(0.6)]
    if len(ph) < 2: return []
    Ls = [snd.lufs(voice[a_:b_]) for a_, b_ in ph]; ok = [l for l in Ls if l > -60]
    if not ok: return []
    tgt = float(np.median(ok)); gs = [float(np.clip(tgt - l, -PHRASE_MAX_DB, PHRASE_MAX_DB)) if l > -60 else 0.0 for l in Ls]
    D = SR // 100; m = (len(voice) + D - 1) // D; gdb = np.zeros(m)
    cen = [((a_ + b_) / 2) / D for a_, b_ in ph]
    # constant inside each phrase; between phrases a ramp of ramp_s centred in the pause
    for k, (a_, b_) in enumerate(ph):
        lo = 0 if k == 0 else int((ph[k - 1][1] + a_) / 2 / D + ramp_s * 50)
        hi = m if k == len(ph) - 1 else int((b_ + ph[k + 1][0]) / 2 / D - ramp_s * 50)
        gdb[lo:hi] = gs[k]
        if k < len(ph) - 1:
            r0, r1 = hi, int((b_ + ph[k + 1][0]) / 2 / D + ramp_s * 50)
            if r1 > r0: gdb[r0:r1] = np.linspace(gs[k], gs[k + 1], r1 - r0)
    g = np.interp(np.arange(len(voice)), np.arange(m) * D, 10 ** (gdb / 20)).astype(np.float32)
    voice *= g
    return [{"tl": [round(a_ / SR, 2), round(b_ / SR, 2)], "lufs": round(l, 1), "gain_db": round(x, 1)} for (a_, b_), l, x in zip(ph, Ls, gs)]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--amb-db", type=float, default=None)
    ap.add_argument("--target", type=float, default=-14.0); ap.add_argument("--ceiling", type=float, default=-7.0)
    ap.add_argument("--tp-max", type=float, default=-6.5)
    ap.add_argument("--lim-attack", type=float, default=1.0); ap.add_argument("--lim-release", type=float, default=25.0)
    a = ap.parse_args()
    import ebio
    P = ebio.Project(a.project)
    tl = P.timeline(write=False); V = P.load("30_elements/voice/voice.json")
    M = P.load("30_elements/music/music.json", default={"spans": [], "silences": []}); X = P.load("30_elements/sfx/sfx.json", default={"events": []})
    prof = P.load("10_analysis/profile.json", default={})
    amb_db = a.amb_db if a.amb_db is not None else {"none": None, "low": -10.0, "mid": -6.0, "high": -3.0}.get(
        ((prof.get("dials") or {}).get("d_ambience") or {}).get("value", "mid"), -6.0)
    n = S(tl["dur"]) + SR  # 1 s tail for SFX/music release
    voice = np.zeros(n, np.float32); amb = np.zeros(n, np.float32); report = {"clips": [], "spans": [], "events": [], "silences": []}
    byclip = {c["id"]: c for c in tl["clips"]}
    speech = np.zeros(n, bool)
    for c in tl["clips"]:
        if c.get("track", "A") != "A": continue
        rec = V["clips"].get(c["id"])
        if not rec: report["clips"].append({"clip": c["id"], "voice": None}); continue
        x, _ = snd.read(P.path("30_elements/" + rec["file"]))
        if c.get("tl_f") is not None and tl.get("fps"):   # CONTRACTS v2: sample positions from FRAMES (tl_s is rounded to ms)
            at, want = ebio.clip_samples(c, tl["fps"], SR)
        else:
            at = S(c["tl_s"]); want = S(c["tl_e"]) - at
        _fit = None
        if abs(len(x) - want) > 1 and not c.get("w_in") and len(x) > 0:
            # 2026-11-23: wordless clip whose picture got a speed change / re-trim after the voice pass (slow-motion B/A
            # without speech). Its sound is only ambience: fit it to the slot at natural speed by mirror-looping (no
            # pitch change, no click at the joins) or trimming. Speech clips still hard-fail below.
            def _fit(z, w=want):
                if len(z) >= w: return z[:w]
                parts = [z]; r = z[::-1]; tot = len(z)
                while tot < w: parts.append(r); tot += len(r); r = r[::-1]
                return np.concatenate(parts)[:w]
            x = _fit(x)
        if abs(len(x) - want) > 1:
            raise AssertionError("%s voice %d samples, timeline slot %d (speed change on speech? EDL changed after voice?)" % (c["id"], len(x), want))
        place(voice, x, at)
        if rec.get("amb") and amb_db is not None:
            y, _ = snd.read(P.path("30_elements/" + rec["amb"]))
            if _fit is not None: y = _fit(y)
            if len(y) != len(x): raise AssertionError("%s amb %d samples != voice %d" % (c["id"], len(y), len(x)))
            place(amb, y, at, 10 ** ((amb_db + rec.get("gain_db", 0)) / 20))
        report["clips"].append({"clip": c["id"], "at_sample": at, "samples": len(x)})
    for w, (s, e) in tl["words"].items(): speech[S(s):S(e)] = True
    report["phrase_level"] = phrase_level(voice, speech)   # round 2: static gain per phrase (not a rider/compressor)
    # ---------------- room tone under real cuts (task 2026-11-22: no cut may land on bare digital silence)
    # Between two VOICED A clips that are not sample-contiguous in the raw file, the voice clips carry edge fades; a short bed
    # of each side's own floor (quietest 0.4 s between words of the processed clip) bridges the cut: A's tone fades in under A's
    # fade-out, crossfades to B's tone at the cut, B's tone fades out under B's fade-in. Tone level = that clip's own floor.
    report["room_tone"] = []
    Aon = [c for c in tl["clips"] if c.get("track", "A") == "A"]
    def clip_pos(c):
        if c.get("tl_f") is not None and tl.get("fps"): return ebio.clip_samples(c, tl["fps"], SR)
        return S(c["tl_s"]), S(c["tl_e"]) - S(c["tl_s"])
    tones = {}
    def tone_of(cid):
        if cid not in tones:
            rec = V["clips"].get(cid) or {}
            if rec.get("kind", "voice") != "voice": tones[cid] = (None, None); return tones[cid]
            x, _ = snd.read(P.path("30_elements/" + rec["file"])); at_, _n = clip_pos(byclip[cid])
            m_ = speech[at_:at_ + len(x)]
            m_ = np.concatenate([m_, np.zeros(len(x) - len(m_), bool)]) if len(m_) < len(x) else m_
            from scipy.ndimage import binary_dilation
            tones[cid] = snd.room_tone(x, binary_dilation(m_, iterations=int(0.08 * SR)))
        return tones[cid]
    for p, q in zip(Aon, Aon[1:]):
        rp, rq = V["clips"].get(p["id"]) or {}, V["clips"].get(q["id"]) or {}
        if rp.get("kind", "voice") != "voice" or rq.get("kind", "voice") != "voice": continue
        if (rp.get("edges") or {}).get("joined_out") and (rq.get("edges") or {}).get("joined_in"): continue
        b0, _n = clip_pos(q); tp_, lp = tone_of(p["id"]); tq_, lq = tone_of(q["id"])
        if tp_ is None and tq_ is None: continue
        fo = max(S(0.003), S(((rp.get("edges") or {}).get("out_ms") or 20) / 1000)); fi = max(S(0.003), S(((rq.get("edges") or {}).get("in_ms") or 5) / 1000))
        L_ = fo + fi; bed = np.zeros(L_, np.float32)
        def loop(t, k):
            t = t if t is not None else np.zeros(k, np.float32)
            return np.tile(t, k // len(t) + 1)[:k] if len(t) else np.zeros(k, np.float32)
        ta, tb = loop(tp_ if tp_ is not None else tq_, L_), loop(tq_ if tq_ is not None else tp_, L_)
        xf = np.clip((np.arange(L_) - (fo - S(0.005))) / max(1, S(0.01)), 0, 1)           # 10-ms crossfade A->B tone at the cut
        # power-complementary to the voice edge fades (raised cosine of the same length): tone^2 + voice_floor^2 = const
        gA = 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, fo)); gB = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, fi))
        env = np.concatenate([np.sqrt(np.clip(1 - gA ** 2, 0, 1)), np.sqrt(np.clip(1 - gB ** 2, 0, 1))])
        bed = ((ta * (1 - xf) + tb * xf) * env).astype(np.float32)
        place(amb, bed, b0 - fo)
        report["room_tone"].append({"cut_tl": round(b0 / SR, 3), "between": [p["id"], q["id"]], "len_ms": round(L_ / SR * 1000, 1), "floor_db": [lp, lq]})
    vlufs = snd.lufs(voice[speech]) if speech.sum() > SR else snd.lufs(voice)
    report["voice_lufs_speech"] = round(vlufs, 2); report["amb_db"] = amb_db
    # ---------------- music
    music = np.zeros((n, 2), np.float32); mgain = np.zeros(n, np.float32)   # applied music gain (linear) -> c_balance k_balance_4
    W_ = {w["id"]: w for w in P.load("10_analysis/words.json")["words"]}
    sp_her = np.zeros(n, bool)
    for w, (s_, e_) in tl["words"].items():
        if "foreign" not in (W_.get(w, {}).get("flags") or []): sp_her[S(s_):S(e_)] = True
    duck = env_follow(sp_her)
    W = P.load("10_analysis/words.json")
    # long voiceless stretches (teaser, B-roll without her voice, final card): music breathes up further (r30)
    long_gap_s = 2.5
    lg = ~env_follow(sp_her, 0.0, 0.0, 0.8).astype(bool)          # no-voice mask (short gaps already bridged)
    idx_ = np.flatnonzero(np.diff(np.concatenate([[0], lg.astype(int), [0]]))); lgm = np.zeros(n, bool)
    for a_, b_ in zip(idx_[0::2], idx_[1::2]):
        if b_ - a_ >= S(long_gap_s): lgm[a_:b_] = True
    from scipy.ndimage import uniform_filter1d
    D_ = SR // 100
    lg_env = uniform_filter1d(np.concatenate([lgm, np.zeros((-n) % D_, bool)]).reshape(-1, D_).max(1).astype(float), 80)   # ~0.8 s ramps
    lg_env = np.interp(np.arange(n), np.arange(len(lg_env)) * D_ + D_ / 2, lg_env)
    for k_sp, sp in enumerate(M.get("spans", [])):
        s0, s1 = byclip[sp["from_clip"]]["tl_s"], byclip[sp["to_clip"]]["tl_e"]
        if sp.get("tl_from") is not None: s0 = sp["tl_from"]
        if sp.get("tl_to") is not None: s1 = sp["tl_to"]
        trk = load_audio(os.path.join(snd.EDITOR, sp["file"]), 2)
        beats = json.load(open(os.path.join(snd.EDITOR, sp["beat_grid"]))) if sp.get("beat_grid") and os.path.exists(os.path.join(snd.EDITOR, sp["beat_grid"])) else {}
        L = S(s1) - S(s0)
        t_in = sp.get("track_in", (beats.get("downbeats") or [0.0])[0])
        end_mode = sp.get("end", "fade")
        if end_mode == "track_end":
            # back-time: the track's own ending lands on the span end (musical ending, not a hard stop). Start snapped to the
            # nearest beat at/after the ideal start so the track still begins on the grid.
            ideal = len(trk) / SR - (s1 - s0)
            if ideal >= 0:
                bs = [b for b in (beats.get("beats") or []) if b >= ideal - 1e-6]
                t_in = bs[0] if bs and bs[0] - ideal < 0.6 else ideal
            else: t_in = 0.0
        seg = trk[S(t_in):]
        while len(seg) < L:  # loop on a downbeat with 1 s crossfade (back-timed spans loop at the START so the end stays natural)
            k = S(1.0); nxt = trk[S((beats.get("downbeats") or [0.0])[0]):]
            fade = np.linspace(1, 0, k)[:, None]
            if end_mode == "track_end": seg = np.concatenate([nxt[:-k], nxt[-k:] * fade + seg[:k] * (1 - fade), seg[k:]])
            else: seg = np.concatenate([seg[:-k], seg[-k:] * fade + nxt[:k] * (1 - fade), nxt[k:]])
        seg = seg[-L:].copy() if end_mode == "track_end" else seg[:L].copy()
        fi, fo = S(sp.get("fade_in", 1.5)), S(sp.get("fade_out", 1.5))
        fcurve = np.ones(L, np.float32); fcurve[:fi] = np.linspace(0, 1, fi)
        if fo > 0: fcurve[-fo:] = np.minimum(fcurve[-fo:], np.linspace(1, 0, fo))
        seg *= fcurve[:, None]
        # level: under voice = voice + duck_db ; short gaps +lift ; long voiceless stretches +lift_long
        tl_track = snd.lufs(trk[S(t_in):S(t_in) + min(len(trk) - S(t_in), S(60))])
        base = vlufs + sp.get("duck_db", -14) - tl_track
        lift = sp.get("lift_in_gaps_db", 4); lift_long = sp.get("lift_long_db", 9)
        dk = duck[S(s0):S(s0) + L]
        # music levelling under her voice: the track's own loudness (3-s windows) is evened while ducked, +-6 dB, so the
        # music bed stays steady under every phrase (spread <= 4 dB); the natural ending after her last word is left alone.
        tm, mm_ = snd.momentary(seg.mean(1), SR, 3.0, 0.1)
        lev = np.clip(np.median(mm_[mm_ > -60]) - mm_, -6, 6) if (mm_ > -60).any() else np.zeros_like(mm_)
        lev = np.where(mm_ > -60, lev, 0.0)
        lev_s = np.interp(np.arange(L), tm * SR, lev)
        last_word = max([e_ for w_, (s_, e_) in tl["words"].items() if "foreign" not in (W_.get(w_, {}).get("flags") or [])] or [s1])
        after = np.arange(L) / SR + s0 > last_word + 0.3
        lev_s = np.where(after, lev_s * np.clip(1 - (np.arange(L) / SR + s0 - last_word - 0.3) / 1.0, 0, 1), lev_s) * dk
        g_db = base + lift * (1 - dk) + (lift_long - lift) * lg_env[S(s0):S(s0) + L] * (1 - dk) + lev_s
        g_db = slew_db(g_db, MUSIC_SLEW_DB_PER_200MS)   # round 2: smooth ramps, never louder than planned (c_balance k_balance_4)
        seg *= (10 ** (g_db / 20))[:, None]
        place(music, seg, S(s0)); mgain[S(s0):S(s0) + L] += (fcurve * 10 ** (g_db / 20))[:max(0, min(L, n - S(s0)))]
        tlb = [round(s0 + (b - t_in), 3) for b in (beats.get("beats") or []) if b >= t_in and s0 + (b - t_in) < s1]
        report["spans"].append({"id": sp["id"], "tl": [round(s0, 3), round(s1, 3)], "track_in": round(float(t_in), 3), "end": end_mode, "base_gain_db": round(base, 2), "lift_db": lift,
                                "lift_long_db": lift_long, "levelling_db_p5_p95": [round(float(np.percentile(lev_s, 5)), 1), round(float(np.percentile(lev_s, 95)), 1)],
                                "track_lufs": round(tl_track, 1), "tl_beats": tlb, "track_end_at_tl": round(s0 + (len(trk) / SR - t_in), 3) if end_mode == "track_end" else None})
    # silences (r103) and accents (r102)
    tlw = tl["words"]
    for si in M.get("silences", []):
        t0 = tlw[si["at_word"]][1] if si.get("at_word") in tlw else si.get("tl")
        if t0 is None: continue
        a0, a1, f = S(t0), S(t0 + si["dur"]), S(0.25)
        g = np.ones(n); g[a0:a1] = 0; g[max(0, a0 - f):a0] = np.linspace(1, 0, a0 - max(0, a0 - f)); g[a1:a1 + f] = np.linspace(0, 1, len(g[a1:a1 + f]))
        music *= g[:, None]; mgain *= g.astype(np.float32); report["silences"].append({"tl": round(t0, 3), "dur": si["dur"], "why": si.get("why")})
    for ac in M.get("accents", []):
        t0 = tlw[ac["at_word"]][0] if ac.get("at_word") in tlw else ac.get("tl")
        if t0 is None: continue
        if ac.get("kind") == "pause":
            a0, a1 = S(t0 - 0.5), S(t0 + 0.1); r_ = np.linspace(1, 0, a1 - a0) ** 2; music[a0:a1] *= r_[:, None]; mgain[a0:a1] *= r_
            u_ = np.linspace(0, 1, len(music[a1:a1 + S(0.3)])); music[a1:a1 + S(0.3)] *= u_[:, None]; mgain[a1:a1 + S(0.3)] *= u_
        elif ac.get("kind") == "lift":
            a0, a1 = S(t0), S(t0 + 2.0); music[a0:a1] *= 10 ** (3 / 20); mgain[a0:a1] *= 10 ** (3 / 20)
    # ---------------- sfx
    sfx = np.zeros((n, 2), np.float32); sfx_ix = {it["file"]: it for it in json.load(open(os.path.join(snd.EDITOR, "library/sfx/index.json")))["items"]}
    for ev in X.get("events", []):
        an = ev.get("anchor", {}); t0 = None
        if "gfx" in an:
            spec = P.load("30_elements/gfx/%s/spec.json" % an["gfx"]); w = spec.get("anchor", {}).get("word")
            t0 = (tlw[w][0] if w in tlw else None)
            if t0 is None and spec.get("anchor", {}).get("clip") in byclip: t0 = byclip[spec["anchor"]["clip"]]["tl_s"]   # e2e: gfx anchored to a clip (title on a wordless clip)
            if t0 is not None: t0 += spec.get("anchor", {}).get("offset", 0.0) + (spec.get("dur", 0) if an.get("at") == "out" else 0)
        elif "word" in an: t0 = tlw.get(an["word"], [None])[0]
        elif "cut" in an: t0 = tl["cuts"][an["cut"]]
        elif "clip" in an: c = byclip[an["clip"]]; t0 = c["tl_s"] if an.get("at", "start") == "start" else c["tl_e"]
        elif "tl" in an: t0 = an["tl"]
        if t0 is None: report["events"].append({"id": ev["id"], "placed": False, "why": "anchor not on timeline"}); continue
        # e2e 2026-11-22: SKILL rule "never two within 1 s" was not enforced (section swoosh 0.26 s after a gfx whoosh -> c_sfx FAIL).
        # Events are planned gfx first, so a section sound that lands within 1 s of an already placed sound is dropped.
        t0 += an.get("offset", 0.0)   # 2026-11-22: offset BEFORE the 1-s check (entry/exit cues of one graphic were compared at the same base time)
        _near = [e for e in report["events"] if e.get("placed") and abs(e["tl"] - t0) < 1.0]
        if _near: report["events"].append({"id": ev["id"], "placed": False, "why": "within 1 s of %s (one sound per moment)" % _near[0]["id"]}); continue
        y = load_audio(os.path.join(snd.EDITOR, ev["file"]), 2)
        pk = int(np.argmax(np.abs(y).max(1))) if ev.get("align", "peak") == "peak" else 0
        # level relative to HER speech loudness (task 2026-11-22: SFX under the voice): loudest 400-ms window of the sound =
        # voice speech LUFS + rel_lu (default -8 LU while she speaks within 0.5 s, -4 LU in voiceless moments)
        near_voice = bool(sp_her[max(0, S(t0 - 0.5)):S(t0 + 0.5)].any())
        rel = ev.get("rel_lu", -8.0 if near_voice else -4.0)
        # round 2: a sound whose peak lands INSIDE one of her words masks that word (G03 click on 'street' -> whisper lost
        # 'street food ... knafeh' in the mix). Inside a word: at least 14 LU under her voice.
        _pk_at = S(t0) if 0 <= S(t0) < len(sp_her) else None
        if _pk_at is not None and sp_her[_pk_at]: rel = min(rel, -14.0)
        yy = y.mean(1); yy = np.concatenate([yy, np.zeros(max(0, S(0.45) - len(yy)), yy.dtype)])   # sounds < 0.4 s measured -70 -> +60 dB bug (2026-11-22)
        _, mm_s = snd.momentary(yy, SR, 0.4, 0.05); peak_l = float(np.max(mm_s)) if len(mm_s) else -30.0
        g_ev = vlufs + rel - peak_l if "rel_lu" in ev or ev.get("level", "rel_voice") == "rel_voice" else ev.get("gain_db", -12)
        place(sfx, y, S(t0) - pk, 10 ** (g_ev / 20))
        report["events"].append({"id": ev["id"], "placed": True, "tl": round(t0, 3), "peak_offset_s": round(pk / SR, 3), "file": ev["file"],
                                 "gain_db": round(float(g_ev), 2), "rel_lu_to_voice": rel, "near_voice": near_voice, "anchor": an,
                                 "family": (sfx_ix.get(ev["file"]) or {}).get("family"), "type": (sfx_ix.get(ev["file"]) or {}).get("type")})
    # ---------------- stems + master
    # CONTRACTS v2: every stem and the master have EXACTLY frames/fps*48000 samples (ebio.Project.audio_samples); the 1 s
    # release tail used while placing is cut here with a 20 ms fade (a fade never shifts samples).
    nx = P.audio_samples(SR, tl)
    def fit(x):
        x = x[:nx] if len(x) >= nx else np.concatenate([x, np.zeros((nx - len(x),) + x.shape[1:], x.dtype)])
        k = min(len(x), S(0.02)); x = x.copy()
        if k: x[-k:] *= (np.linspace(1, 0, k)[:, None] if x.ndim == 2 else np.linspace(1, 0, k)).astype(x.dtype)
        return x
    voice, amb, music, sfx, speech = fit(voice), fit(amb), fit(music), fit(sfx), speech[:nx]
    report["samples"] = nx
    v2 = np.repeat(voice[:, None], 2, 1); a2 = np.repeat(amb[:, None], 2, 1)
    snd.write(P.path("30_elements/voice/stem_voice.wav"), v2); snd.write(P.path("30_elements/voice/stem_amb.wav"), a2)
    snd.write(P.path("30_elements/music/stem_music.wav"), music); snd.write(P.path("30_elements/sfx/stem_sfx.wav"), sfx)
    mix = v2 + a2 + music + sfx
    L0 = snd.lufs(mix); ceiling = a.ceiling; tries = []
    for attempt in range(5):
        g = a.target - L0
        for it in range(8):                     # the limiter eats loudness: iterate gain until the limited master hits target
            m2 = (mix * 10 ** (g / 20)).astype(np.float32)
            m3, gr = snd.limiter(m2, ceiling, attack_ms=a.lim_attack, release_ms=a.lim_release, return_gain=True)   # tuned 2026-11-22 on the demo
            L3 = snd.lufs(m3)
            if abs(L3 - a.target) <= 0.2: break
            g += a.target - L3
        snd.write(P.path("30_elements/music/mix_master.wav"), m3)
        e = snd.ebur_ffmpeg(P.path("30_elements/music/mix_master.wav")); tries.append({"ceiling": ceiling, "ffmpeg": e})
        if e["TP"] <= a.tp_max: break
        ceiling -= 0.3                          # ffmpeg's true-peak meter reads a bit higher than the internal 4x one
    # what the corridor costs the voice: the stem through the same gain + limiter gain curve
    v_in_master = (voice * 10 ** (g / 20) * gr).astype(np.float32)
    snd.write(P.path("30_elements/music/voice_in_master.wav"), v_in_master)     # for per-phrase DNSMOS in c_purity
    sp_i = np.flatnonzero(speech)[: SR * 60]
    report["voice_dnsmos"] = {"stem": snd.dnsmos(voice[sp_i]), "as_in_master": snd.dnsmos(v_in_master[sp_i]),
                              "limiter_gr_db_p50_p95": [round(float(np.percentile(20 * np.log10(gr[sp_i] + 1e-9), q)), 1) for q in (50, 5)]}
    steps = []
    snd.assert_aligned(m2, m3, "master_limiter(vs pre-master)", steps)
    if len(m3) != nx: raise AssertionError("master %d samples != contract %d" % (len(m3), nx))
    steps.append({"step": "master_length_vs_video", "samples": int(len(m3)), "contract": int(nx), "ok": True})
    lags = snd.xcorr_lag(voice, m3.mean(1)); steps.append({"step": "voice_stem_vs_master", "lags": lags, "ok": all(l == 0 for l in lags)})
    if not steps[-1]["ok"]: raise AssertionError("voice in master is offset %s" % lags)
    report["music_gain_db_20hz"] = [round(float(20 * np.log10(v + 1e-6)), 2) for v in mgain[::SR // 20]]
    report.update({"master": {"file": "music/mix_master.wav", "gain_db": round(g, 2), "ceiling_dbtp": round(ceiling, 2), "tp_max_dbtp": a.tp_max,
                              "lufs": round(snd.lufs(m3), 2), "tp": round(snd.true_peak_db(m3), 2), "ffmpeg": tries[-1]["ffmpeg"], "ceiling_tries": tries},
                   "sync_steps": steps, "voice_in_master": "music/voice_in_master.wav",
                   "stems": {"voice": "voice/stem_voice.wav", "amb": "voice/stem_amb.wav", "music": "music/stem_music.wav", "sfx": "sfx/stem_sfx.wav"},
                   "stem_gain_db_to_master": round(g, 2)})
    P.save("30_elements/music/mix.json", json.loads(json.dumps(report, default=float)), schema="mix/1", made_by="eb-sound")
    print(json.dumps({k: report[k] for k in ("master", "voice_lufs_speech", "spans", "silences")}, ensure_ascii=False))
    print("events placed:", sum(e["placed"] for e in report["events"]), "/", len(report["events"]))


if __name__ == "__main__":
    main()
