#!/usr/bin/env python3
"""ear.py - local substitutes for a listening pass (Claude cannot hear; Gemini video-listen is out until ~2026-11-25).

Used by critics.py (c_purity, c_balance). Every function reads files only and returns plain dicts with timecodes.
  dry_timeline(P)         - her RAW clip audio placed on the timeline (no processing, no music): the reference "what was said"
  transcribe(path)        - mlx-whisper large-v3-turbo, language en, word timestamps (local)
  compare_words(P, ...)   - planned words (timeline, non-foreign) vs whisper words of the FINAL mix and of the dry timeline:
                            lost_in_mix (heard in dry, not in final) = FAIL; missing in both = doubt (source / whisper limit)
  phrase_lid(P, ...)      - language ID per phrase chunk on the voice stem; a flagged chunk is re-run on the dry timeline and
                            its whisper words compared with the planned English text -> verdict real | false_alarm
  clicks_final(P, ...)    - LPC-residual click detector on the master; candidates explained by the SFX stem (an SFX within 30 ms)
                            or by the music stem (same candidate there) are dropped; direct discontinuity test at every cut;
                            self-calibrated recall by injecting audible clicks into this very master
  word_edges(P, ...)      - clipped word endings / onsets at real cuts: stem energy at the clip boundary vs the word's level
  margins(P, ...)         - voice-over-music margin per phrase in the 300-4000 Hz band + music level spread under her voice
"""
import os, sys, json, re, difflib
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd
from snd import SR
MLX_MODEL = "mlx-community/whisper-large-v3-turbo"
SCR = "/Volumes/CLAUDE/3_Work/scratch/eb-sound/ear"


def norm(t):
    t = t.lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return [w.strip("'") for w in t.split() if w.strip("'")]


def her_words(P, tl):
    W = {w["id"]: w for w in P.load("10_analysis/words.json")["words"]}
    out = []
    for wid, (s, e) in sorted(tl["words"].items(), key=lambda kv: kv[1][0]):
        w = W.get(wid) or {}
        if "foreign" in (w.get("flags") or []): continue
        for tok in norm(w.get("t") or w.get("text") or ""):
            out.append({"id": wid, "tok": tok, "s": s, "e": e})
    return out


def dry_timeline(P, tl, V):
    """Raw clip audio of every VOICED A clip at its timeline position (mono, exact samples). Cached by mtime of voice.json."""
    os.makedirs(SCR, exist_ok=True)
    out = os.path.join(SCR, "%s_dry_timeline.wav" % os.path.basename(P.root))
    vj = P.path("30_elements/voice/voice.json")
    if os.path.exists(out) and os.path.getmtime(out) > os.path.getmtime(vj): return out
    import ebio
    n = P.audio_samples(SR, tl); buf = np.zeros(n, np.float32); cache = P.path("50_build/cache/eb-sound")
    for c in tl["clips"]:
        rec = V.get("clips", {}).get(c["id"]) or {}
        if c.get("track", "A") != "A" or rec.get("kind", "voice") != "voice" or not rec.get("f"): continue
        raw = os.path.join(cache, rec["f"] + "_48k.wav")
        if not os.path.exists(raw): continue
        x, _ = snd.read(raw); seg = x[int(round(rec["raw_s"] * SR)):int(round(rec["raw_s"] * SR)) + rec["samples"]]
        at = ebio.clip_samples(c, tl["fps"], SR)[0] if c.get("tl_f") is not None and tl.get("fps") else int(round(c["tl_s"] * SR))
        L = snd.lufs(seg); g = 10 ** ((-20 - L) / 20) if L > -60 else 1.0
        b = min(n, at + len(seg)); buf[at:b] += seg[:b - at] * g
    snd.write(out, buf)
    return out


def transcribe(path, lang="en"):
    import mlx_whisper
    r = mlx_whisper.transcribe(path, path_or_hf_repo=MLX_MODEL, language=lang, word_timestamps=True, condition_on_previous_text=False, verbose=None)
    out, last = [], -1
    for seg in r.get("segments", []):
        for w in seg.get("words") or []:
            if w["end"] - w["start"] <= 0 or w["start"] < last - 0.01: continue
            last = w["end"]
            for tok in norm(w["word"]): out.append({"tok": tok, "s": round(w["start"], 3), "e": round(w["end"], 3), "p": round(w.get("probability", 0), 3)})
    return out


def _heard(planned, heard, tol=1.0):
    """For each planned token: matched token (exact or fuzzy >= 0.75 within the time window) or None."""
    a = [p["tok"] for p in planned]; b = [h["tok"] for h in heard]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    res = [None] * len(a)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1): res[i1 + k] = {"as": b[j1 + k], "how": "exact"}
        elif tag == "replace":
            for k in range(i2 - i1):
                best = None
                for j in range(j1, j2):
                    if abs(heard[j]["s"] - planned[i1 + k]["s"]) > tol + 1.0: continue
                    r = difflib.SequenceMatcher(a=a[i1 + k], b=b[j]).ratio()
                    if r >= 0.75 and (best is None or r > best[0]): best = (r, j)
                if best: res[i1 + k] = {"as": b[best[1]], "how": "fuzzy %.2f" % best[0]}
    return res


def compare_words(P, tl, V, master):
    planned = her_words(P, tl)
    if not planned: return {"planned": 0, "lost_in_mix": [], "missing_both": [], "note": "no planned words"}
    fin = transcribe(master); dry = transcribe(dry_timeline(P, tl, V))
    hf, hd = _heard(planned, fin), _heard(planned, dry)
    lost, both = [], []
    for p, f, d in zip(planned, hf, hd):
        if f is None and d is not None: lost.append({"tl": round(p["s"], 2), "word": p["tok"], "id": p["id"], "dry_heard_as": d["as"]})
        elif f is None and d is None: both.append({"tl": round(p["s"], 2), "word": p["tok"], "id": p["id"]})
    return {"planned": len(planned), "heard_final": sum(x is not None for x in hf), "heard_dry": sum(x is not None for x in hd),
            "lost_in_mix": lost, "missing_both": both, "final_text": " ".join(h["tok"] for h in fin)[:600]}


def phrase_lid(P, tl, V, voice_stem):
    """Language ID per phrase chunk of her words (gaps >= 0.3 s split, max 3 s) on the voice stem; flagged chunks re-checked."""
    import langid
    from scipy.signal import resample_poly
    def a16(path):
        x, sr = snd.read(path); return resample_poly(x, 1, 3).astype(np.float32) if sr == 48000 else x
    planned = her_words(P, tl)
    ws = []
    for p in planned:
        if ws and ws[-1]["id"] == p["id"]: continue
        ws.append({"id": p["id"], "s": p["s"], "e": p["e"]})
    chunks = []
    for w in ws:
        if chunks and w["s"] - chunks[-1]["e"] < 0.3 and w["e"] - chunks[-1]["s"] <= 3.0: chunks[-1]["e"] = w["e"]; chunks[-1]["ids"].append(w["id"])
        else: chunks.append({"s": w["s"], "e": w["e"], "ids": [w["id"]]})
    x = a16(voice_stem); dry_p = dry_timeline(P, tl, V); xd = a16(dry_p)
    flagged, n = [], 0
    for c in chunks:
        if c["e"] - c["s"] < 0.6: continue
        n += 1
        pr = langid.lid(x, c["s"], c["e"]); pt = pr.get("en", 0.0); best = max(pr, key=pr.get)
        if pt < 0.5 and best != "en" and pr[best] >= 0.5:
            s2, e2 = max(0, c["s"] - 0.5), c["e"] + 0.5
            pd = langid.lid(xd, s2, e2); ptd = pd.get("en", 0.0); bd = max(pd, key=pd.get)
            # her planned English words in this chunk heard by whisper on the dry audio?
            import soundfile as sf
            tmp = os.path.join(SCR, "lid_chunk.wav"); sf.write(tmp, xd[int(s2 * 16000):int(e2 * 16000)], 16000)
            hw = [h["tok"] for h in transcribe(tmp)]
            pw = [p["tok"] for p in planned if p["id"] in c["ids"]]
            hit = sum(1 for t in pw if any(difflib.SequenceMatcher(a=t, b=h).ratio() >= 0.75 for h in hw)) / max(1, len(pw))
            verdict = "false_alarm" if (ptd >= 0.5 or hit >= 0.6) else "real"
            flagged.append({"tl": [round(c["s"], 2), round(c["e"], 2)], "stem_lang": best, "stem_p": round(pr[best], 2), "stem_p_en": round(pt, 2),
                            "dry_lang": bd, "dry_p_en": round(ptd, 2), "planned_words_heard_in_dry": round(hit, 2), "planned": " ".join(pw), "heard": " ".join(hw), "verdict": verdict})
    return {"chunks": n, "flagged": flagged}


def clicks_final(P, tl, MX, master_path):
    m, _ = snd.read(P.path("30_elements/" + MX["master"]["file"]) if master_path is None else master_path)
    det = lambda y, sr: snd.click_detect_lpc(y, sr, k_mad=12.0)
    cands = det(m, SR)
    sfx, _ = snd.read(P.path("30_elements/" + MX["stems"]["sfx"])); mus, _ = snd.read(P.path("30_elements/" + MX["stems"]["music"]))
    mus_c = np.array([c[0] for c in det(mus, SR)]) if np.max(np.abs(mus)) > 1e-5 else np.array([])
    sfx_t = [e["tl"] for e in MX.get("events", []) if e.get("placed")]
    keep, expl = [], {"sfx": 0, "music": 0}
    for t, r in cands:
        i = int(t * SR)
        if np.max(np.abs(sfx[max(0, i - int(0.03 * SR)):i + int(0.03 * SR)])) > 1e-4 or any(-0.05 <= t - x <= 0.6 for x in sfx_t): expl["sfx"] += 1; continue
        if len(mus_c) and np.min(np.abs(mus_c - t)) < 0.003: expl["music"] += 1; continue
        keep.append({"tl": round(t, 3), "ratio_db": r})
    # direct discontinuity test at every cut: HF burst in +-2 ms of the cut vs the 40 ms around it (master)
    from scipy.signal import butter, sosfiltfilt
    hp = sosfiltfilt(butter(4, 3000, "highpass", fs=SR, output="sos"), m)
    cut_hits = []
    for c in tl["cuts"]:
        i = int(round(c * SR)); w = int(0.002 * SR); W = int(0.02 * SR)
        if i - W < 0 or i + W > len(hp): continue
        burst = float(np.max(np.abs(hp[i - w:i + w]))); around = np.concatenate([hp[i - W:i - 2 * w], hp[i + 2 * w:i + W]])
        ratio = 20 * np.log10(burst / (np.percentile(np.abs(around), 95) + 1e-9))
        if ratio > 10 and not any(-0.05 <= c - x <= 0.6 for x in sfx_t): cut_hits.append({"tl": round(c, 3), "hf_burst_db": round(float(ratio), 1)})
    sp = np.zeros(len(m), bool)
    for _, (s, e) in tl["words"].items(): sp[int(s * SR):int(e * SR)] = True
    cal = {"speech": snd.click_recall(m, detector=det, mask=sp, seed=11), "pauses": snd.click_recall(m, detector=det, mask=~sp, seed=12)}
    return {"candidates": keep, "explained": expl, "raw_candidates": len(cands), "cut_hits": cut_hits, "calibration": cal}


def word_edges(P, tl, V, voice_stem):
    """At every REAL cut between voiced A clips (not sample-contiguous): is the last word of the left clip still sounding at the
    cut (clipped ending) / is the first word of the right clip already sounding at the cut (clipped onset)?"""
    x, _ = snd.read(voice_stem); W = {w["id"]: w for w in P.load("10_analysis/words.json")["words"]}
    H = SR // 100
    def lev(a, b):
        a, b = max(0, a), min(len(x), b)
        return 10 * np.log10(np.mean(x[a:b].astype(np.float64) ** 2) + 1e-14) if b > a else -140.0
    A = [c for c in tl["clips"] if c.get("track", "A") == "A"]
    rows, bad = [], []
    for p, q in zip(A, A[1:]):
        rp, rq = V["clips"].get(p["id"]) or {}, V["clips"].get(q["id"]) or {}
        if (rp.get("edges") or {}).get("joined_out") and (rq.get("edges") or {}).get("joined_in"): continue
        cut = int(round(q["tl_s"] * SR))
        for side, c, rec in (("end", p, rp), ("start", q, rq)):
            if rec.get("kind", "voice") != "voice": continue
            ws = [(wid, se) for wid, se in tl["words"].items() if c["tl_s"] - 0.01 <= se[0] < c["tl_e"] + 0.01 and "foreign" not in (W.get(wid, {}).get("flags") or [])]
            if not ws: continue
            wid, (s, e) = (max(ws, key=lambda kv: kv[1][1]) if side == "end" else min(ws, key=lambda kv: kv[1][0]))
            wl = lev(int(s * SR), int(e * SR))
            # level of the 10-ms window just inside the boundary, BEFORE the edge fade (fades are 3-30 ms, measure 30-40 ms inside)
            edge = lev(cut - 4 * H, cut - 3 * H) if side == "end" else lev(cut + 3 * H, cut + 4 * H)
            gap = (cut / SR - e) if side == "end" else (s - cut / SR)
            rel = round(edge - wl, 1)
            row = {"clip": c["id"], "side": side, "word": (W.get(wid) or {}).get("t"), "word_gap_ms": round(gap * 1000), "edge_vs_word_db": rel}
            rows.append(row)
            if rel > -12: bad.append({"atom": c["id"], "tl": round(cut / SR, 2), "problem": "word '%s' still sounding %s dB under its level 30 ms %s the cut (gap %d ms) - clipped %s (owner: cutter pads)" % (
                row["word"], rel, "before" if side == "end" else "after", row["word_gap_ms"], "ending" if side == "end" else "onset")})
    return {"edges": rows, "bad": bad}


def margins(P, tl, MX, gain_lin):
    """Voice-over-music margin per phrase in the speech band (300-4000 Hz) and music level spread under her voice."""
    v, _ = snd.read(P.path("30_elements/" + MX["stems"]["voice"])); mu, _ = snd.read(P.path("30_elements/" + MX["stems"]["music"]))
    planned = her_words(P, tl); ph = []
    for p in planned:
        if ph and p["s"] - ph[-1]["e"] < 0.4: ph[-1]["e"] = max(ph[-1]["e"], p["e"]); ph[-1]["n"] += 1
        else: ph.append({"s": p["s"], "e": p["e"], "n": 1})
    tv, lv = snd.band_lufs_curve(v * gain_lin); tm, lm = snd.band_lufs_curve(mu * gain_lin)
    rows = []
    for q in ph:
        if q["e"] - q["s"] < 0.8: continue
        k = (tv >= q["s"]) & (tv <= q["e"]); vk = lv[k]
        if not k.any(): continue
        on = vk > np.median(vk) - 10               # loud part of the phrase (word tails excluded)
        vv = float(np.median(vk[on])); mm = float(np.median(lm[k][on]))
        rows.append({"tl": [round(q["s"], 2), round(q["e"], 2)], "voice_db": round(vv, 1), "music_db": round(mm, 1), "margin_db": round(vv - mm, 1)})
    mus = [r["music_db"] for r in rows if r["music_db"] > -100]
    spread = round(float(np.percentile(mus, 90) - np.percentile(mus, 10)), 1) if len(mus) >= 3 else 0.0
    return {"phrases": rows, "min_margin_db": min([r["margin_db"] for r in rows] or [99]), "music_spread_db": spread}
