#!/usr/bin/env python3
"""Voice master chain for a finished OFTV edit or a voice stem.
usage: sound_master.py in.(mp4|wav) [-o out] [--dfn] [--deess 0.4] [--target -14] [--tp -6]
Chain: [DeepFilterNet3 atten 12 dB] -> HPF 80 -> -2.5dB@250 -> +2dB@3.5k -> deesser -> soft comp 3:1 ->
pre-limiter + measured makeup gain to target (2 passes, transparent) -> video stream copied. No dynaudnorm, no gate (DUCK rules)."""
import sys, json, subprocess, argparse, os, tempfile, re
ap=argparse.ArgumentParser(); ap.add_argument("inp"); ap.add_argument("-o"); ap.add_argument("--dfn",action="store_true"); ap.add_argument("--level-only",action="store_true",help="finished mix: gain+limiter only, no EQ/comp (keeps DNSMOS)")
ap.add_argument("--deess",type=float,default=0.4); ap.add_argument("--target",type=float,default=-14); ap.add_argument("--tp",type=float,default=-6.0)
a=ap.parse_args(); base,ext=os.path.splitext(a.inp); out=a.o or base+"_SOUND"+ext
tmp=tempfile.mkdtemp(); wav=os.path.join(tmp,"a.wav")
subprocess.run(["ffmpeg","-y","-v","error","-i",a.inp,"-vn","-ac","2","-ar","48000",wav],check=True)
if a.dfn:
    subprocess.run([next((c for c in ("/Users/lest/Projects/MONTAGE/env/audio/bin/deepFilter", os.path.expanduser("~/Apps/_venvs/audio/bin/deepFilter")) if os.path.exists(c))),"-m","DeepFilterNet3",wav,"--atten-lim","12","-o",tmp],check=True)
    c=[f for f in os.listdir(tmp) if f!="a.wav" and f.endswith(".wav")]; wav=os.path.join(tmp,c[0])
chain=(f"highpass=f=80,equalizer=f=250:t=q:w=1.2:g=-2.5,equalizer=f=3500:t=q:w=1:g=2,"
       f"deesser=i={a.deess}:m=0.5:f=0.5:s=o,acompressor=threshold=-20dB:ratio=3:attack=10:release=150:makeup=2dB")
if a.level_only: chain="anull"
def meas(af):
    r=subprocess.run(["ffmpeg","-hide_banner","-i",wav,"-af",af+",ebur128=peak=true","-f","null","-"],capture_output=True,text=True).stderr
    q=r[r.rfind("Summary:"):]; return float(re.search(r"I:\s*(-?[\d.]+)",q).group(1))
db=lambda x: 10**(x/20)
I0=meas(chain); lim=max(-23.9, min(a.tp-1.5-(a.target-I0), a.tp-1.5))   # pre-limit peaks so the makeup gain lands at tp (alimiter limit >= -24 dB, 2026-11-22 fix)
c2=chain+f",alimiter=limit={db(lim):.4f}:attack=3:release=60:level=false:latency=1"   # latency=1: no 47-sample shift (house rule)
I1=meas(c2); g=a.target-I1
af=c2+f",volume={g:.2f}dB,alimiter=limit={db(a.tp-1.5):.4f}:level=false:latency=1"  # -1.5 dB margin for inter-sample (true) peaks
isvid=ext.lower() in (".mp4",".mov",".mkv")
cmd=["ffmpeg","-y","-v","error","-i",a.inp,"-i",wav,"-map","0:v?","-map","1:a","-af",af,"-ar","48000"]+(["-c:v","copy","-c:a","aac","-b:a","256k"] if isvid else [])+[out]
subprocess.run(cmd,check=True); print(out)
