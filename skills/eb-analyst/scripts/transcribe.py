#!/usr/bin/env python3
"""Step 1 - word-level ASR of every raw clip (raw time), with per-segment language id.

usage: transcribe.py <project> [--model large-v3-turbo|large-v3] [--only F01,F02] [--prompt "names, places"] [--force] [--reclean]

Per clip -> 50_build/cache/analyst/asr/F##.json:
  {"f","model","vad":[[s,e]..],"segments":[{"s","e","text","lang","p_en","src":"main|foreign|gap","words":[{"s","e","t","p"}]}],
   "dropped":[{"s","e","text","why"}]}
How:
  1. 16 kHz mono wav from the RAW file (never from a proxy - AAC priming would shift times).
  2. Silero VAD (bundled with faster-whisper) -> speech regions. No speech -> no ASR (kills hallucinations on silent b-roll).
  3. mlx-whisper (Apple GPU), language forced to English, word timestamps, no conditioning on previous text.
  4. Every segment gets a language id on its own audio. p(en) < 0.5 -> also decoded in the detected language; the decode with
     the higher average log-probability wins (accented English keeps English; real Russian/Hebrew -> src=foreign).
  5. Segments with < 25% overlap with VAD speech -> dropped as hallucination (kept in "dropped" for audit).
  6. VAD speech not covered by any word (>= 0.6 s) -> language id + transcription of that gap, src=gap.
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
import types
import numpy as np
import soundfile as sf

# numba (used only for word-timestamp DTW in mlx_whisper) pulls the 130 MB llvmlite dylib and JIT-compiles on every run;
# on the shared sparsebundle under load that stalled for 40+ min (0 % CPU, page faults). Replace it with plain Python.
_nb = types.ModuleType("numba")
_nb.jit = lambda *a, **k: a[0] if (a and callable(a[0])) else (lambda f: f)
sys.modules.setdefault("numba", _nb)


def _dtw_py(x):
    """Same DTW as mlx_whisper.timing.dtw_cpu + backtrace, in pure Python lists (N tokens x M frames, small)."""
    x = np.asarray(x, dtype=np.float64)
    N, M = x.shape
    INF = float("inf")
    cost = [[INF] * (M + 1) for _ in range(N + 1)]
    trace = [[-1] * (M + 1) for _ in range(N + 1)]
    cost[0][0] = 0.0
    xl = x.tolist()
    for j in range(1, M + 1):
        for i in range(1, N + 1):
            c0, c1, c2 = cost[i - 1][j - 1], cost[i - 1][j], cost[i][j - 1]
            if c0 < c1 and c0 < c2: c, t = c0, 0
            elif c1 < c0 and c1 < c2: c, t = c1, 1
            else: c, t = c2, 2
            cost[i][j] = xl[i - 1][j - 1] + c
            trace[i][j] = t
    for j in range(M + 1): trace[0][j] = 2
    for i in range(N + 1): trace[i][0] = 1
    i, j, res = N, M, []
    while i > 0 or j > 0:
        res.append((i - 1, j - 1))
        t = trace[i][j]
        if t == 0: i -= 1; j -= 1
        elif t == 1: i -= 1
        else: j -= 1
    return np.array(res[::-1]).T
from common import project, sources, wav16, cache, jload, jsave

REPOS = {"large-v3-turbo": "mlx-community/whisper-large-v3-turbo", "large-v3": "mlx-community/whisper-large-v3-mlx"}
SR = 16000


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else default


def vad_regions(audio):
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    ts = get_speech_timestamps(audio, VadOptions(threshold=0.4, min_speech_duration_ms=200, min_silence_duration_ms=300, speech_pad_ms=100))
    return [[round(t["start"] / SR, 3), round(t["end"] / SR, 3)] for t in ts]


def overlap(a, b, regs):
    return sum(max(0.0, min(b, e) - max(a, s)) for s, e in regs)


class ASR:
    def __init__(self, model):
        import mlx.core as mx
        import mlx_whisper
        from mlx_whisper.transcribe import ModelHolder
        import mlx_whisper.timing as _tm
        _tm.dtw = _dtw_py
        self.mlx_whisper, self.repo = mlx_whisper, REPOS.get(model, model)
        self.model = ModelHolder.get_model(self.repo, mx.float16)

    def langid(self, audio):
        from mlx_whisper.audio import log_mel_spectrogram, pad_or_trim
        from mlx_whisper.decoding import detect_language
        import mlx.core as mx
        mel = log_mel_spectrogram(pad_or_trim(mx.array(audio.astype(np.float32))), n_mels=self.model.dims.n_mels)
        _, probs = detect_language(self.model, mel)
        top = max(probs, key=probs.get)
        return top, float(probs[top]), float(probs.get("en", 0.0))

    def run(self, audio, language, prompt=None, offset=0.0):
        r = self.mlx_whisper.transcribe(audio.astype(np.float32), path_or_hf_repo=self.repo, language=language, word_timestamps=True,
                                        condition_on_previous_text=False, hallucination_silence_threshold=2.0,
                                        initial_prompt=prompt, verbose=None, temperature=(0.0, 0.2, 0.4, 0.6))
        out = []
        for s in r.get("segments") or []:
            ws = [{"s": round(w["start"] + offset, 3), "e": round(w["end"] + offset, 3), "t": w["word"].strip(), "p": round(float(w.get("probability", 0)), 3)}
                  for w in s.get("words") or [] if w["word"].strip()]
            if ws:
                out.append({"s": ws[0]["s"], "e": ws[-1]["e"], "text": s["text"].strip(), "words": ws,
                            "lp": round(float(s.get("avg_logprob", -9.0)), 3)})
        return out


HALLU = {"thank you", "thank you.", "thanks for watching", "thanks for watching!", "you", "bye", "bye.", "thank you very much"}


def clean(res, pad=0.25):
    """Hallucination guards, applied after ASR (also re-runnable on cached files with --reclean):
    - a segment with < 50 % of its words inside VAD speech (+-pad) is dropped as a whole (words are never removed one by
      one - Silero misses soft words, trimming single words punched holes in real sentences);
    - a segment whose words loop (>= 6 words and unique/total < 0.35, or one token repeated > 4 times in a row) is dropped;
    - a classic Whisper filler hallucination ("Thank you.", "Bye.") with mean word probability < 0.5 is dropped.
    Foreign vs accented English is decided in do_clip by comparing decode log-probabilities, not by lang-id alone."""
    vad = res["vad"]
    keep = []
    for sg in res["segments"]:
        ws = sg["words"]
        inside = [w for w in ws if any(s - pad <= (w["s"] + w["e"]) / 2 <= e + pad for s, e in vad)]
        toks = [w["t"].lower().strip(".,!?") for w in ws]
        run = mx = 1
        for x, y in zip(toks, toks[1:]):
            run = run + 1 if x == y else 1; mx = max(mx, run)
        pm = sum(w["p"] for w in ws) / max(1, len(ws))
        why = None
        if not ws or len(inside) < 0.5 * len(ws): why = "mostly outside VAD speech (%d/%d words inside)" % (len(inside), len(ws))
        elif (len(toks) >= 6 and len(set(toks)) / len(toks) < 0.35) or mx > 4: why = "repetition loop"
        elif sg["text"].strip().lower() in HALLU and pm < 0.5: why = "typical Whisper filler hallucination (p %.2f)" % pm
        if why:
            res["dropped"].append({"s": sg["s"], "e": sg["e"], "text": sg["text"][:200], "why": why}); continue
        keep.append(sg)
    res["segments"] = keep
    return res


def do_clip(asr, f, wav, prompt):
    audio, sr = sf.read(wav, dtype="float32")
    assert sr == SR
    dur = len(audio) / SR
    vad = vad_regions(audio)
    res = {"f": f["id"], "model": asr.repo, "dur": round(dur, 3), "vad": vad, "segments": [], "dropped": []}
    if sum(e - s for s, e in vad) < 0.3:
        return res
    for seg in asr.run(audio, "en", prompt):
        a, b = seg["s"], seg["e"]
        if overlap(a, b, vad) < 0.25 * max(0.05, b - a):
            res["dropped"].append({"s": a, "e": b, "text": seg["text"], "why": "no VAD speech under it (hallucination)"})
            continue
        clip = audio[int(max(0, a - 0.1) * SR):int(min(dur, b + 0.1) * SR)]
        top, ptop, pen = asr.langid(clip)
        seg.update(lang="en", p_en=round(pen, 3), lang_top=top, src="main")
        if pen < 0.5 and top != "en":
            # accented English often gets p(en) < 0.5. Decide by decoding both ways: the language whose decode has the
            # higher average log-probability wins (a forced decode in the wrong language is a translation and scores lower).
            redo = asr.run(clip, top, None, offset=max(0, a - 0.1))
            lp_f = (sum(r["lp"] * len(r["words"]) for r in redo) / max(1, sum(len(r["words"]) for r in redo))) if redo else -9.0
            if redo and lp_f > seg["lp"] + 0.05:
                res["dropped"].append({"s": a, "e": b, "text": seg["text"], "why": "english-forced text of %s speech (p_%s=%.2f, logprob %s %.2f > en %.2f)" % (top, top, ptop, top, lp_f, seg["lp"])})
                for r2 in redo:
                    r2.update(lang=top, p_en=round(pen, 3), lang_top=top, p_lang=round(ptop, 3), src="foreign", lp_en=seg["lp"])
                    res["segments"].append(r2)
                continue
            seg["lp_other"] = round(lp_f, 3); seg["lang_check"] = "accented? p_en %.2f, but en decode wins (%.2f vs %s %.2f)" % (pen, seg["lp"], top, lp_f)
        res["segments"].append(seg)
    # VAD speech that no word covers -> gap pass
    covered = [(w["s"], w["e"]) for sg in res["segments"] for w in sg["words"]]
    for s, e in vad:
        if e - s < 0.6 or overlap(s, e, covered) > 0.25 * (e - s):
            continue
        clip = audio[int(s * SR):int(e * SR)]
        top, ptop, pen = asr.langid(clip)
        lang = "en"
        cand = asr.run(clip, "en", prompt, offset=s)
        if pen < 0.5 and top != "en":
            other = asr.run(clip, top, None, offset=s)
            lpe = sum(r["lp"] for r in cand) / len(cand) if cand else -9.0
            lpo = sum(r["lp"] for r in other) / len(other) if other else -9.0
            if lpo > lpe + 0.05: lang, cand = top, other
        for r2 in cand:
            r2.update(lang=lang, p_en=round(pen, 3), lang_top=top, p_lang=round(ptop, 3), src="gap" if lang == "en" else "foreign")
            res["segments"].append(r2)
    res["segments"].sort(key=lambda x: x["s"])
    return clean(res)


def main():
    P = project(sys.argv)
    only = set(arg("--only", "").split(",")) - {""}
    prompt = arg("--prompt") or P.load("project.json").get("asr_prompt")
    if "--reclean" in sys.argv:          # re-apply the guards to cached ASR files, no model needed
        for f in sources(P):
            p = cache(P, "asr", f["id"] + ".json"); r = jload(p)
            if r: jsave(p, clean(r))
        print("recleaned"); return
    asr = ASR(arg("--model", "large-v3-turbo"))
    t0, n = time.time(), 0
    for f in sources(P):
        if only and f["id"] not in only:
            continue
        out = cache(P, "asr", f["id"] + ".json")
        if os.path.exists(out) and "--force" not in sys.argv:
            continue
        t = time.time()
        if not (f.get("audio") or {}).get("sr"):
            jsave(out, {"f": f["id"], "model": None, "dur": f["dur"], "vad": [], "segments": [], "dropped": [], "note": "no audio stream in raw"})
            print("%s no audio stream" % f["id"], flush=True); continue
        res = do_clip(asr, f, wav16(P, f), prompt)
        jsave(out, res)
        n += 1
        nw = sum(len(s["words"]) for s in res["segments"])
        langs = sorted({s["lang"] for s in res["segments"]})
        print("%s dur %6.1fs vad %5.1fs words %4d langs %s dropped %d  (%.1fs)" % (
            f["id"], res["dur"], sum(e - s for s, e in res["vad"]), nw, langs, len(res["dropped"]), time.time() - t), flush=True)
    print("done %d clips in %.0fs" % (n, time.time() - t0))


if __name__ == "__main__":
    main()
