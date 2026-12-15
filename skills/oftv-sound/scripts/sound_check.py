#!/usr/bin/env python3
"""Measure audio of a video/wav against OFTV targets. Prints JSON + PASS/FAIL.
Targets: integrated -14 LUFS (+-1), true peak <= -5 dBTP (DUCK house: peaks -6..-7), LRA <= 11, short-term 95th pct <= -6."""
import sys, json, re, subprocess
def ebur(path):
    r = subprocess.run(["ffmpeg","-hide_banner","-nostats","-v","verbose","-i",path,"-vn","-af","ebur128=peak=true:framelog=verbose","-f","null","-"],capture_output=True,text=True).stderr
    st=[float(m) for m in re.findall(r"S:\s*(-?[\d.]+)",r) if float(m)>-70]
    summ=r[r.rfind("Summary:"):]
    g=lambda k: float(re.search(k+r":\s*(-?[\d.]+)",summ).group(1))
    st.sort(); p95=st[int(len(st)*.95)] if st else None
    return dict(I=g("I"),LRA=g("LRA"),TP=g("Peak"),ST_p95=p95,ST_p10=st[int(len(st)*.10)] if st else None)
def main():
    p=sys.argv[1]; m=ebur(p); f=[]
    if abs(m["I"]+14)>1: f.append(f"I {m['I']} not -14±1")
    if m["TP"]>-5: f.append(f"TP {m['TP']} > -5 (house corridor peaks -6..-7)")
    if m["LRA"]>11: f.append(f"LRA {m['LRA']} > 11")
    if m["ST_p95"] and m["ST_p95"]>-6: f.append(f"short-term p95 {m['ST_p95']} > -6")
    m["verdict"]="PASS" if not f else "FAIL"; m["fails"]=f
    print(json.dumps(m,indent=1,ensure_ascii=False).replace("±","+-")); sys.exit(0 if not f else 1)
main()
