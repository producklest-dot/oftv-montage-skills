#!/usr/bin/env python3
"""Foreign-speech finder (k_purity_1, r17/r18).

Lesson from the first test (F15, 2026-11-21): transcribing with "auto" language is useless for mixed speech - whisper
TRANSLATES her English into Russian (and the Russian asides into English). So detection is done per short speech CHUNK
with whisper's language-ID head only (faster-whisper medium, local), no transcription:
  1. word timestamps in the video language (mlx whisper large-v3-turbo) -> speech chunks split at pauses >= 0.2 s,
     max 3 s; plus energy-detected speech with no words (asides whisper skipped);
  2. language probabilities per chunk; chunk is foreign when P(target) < 0.5 and P(other) >= 0.5.
usage: langid.py audio.wav [--lang en] [--json out.json]  ->  {"spans":[{"s","e","lang","p","p_target"}], "target_words":[...]}
Limit: finds a foreign LANGUAGE, not a foreign SPEAKER talking the same language (needs diarisation - not covered);
chunks < 0.6 s are not judged (too short for language ID).
"""
import sys, os, json, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
MLX_MODEL = "mlx-community/whisper-large-v3-turbo"
_fw = None


def words_target(path, lang):
    import mlx_whisper
    r = mlx_whisper.transcribe(path, path_or_hf_repo=MLX_MODEL, language=lang, word_timestamps=True,
                               condition_on_previous_text=False, verbose=None)
    out, last = [], -1
    for seg in r.get("segments", []):
        for w in seg.get("words") or []:
            if w["end"] - w["start"] <= 0 or w["start"] < last - 0.01: continue   # hallucination loops
            last = w["end"]
            out.append({"s": round(w["start"], 3), "e": round(w["end"], 3), "t": w["word"].strip(), "p": round(w.get("probability", 0), 3)})
    return out


def lid(audio16, s, e):
    global _fw
    if _fw is None:
        from faster_whisper import WhisperModel
        _fw = WhisperModel("medium", device="cpu", compute_type="int8")
    seg = audio16[int(s * 16000):int(e * 16000)].astype(np.float32)
    lang, p, allp = _fw.detect_language(seg)
    return dict(allp)


def chunks_from(words, audio16, max_len=3.0, gap=0.2):
    ch = []
    for w in words:
        if ch and w["s"] - ch[-1]["e"] < gap and w["e"] - ch[-1]["s"] <= max_len: ch[-1]["e"] = w["e"]; ch[-1]["n"] += 1
        else: ch.append({"s": w["s"], "e": w["e"], "n": 1})
    # energy speech without words (asides whisper dropped)
    import snd
    x = audio16
    t, m = snd.momentary(np.repeat(x, 3), 48000, 0.1, 0.05)
    thr = np.percentile(m, 95) - 25
    act = m > thr; s0 = None
    for i, a in enumerate(act):
        if a and s0 is None: s0 = t[i]
        if (not a or i == len(act) - 1) and s0 is not None:
            e0 = t[i]
            if e0 - s0 >= 0.8 and not any(c["s"] - 0.2 < e0 and c["e"] + 0.2 > s0 for c in ch):
                ch.append({"s": round(float(s0), 3), "e": round(float(min(e0, s0 + max_len)), 3), "n": 0})
            s0 = None
    return sorted(ch, key=lambda c: c["s"])


def foreign_spans(path, lang="en"):
    import soundfile as sf
    from scipy.signal import resample_poly
    x, sr = sf.read(path, dtype="float32", always_2d=True); x = x.mean(1)
    if sr != 16000:
        from math import gcd
        g = gcd(16000, sr); x = resample_poly(x, 16000 // g, sr // g).astype(np.float32)
    tw = words_target(path, lang)
    out = {"spans": [], "chunks": [], "target_words": tw}
    for c in chunks_from(tw, x):
        if c["e"] - c["s"] < 0.6: continue
        pr = lid(x, c["s"], c["e"])
        pt = pr.get(lang, 0.0); best = max(pr, key=pr.get)
        rec = {"s": c["s"], "e": c["e"], "words": c["n"], "lang": best, "p": round(pr[best], 3), "p_target": round(pt, 3)}
        out["chunks"].append(rec)
        if pt < 0.5 and best != lang and pr[best] >= 0.5: out["spans"].append(rec)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("audio"); ap.add_argument("--lang", default="en"); ap.add_argument("--json")
    a = ap.parse_args(); r = foreign_spans(a.audio, a.lang)
    if a.json: open(a.json, "w").write(json.dumps(r, ensure_ascii=False, indent=1))
    print(json.dumps({"foreign": r["spans"], "chunks": len(r["chunks"]), "n_target_words": len(r["target_words"])}, ensure_ascii=False))
