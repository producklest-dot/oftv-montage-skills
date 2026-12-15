#!/usr/bin/env python3
"""SFX library at ~/Editor/library/sfx/ with index.json (family, type, licence, source, hiss measurements).

usage:
  sfx_lib.py synth                      # (re)generate the synthetic 'soft' family with numpy (no licence question)
  sfx_lib.py add-kenney <unzipped pack dir> --pack interface-sounds --pick "drop_002.ogg:pop,click_003.ogg:click"
  sfx_lib.py check [--file x.wav]       # hiss / 'spray can' gate on every item (or one file) -> usable true/false
  sfx_lib.py list [--family soft] [--type pop]
Hiss gate (k_sfx_1), see hiss_verdict(): whoosh-like (or unknown-type) sounds are rejected when more than HF_WHOOSH of
their energy is above 6 kHz; any sound is rejected when it is broadband noise high up (hf share > HF_NOISE, 4-16 kHz
flatness > FLAT_NOISE) for longer than LONG_S. Calibration in the constants' comment and SKILL.md.
"""
import os, sys, json, argparse, datetime, shutil
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd
from snd import SR

LIB = os.path.join(snd.EDITOR, "library", "sfx")
INDEX = os.path.join(LIB, "index.json")
# calibrated 2026-11-21 (SKILL.md "hiss gate calibration"): the whoosh DUCK called 'шипіння/балончик' in Sakura v28 at 2:17
# (old library sfx_whoosh_rd2_sfx100v2_air_01, matched by cross-correlation) has hf_share 0.59; all 26 clean old whooshes
# <= 0.08 except one at 0.20; the sword/air family 0.46-0.91. Noise-like paper/scroll/shutter: hf 0.3-0.6 with 4-16k flatness 0.3-0.5.
HF_WHOOSH, HF_NOISE, FLAT_NOISE, LONG_S = 0.15, 0.35, 0.25, 0.12
TYPES = ["whoosh-soft", "pop", "click", "tick", "riser", "impact", "chime", "paper", "camera", "ui", "foley", "swoosh-low"]


def load():
    if os.path.exists(INDEX): return json.load(open(INDEX, encoding="utf-8"))
    return {"schema": "sfx_library/1", "made_by": "eb-sound", "families": {}, "items": []}


def save(ix):
    ix["saved"] = datetime.datetime.now().isoformat(timespec="seconds"); os.makedirs(LIB, exist_ok=True)
    json.dump(ix, open(INDEX + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(INDEX + ".tmp", INDEX)


def put(ix, item):
    ix["items"] = [i for i in ix["items"] if i["id"] != item["id"]] + [item]


# ------------------------------------------------------------------ synthesis (deterministic, seed per sound)
def env_adsr(n, a, d_tau, sr=SR):
    t = np.arange(n) / sr; e = np.minimum(1, t / max(a, 1e-4)) * np.exp(-np.maximum(0, t - a) / d_tau); return e


def lowpass_noise(n, f_lo, f_hi, seed, sr=SR, order=4):
    from scipy.signal import butter, sosfilt
    rng = np.random.default_rng(seed); w = rng.standard_normal(n)
    return sosfilt(butter(order, [f_lo, f_hi], "bandpass", fs=sr, output="sos"), w)


def swept_noise(dur, f0, f1, q_oct, seed, sr=SR):
    """Band-pass noise whose centre glides f0->f1 (time-varying filter in 20 ms blocks with overlap-add)."""
    from scipy.signal import butter, sosfilt
    n = int(dur * sr); rng = np.random.default_rng(seed); w = rng.standard_normal(n + sr)
    out = np.zeros(n); B = int(0.02 * sr); win = np.hanning(2 * B)
    for i, s in enumerate(range(0, n, B)):
        fc = f0 * (f1 / f0) ** (s / n)
        lo, hi = fc / 2 ** (q_oct / 2), min(fc * 2 ** (q_oct / 2), sr / 2 * 0.95)
        seg = sosfilt(butter(2, [lo, hi], "bandpass", fs=sr, output="sos"), w[s:s + 2 * B + 4096])[4096:4096 + 2 * B]
        e = min(2 * B, n - s); out[s:s + e] += (seg[:e] * win[:e])
    return out


def norm(x, peak_db=-6.0):
    return (x / (np.max(np.abs(x)) + 1e-12) * 10 ** (peak_db / 20)).astype(np.float32)


def synth_all():
    sr = SR; S = {}
    # soft whoosh: band-passed noise gliding 250->1400 Hz, bell-shaped envelope, NO content above ~3 kHz
    for k, (dur, f0, f1) in enumerate([(0.55, 250, 1400), (0.7, 1400, 300), (0.45, 400, 1800)]):
        x = swept_noise(dur, f0, f1, 1.0, 100 + k); n = len(x); t = np.arange(n) / n
        x *= np.sin(np.pi * t) ** 1.6
        from scipy.signal import butter, sosfilt
        x = sosfilt(butter(4, 2500, "lowpass", fs=sr, output="sos"), x)
        S["soft_whoosh_%d" % (k + 1)] = ("whoosh-soft", norm(x, -6), "band-passed noise glide %d->%d Hz, low-passed 2.5 kHz" % (f0, f1))
    # low swoosh for section transitions (air, darker)
    x = swept_noise(0.9, 120, 600, 1.2, 7); n = len(x); x *= np.sin(np.pi * np.arange(n) / n) ** 2
    S["soft_swoosh_low"] = ("swoosh-low", norm(x, -6), "noise glide 120->600 Hz")
    # pop: sine with fast pitch drop + tiny click transient
    for k, (f0, f1, tau) in enumerate([(900, 260, 0.045), (650, 200, 0.06)]):
        n = int(0.18 * sr); t = np.arange(n) / sr; f = f1 + (f0 - f1) * np.exp(-t / 0.012)
        x = np.sin(2 * np.pi * np.cumsum(f) / sr) * env_adsr(n, 0.002, tau)
        S["soft_pop_%d" % (k + 1)] = ("pop", norm(x, -6), "sine %d->%d Hz drop, decay %.0f ms" % (f0, f1, tau * 1000))
    # click / tick: short damped resonances (woody), no noise burst
    for k, (fr, tau) in enumerate([(2200, 0.006), (1500, 0.009), (3200, 0.004)]):
        n = int(0.06 * sr); t = np.arange(n) / sr
        x = (np.sin(2 * np.pi * fr * t) + 0.5 * np.sin(2 * np.pi * fr * 1.51 * t)) * env_adsr(n, 0.0005, tau)
        S["soft_%s_%d" % ("click" if k < 2 else "tick", k + 1)] = ("click" if k < 2 else "tick", norm(x, -8), "damped resonance %d Hz" % fr)
    # chime / shimmer for text appear: bell partials
    n = int(1.2 * sr); t = np.arange(n) / sr
    x = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t / d) for f, a, d in [(1046.5, 1, .45), (1568, .5, .35), (2093, .35, .25), (2637, .2, .2)])
    S["soft_chime"] = ("chime", norm(x * env_adsr(n, 0.004, 10), -8), "bell partials C6 major, 1.2 s")
    # riser: sine glissando + low noise bed, swells
    n = int(1.5 * sr); t = np.arange(n) / sr; f = 180 * (4 ** (t / t[-1]))
    x = np.sin(2 * np.pi * np.cumsum(f) / sr) * (t / t[-1]) ** 2 + 0.3 * lowpass_noise(n, 150, 900, 9) / 3 * (t / t[-1]) ** 3
    S["soft_riser"] = ("riser", norm(x, -8), "sine 180->720 Hz glide + low noise, 1.5 s")
    # soft impact: low thump
    n = int(0.6 * sr); t = np.arange(n) / sr; f = 45 + 60 * np.exp(-t / 0.03)
    x = np.sin(2 * np.pi * np.cumsum(f) / sr) * env_adsr(n, 0.003, 0.18) + 0.15 * lowpass_noise(n, 80, 400, 11) * env_adsr(n, 0.001, 0.03)
    S["soft_impact"] = ("impact", norm(x, -6), "sine thump 105->45 Hz")
    return S


def cmd_synth(a):
    ix = load(); d = os.path.join(LIB, "synth_soft"); os.makedirs(d, exist_ok=True)
    ix["families"]["soft"] = {"desc": "synthetic, warm, no hiss: band-limited air whooshes (<2.5 kHz), sine pops, woody clicks, bell chime",
                              "licence": "own work, generated by eb-sound/scripts/sfx_lib.py (no third-party rights)", "synthetic": True}
    for name, (typ, x, how) in synth_all().items():
        p = os.path.join(d, name + ".wav"); snd.write(p, x, SR)
        put(ix, {"id": name, "file": "library/sfx/synth_soft/%s.wav" % name, "family": "soft", "type": typ, "synthetic": True, "how": how,
                 "licence": "own work (synthetic)", "source": "eb-sound sfx_lib.py synth", "dur": round(len(x) / SR, 3)})
    save(ix); cmd_check(a)


def cmd_add_kenney(a):
    ix = load(); dst = os.path.join(LIB, "kenney_" + a.pack.replace("-", "_")); os.makedirs(dst, exist_ok=True)
    lic = open(os.path.join(a.dir, "License.txt"), encoding="utf-8", errors="replace").read()
    if "CC0" not in lic: raise SystemExit("REFUSED: License.txt does not say CC0")
    shutil.copy(os.path.join(a.dir, "License.txt"), os.path.join(dst, "License.txt"))
    fam = "kenney_" + a.pack.replace("-", "_")
    ix["families"][fam] = {"desc": "Kenney %s pack" % a.pack, "licence": "CC0 1.0 (License.txt copied next to the files; credit optional)",
                           "source": "https://kenney.nl/assets/" + a.pack, "synthetic": False}
    for pair in a.pick.split(","):
        fn, typ = pair.split(":")
        src = None
        for root, _, files in os.walk(a.dir):
            if fn in files: src = os.path.join(root, fn)
        if not src: print("missing", fn); continue
        shutil.copy(src, os.path.join(dst, fn))
        x, sr = snd.read(src)
        put(ix, {"id": "%s_%s" % (fam, os.path.splitext(fn)[0]), "file": "library/sfx/%s/%s" % (os.path.basename(dst), fn), "family": fam, "type": typ,
                 "synthetic": False, "licence": "CC0 1.0", "licence_url": "http://creativecommons.org/publicdomain/zero/1.0/",
                 "source": "https://kenney.nl/assets/" + a.pack, "dur": round(len(x) / sr, 3)})
    save(ix); cmd_check(a)


WHOOSH_TYPES = {"whoosh-soft", "swoosh-low", "riser", "whoosh", "swish", "transition"}


def hiss_verdict(h, typ=None):
    """False = reject. (1) whoosh-like sound with > HF_WHOOSH of its energy above 6 kHz (the 'spray can');
    (2) any sound that is broadband noise high up (hf share > HF_NOISE and 4-16 kHz flatness > FLAT_NOISE) lasting > LONG_S."""
    if (typ in WHOOSH_TYPES or typ is None) and h["hf_share"] > HF_WHOOSH: return False   # unknown type -> strict rule
    if h["hf_share"] > HF_NOISE and h.get("hf_flatness", 0) > FLAT_NOISE and h.get("loud_s", 1) > LONG_S: return False
    return True


def cmd_check(a):
    if getattr(a, "file", None):
        x, sr = snd.read(a.file); h = snd.hiss_metrics(x, sr); h["pass"] = hiss_verdict(h, getattr(a, "type", None)); print(json.dumps(h)); return h
    ix = load()
    for it in ix["items"]:
        x, sr = snd.read(os.path.join(snd.EDITOR, it["file"]))
        h = snd.hiss_metrics(x, sr); it["hiss"] = h; it["usable"] = hiss_verdict(h, it["type"])
        it["peak_db"] = round(float(20 * np.log10(np.max(np.abs(x)) + 1e-9)), 1)
        print("%-40s %-12s flat %.3f hf %.3f cent %5d -> %s" % (it["id"], it["type"], h["flatness"], h["hf_share"], h["centroid_hz"], "ok" if it["usable"] else "REJECT (hiss)"))
    save(ix)


def cmd_list(a):
    for it in load()["items"]:
        if a.family and it["family"] != a.family: continue
        if a.type and it["type"] != a.type: continue
        print(it["id"], it["family"], it["type"], it.get("usable"), it["file"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd")
    sp.add_parser("synth")
    s = sp.add_parser("add-kenney"); s.add_argument("dir"); s.add_argument("--pack", required=True); s.add_argument("--pick", required=True)
    s = sp.add_parser("check"); s.add_argument("--file"); s.add_argument("--type")
    s = sp.add_parser("list"); s.add_argument("--family"); s.add_argument("--type")
    a = ap.parse_args()
    {"synth": cmd_synth, "add-kenney": cmd_add_kenney, "check": cmd_check, "list": cmd_list}.get(a.cmd, lambda a: ap.print_help())(a)
