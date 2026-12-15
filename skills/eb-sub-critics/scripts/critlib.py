"""critlib - shared measuring code of eb-sub-critics (c_text, c_split, c_hl). Maker != critic: nothing here imports
eb-subber code. The critics read subs.json / style.json / render.json (what the maker CLAIMS) and measure the overlay
pixels and the audio themselves.

Independent audio onset (critic's own method; see Proj.onsets): mel-band energy, only for words that follow a pause of
>= 150 ms; other words are "unclear" and not used for timing stats. (A spectral-flux onset picker was tried first and
rejected: on spectrograms it landed on stop-consonant bursts inside words, 200-400 ms late.)
"""
import json, os, subprocess, sys
import numpy as np

sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
import ebio  # noqa: E402

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SR, HOP = 16000, 80          # 5 ms


def names():
    return json.load(open(os.path.join(SKILL, "names.json"), encoding="utf-8"))


class Proj:
    def __init__(self, root, cache=None):
        self.P = ebio.Project(root)
        self.edl = self.P.load("20_plan/edl.json")
        self.fps = float(self.edl.get("fps") or 30)
        self.size = tuple(self.edl.get("size") or (1920, 1080))
        self.W = self.P.words()
        self.tl = self.P.timeline(write=False)
        self.src = {f["id"]: f for f in self.P.load("10_analysis/sources.json")["files"]}
        self.subs = self.P.load("30_elements/subs/subs.json")
        self.style = self.P.load("30_elements/subs/style.json", default={})
        self.render = self.P.load("30_elements/subs/render.json", default={})
        self.cache = cache or self.P.path("50_build/cache/eb-sub-critics")
        os.makedirs(self.cache, exist_ok=True)
        self.N = int(self.tl.get("frames") or round(self.tl["dur"] * self.fps))

    def a_clips(self):
        return [c for c in self.tl["clips"] if c.get("track", "A") == "A"]

    def timeline_audio(self):
        """RAW audio of the A track laid out on the timeline, 16 kHz mono (cached by timeline hash)."""
        key = ebio.hashlib.sha1(json.dumps([c for c in self.a_clips()], sort_keys=True).encode()).hexdigest()[:12]
        p = os.path.join(self.cache, "tl_audio_%s.npy" % key)
        if os.path.exists(p): return np.load(p)
        out = np.zeros(int(self.tl["dur"] * SR) + SR, dtype=np.float32)
        for c in self.a_clips():
            f = self.src[c["f"]]
            dur = c["tl_e"] - c["tl_s"]
            if not f.get("audio"): continue   # e2e 2026-11-22: raw without an audio stream (F83) = silence on the timeline
            b = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.4f" % c["raw"][0], "-t", "%.4f" % dur, "-i", self.P.path(f["path"]),
                                "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
            x = np.frombuffer(b, dtype=np.float32)
            i0 = int(round(c["tl_s"] * SR)); out[i0:i0 + len(x)] = x[:len(out) - i0]
        np.save(p, out)
        return out

    def raw_audio(self, f, t0, dur):
        b = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.4f" % max(0, t0), "-t", "%.4f" % dur, "-i", self.P.path(self.src[f]["path"]),
                            "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(b, dtype=np.float32)

    def onsets(self):
        """independent onset per used word (timeline s) -> {wid: t or None}. Measured on the RAW source around the word
        (so the first word of a clip still sees the pause before the in-point). Only words that FOLLOW A PAUSE get a
        time: mel-band energy (40 mels 80-5000 Hz, 5 ms hop) < floor+8 dB for >= 150 ms (stop-consonant closures inside
        a word last 50-120 ms), the pause ending within [whisper_start - 0.15, whisper_start + 0.45]; onset = first frame
        after it >= floor+15 dB, backtracked to the floor+8 dB crossing; floor = 5th percentile over +-1.5 s. Words in
        running speech -> None ('unclear'). A breath before the word (unvoiced, >= 12 dB weaker, then >= 50 ms
        silence) is skipped: onset = the word after it (e2e 'Thank'). Checked by eye on spectrograms (evidence_c_hl/spectro_sample.png)."""
        import librosa
        key = os.path.join(self.cache, "onsets_v3_%s.json" % ebio.hashlib.sha1(json.dumps(sorted(self.tl["words"].items())).encode()).hexdigest()[:12])
        if os.path.exists(key): return json.load(open(key))
        hop = HOP / SR
        res, byf = {}, {}
        for w in self.tl["words"]: byf.setdefault(self.W[w]["f"], []).append(w)
        for f, ws in byf.items():
            t0 = max(0.0, min(self.W[w]["s"] for w in ws) - 2.0); t1 = max(self.W[w]["e"] for w in ws) + 2.0
            y = self.raw_audio(f, t0, t1 - t0)
            M = librosa.feature.melspectrogram(y=y, sr=SR, n_fft=512, hop_length=HOP, n_mels=40, fmin=80, fmax=5000)
            env = 10 * np.log10(M.sum(axis=0) + 1e-10)
            mf = librosa.mel_frequencies(n_mels=42, fmin=80, fmax=5000)[1:-1]
            e_lo = 10 * np.log10(M[mf < 900].sum(axis=0) + 1e-10); e_hi = 10 * np.log10(M[mf >= 2000].sum(axis=0) + 1e-10)
            for w in ws:
                s, e = self.W[w]["s"] - t0, self.W[w]["e"] - t0
                i0 = max(0, int((s - 1.5) / hop)); i1 = min(len(env), int((e + 1.5) / hop))
                if i1 - i0 < 20: res[w] = None; continue
                floor = float(np.percentile(env[i0:i1], 5))
                lo, hi = max(0, int((s - 0.6) / hop)), min(len(env), int((s + 0.45) / hop))
                quiet = env[lo:hi] < floor + 8
                best = None; run = 0
                for k in range(hi - lo):
                    if quiet[k]: run += 1; continue
                    if run * hop >= 0.15 and (s - 0.15) <= (lo + k) * hop <= (s + 0.45):
                        jj = lo + k
                        while jj < hi and env[jj] < floor + 15: jj += 1
                        if jj < hi and (jj - (lo + k)) * hop < 0.15:
                            b = jj
                            while b > lo + k - 1 and env[b - 1] >= floor + 8: b -= 1
                            best = b * hop; break
                    run = 0
                if best is not None:
                    # e2e 2026-11-22 'Thank' (Q013): an INHALE before the word (5.02-5.28 s, 28 dB under the word, high band
                    # louder than the low band) followed by a >= 50 ms silence and then the voiced word (5.40) was taken as the
                    # onset (+328 ms 'late' highlight that was right). A breath = unvoiced (high band >= low band), weak (its
                    # peak >= 12 dB under what follows) and separated from the word by silence -> onset moves to the word.
                    k = int(best / hop); kend = k
                    while kend < len(env) and env[kend] >= floor + 8 and (kend - k) * hop < 0.6: kend += 1
                    if (kend - k) * hop < 0.6 and kend < len(env):
                        seg_pk = float(env[k:kend].max()) if kend > k else float(env[k])
                        unvoiced = float(np.median(e_hi[k:max(kend, k + 1)] - e_lo[k:max(kend, k + 1)])) >= 0
                        q, j2 = 0, kend
                        while j2 < min(len(env), kend + int(0.5 / hop)):
                            if env[j2] < floor + 8: q += 1; j2 += 1; continue
                            break
                        if unvoiced and q * hop >= 0.05 and j2 < len(env):
                            nxt_pk = float(env[j2:min(len(env), j2 + int(0.25 / hop))].max())
                            if nxt_pk - seg_pk >= 12: best = j2 * hop
                if best is None: res[w] = None
                else:
                    raw_on = best + t0
                    # e2e 2026-11-22: map through the CLIP, not the Whisper start - a word whose Whisper start lies before
                    # the clip in-point is clamped to the clip start on the timeline ('Thank': raw 5.02, clip from 5.20 ->
                    # every onset of it was 180 ms early on the timeline).
                    tw = self.tl["words"][w][0]
                    row = next((c for c in self.a_clips() if c["f"] == f and c["tl_s"] - 1e-3 <= tw <= c["tl_e"] + 1e-3), None)
                    eff = (row["raw"][0] + (tw - row["tl_s"])) if row else self.W[w]["s"]
                    res[w] = round(tw + (raw_on - eff), 3)
        json.dump(res, open(key, "w"))
        return res

    def spectro(self, items, path):
        """items: [(title, t_center, {label: t})] -> png with spectrograms + vertical marks (for the agent's eyes)."""
        import librosa, matplotlib
        matplotlib.use("Agg"); import matplotlib.pyplot as plt
        y = self.timeline_audio()
        fig, axs = plt.subplots(len(items), 1, figsize=(11, 1.9 * len(items)), squeeze=False)
        cols = ["cyan", "lime", "white", "orange"]
        for ax, (title, tc_, marks) in zip(axs[:, 0], items):
            t0, t1 = max(0, tc_ - 0.7), tc_ + 0.6
            seg = y[int(t0 * SR):int(t1 * SR)]
            S = librosa.amplitude_to_db(np.abs(librosa.stft(seg, n_fft=512, hop_length=80)), ref=np.max)
            ax.imshow(S[:120], origin="lower", aspect="auto", extent=[t0, t1, 0, 120 * SR / 512], cmap="magma", vmin=-70)
            for c, (lab, t) in zip(cols, marks.items()):
                if t is not None: ax.axvline(t, color=c, lw=1.6, ls="-" if c == "cyan" else "--"); ax.text(t, 3300 - 400 * cols.index(c), lab, color=c, fontsize=7)
            ax.set_title(title, fontsize=8)
        plt.tight_layout(); plt.savefig(path, dpi=70); plt.close(fig)

    # ---------------------------------------------------------------- overlay pixels
    def overlay_path(self):
        return self.P.path(self.render.get("file", "30_elements/subs/subs.mov"))

    def scan_overlay(self, scale=4, want_colour_boxes=None):
        """Stream the overlay band (1/scale). Per frame: alpha sum, alpha bbox rows, glyph-mask signature (text identity,
        colour-independent), and mean RGB of opaque pixels inside the given boxes {key: (x0,y0,x1,y1) full px}."""
        W, H = self.size
        band = self.render.get("band") or {"y0_px": int(H * 0.7), "y1_px": H}
        y0, y1 = band["y0_px"], band["y1_px"]
        w, h = W // scale, (y1 - y0) // scale
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-i", self.overlay_path(), "-vf",
               "crop=%d:%d:0:%d,scale=%d:%d:flags=area,format=rgba" % (W, (h * scale), y0, w, h), "-f", "rawvideo", "-"]
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        fs = w * h * 4; rows = []
        boxes = {}
        for k, (bx0, by0, bx1, by1) in (want_colour_boxes or {}).items():
            boxes[k] = (bx0 // scale, max(0, (by0 - y0) // scale), max(bx0 // scale + 1, bx1 // scale), max((by0 - y0) // scale + 1, (by1 - y0) // scale))
        n = 0
        while True:
            b = pr.stdout.read(fs)
            if len(b) < fs: break
            fr = np.frombuffer(b, np.uint8).reshape(h, w, 4)
            a = fr[:, :, 3]
            tot = int(a.sum())
            rec = {"n": n, "alpha": tot}
            if tot:
                ys = np.nonzero(a.max(axis=1) > 128)[0]
                rec["top"] = int(ys[0]) * scale + y0 if len(ys) else None
                rec["bot"] = int(ys[-1]) * scale + y0 if len(ys) else None
                m = (a > 128)
                rec["sig"] = ebio.hashlib.md5(np.packbits(m[::2, ::2]).tobytes()).hexdigest()[:10]
                rec["cov"] = float(m.mean())
                col = {}
                for k, (a0, b0, a1, b1) in boxes.items():
                    sub = fr[b0:b1, a0:a1]
                    mm = sub[:, :, 3] > 230
                    # glyph core = opaque AND bright-ish (exclude the dark outline)
                    rgb = sub[:, :, :3][mm].astype(np.float32)
                    if len(rgb):
                        lum = rgb.mean(axis=1); core = rgb[lum >= np.percentile(lum, 60)]
                        col[k] = core.mean(axis=0).tolist() if len(core) else None
                    else: col[k] = None
                rec["col"] = col
            rows.append(rec); n += 1
        pr.wait()
        return rows


def segments(rows):
    """runs of frames with the same glyph signature (text on screen): [(f0, f1, sig)]"""
    out = []
    for r in rows:
        s = r.get("sig")
        if s is None:
            continue
        if out and out[-1][2] == s and out[-1][1] == r["n"]: out[-1][1] = r["n"] + 1
        else: out.append([r["n"], r["n"] + 1, s])
    return [tuple(x) for x in out]


def hexrgb(h):
    h = h.lstrip("#"); return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def tc(t):
    return "%d:%05.2f" % (int(t // 60), t % 60)
