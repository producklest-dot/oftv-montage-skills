#!/usr/bin/env python3
"""Step 5 - check word timing of words.json against the RAW audio (two independent methods).

usage: verify_timing.py <project> [--n 12] [--seed 7] [--any]   (--any: words inside running speech too; then only
       method C is meaningful, the energy edges between touching words are not)

Picks N random English words (conf >= 0.5, >= 0.15 s long, isolated: >= 0.12 s gap to both neighbours so the edges are
measurable) and for each:
  A. energy edges: 10 ms RMS envelope of the raw 16 kHz audio; onset = first 10 ms frame within [s-0.30, s+0.30] that rises
     above (noise floor + 12 dB) where the floor = 20th percentile of the +-1 s window; offset = last such frame in
     [e-0.30, e+0.30]. Error = stated - measured (ms). Positive start error = stated start is late (would clip the attack).
  C. independent aligner: faster-whisper small word timestamps on a +-2 s window around the word; error = stated - theirs.
  B. cut-and-listen: cut exactly [s, e] from raw audio, re-transcribe with a DIFFERENT model (faster-whisper small, CPU,
     English) and check the word comes back (fuzzy ratio >= 0.6). Tells whether the stated window really holds the word.
Writes 50_build/cache/analyst/timing_check.json and prints a summary (median/max abs error, recovered count).
"""
import difflib, os, random, sys
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
import soundfile as sf
from common import project, sources, wav16, cache, jsave

SR = 16000


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else default


def edges(audio, s, e):
    hop = 160
    a0 = max(0, int((s - 1.0) * SR)); a1 = min(len(audio), int((e + 1.0) * SR))
    seg = audio[a0:a1]
    n = len(seg) // hop
    rms = np.sqrt(np.mean(seg[:n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    t = a0 / SR + np.arange(n) * hop / SR
    inw = [i for i in range(n) if s <= t[i] <= e]
    peak = max(db[i] for i in inw) if inw else db.max()
    thr = max(np.percentile(db, 20) + 6, peak - 18)      # word's own level: within 18 dB of its peak, above the floor
    on = [i for i in range(n) if s - 0.30 <= t[i] <= s + 0.30 and db[i] > thr]
    off = [i for i in range(n) if e - 0.30 <= t[i] <= e + 0.30 and db[i] > thr]
    return (float(t[on[0]]) if on else None, float(t[off[-1]] + hop / SR) if off else None)


def main():
    P = project(sys.argv)
    W = P.load("10_analysis/words.json")["words"]
    n, seed = int(arg("--n", 12)), int(arg("--seed", 7))
    cand = []
    for i, w in enumerate(W):
        if w["lang"] != "en" or w["conf"] < 0.5 or w["e"] - w["s"] < 0.15 or len(w["t"]) < 3: continue
        pw = W[i - 1] if i and W[i - 1]["f"] == w["f"] else None
        nw = W[i + 1] if i + 1 < len(W) and W[i + 1]["f"] == w["f"] else None
        if "--any" in sys.argv or ((pw is None or w["s"] - pw["e"] >= 0.08) and (nw is None or nw["s"] - w["e"] >= 0.08)):
            cand.append(w)
    random.Random(seed).shuffle(cand)
    pick = cand[:n]
    from faster_whisper import WhisperModel
    fw = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    srcs = {f["id"]: f for f in sources(P)}
    rows = []
    for w in pick:
        audio, _ = sf.read(wav16(P, srcs[w["f"]]), dtype="float32")
        on, off = edges(audio, w["s"], w["e"])
        cut = audio[int(w["s"] * SR):int(w["e"] * SR)]
        segs, _ = fw.transcribe(np.concatenate([np.zeros(int(0.3 * SR), np.float32), cut, np.zeros(int(0.3 * SR), np.float32)]),
                                language="en", beam_size=5, vad_filter=False, condition_on_previous_text=False)
        heard = " ".join(s.text.strip() for s in segs).strip()
        hw = [x.strip(".,!?\"' ").lower() for x in heard.split()]
        ratio = max([difflib.SequenceMatcher(None, w["t"].lower(), x).ratio() for x in hw] or [0])
        # C: independent word timestamps (faster-whisper small, its own alignment) on a +-2 s window
        a0 = max(0.0, w["s"] - 2.0)
        win = audio[int(a0 * SR):int((w["e"] + 2.0) * SR)]
        segs2, _ = fw.transcribe(win, language="en", beam_size=5, vad_filter=False, word_timestamps=True, condition_on_previous_text=False)
        best = None
        for sg in segs2:
            for x in sg.words or []:
                r = difflib.SequenceMatcher(None, w["t"].lower(), x.word.strip(".,!?\"' ").lower()).ratio()
                d = abs(a0 + x.start - w["s"])
                if r >= 0.6 and (best is None or d < best[0]): best = (d, a0 + x.start, a0 + x.end)
        fw_s = round(best[1], 3) if best else None; fw_e = round(best[2], 3) if best else None
        rows.append({"id": w["id"], "f": w["f"], "t": w["t"], "s": w["s"], "e": w["e"],
                     "energy_on": None if on is None else round(on, 3), "energy_off": None if off is None else round(off, 3),
                     "err_start_ms": None if on is None else round((w["s"] - on) * 1000), "err_end_ms": None if off is None else round((w["e"] - off) * 1000),
                     "recut_heard": heard, "recovered": ratio >= 0.6, "fw_start": fw_s, "fw_end": fw_e,
                     "fw_err_start_ms": None if fw_s is None else round((w["s"] - fw_s) * 1000), "fw_err_end_ms": None if fw_e is None else round((w["e"] - fw_e) * 1000)})
        print("%s %s %-12s stated %.3f-%.3f | energy err %s/%s ms | fw err %s/%s ms | recut heard: %r %s" % (
            w["id"], w["f"], w["t"], w["s"], w["e"], rows[-1]["err_start_ms"], rows[-1]["err_end_ms"], rows[-1]["fw_err_start_ms"], rows[-1]["fw_err_end_ms"],
            heard, "OK" if rows[-1]["recovered"] else "MISS"), flush=True)
    es = [abs(r["err_start_ms"]) for r in rows if r["err_start_ms"] is not None]
    ee = [abs(r["err_end_ms"]) for r in rows if r["err_end_ms"] is not None]
    fs = [abs(r["fw_err_start_ms"]) for r in rows if r["fw_err_start_ms"] is not None]
    fe = [abs(r["fw_err_end_ms"]) for r in rows if r["fw_err_end_ms"] is not None]
    summ = {"n": len(rows), "candidates": len(cand), "seed": seed,
            "vs_fasterwhisper_start_abs_ms": {"median": float(np.median(fs)) if fs else None, "max": max(fs) if fs else None, "n": len(fs)},
            "vs_fasterwhisper_end_abs_ms": {"median": float(np.median(fe)) if fe else None, "max": max(fe) if fe else None, "n": len(fe)},
            "start_abs_ms": {"median": float(np.median(es)) if es else None, "max": max(es) if es else None},
            "end_abs_ms": {"median": float(np.median(ee)) if ee else None, "max": max(ee) if ee else None},
            "recovered": sum(r["recovered"] for r in rows)}
    jsave(cache(P, "timing_check%s.json" % ("_any" if "--any" in sys.argv else "")), {"summary": summ, "rows": rows})
    print("SUMMARY", summ)


if __name__ == "__main__":
    main()
