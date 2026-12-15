#!/usr/bin/env python3
"""Vocal/voice separation wrapper (audio-separator, BS-Roformer ep317 vocals SDR 12.97; local models only).
usage: sep.py in.wav outdir  -> outdir/<stem>_(Vocals).wav and _(Instrumental).wav ; prints the two paths as JSON.
Used for (a) music vocals check, (b) voice-from-ambience split when foreign speech / loud background (r17)."""
import sys, os, json, subprocess, glob
SEP = os.path.expanduser("~/Apps/_venvs/separator/bin/audio-separator")
MODELS = os.path.expanduser("~/Apps/_resources/models/separator")
MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
def separate(inp, outdir):
    os.makedirs(outdir, exist_ok=True)
    base = os.path.splitext(os.path.basename(inp))[0]
    voc = glob.glob(os.path.join(outdir, base + "_(Vocals)*.wav")); ins = glob.glob(os.path.join(outdir, base + "_(Instrumental)*.wav"))
    if voc and ins: return voc[0], ins[0]
    r = subprocess.run(["nice", "-n", "10", SEP, inp, "-m", MODEL, "--model_file_dir", MODELS, "--output_dir", outdir,
                        "--output_format", "WAV", "--log_level", "warning"], capture_output=True, text=True)
    voc = glob.glob(os.path.join(outdir, base + "_(Vocals)*.wav")); ins = glob.glob(os.path.join(outdir, base + "_(Instrumental)*.wav"))
    if not (voc and ins): raise SystemExit("separation failed: " + r.stderr[-1500:])
    return voc[0], ins[0]
if __name__ == "__main__":
    print(json.dumps(dict(zip(["vocals", "instrumental"], separate(sys.argv[1], sys.argv[2])))))
