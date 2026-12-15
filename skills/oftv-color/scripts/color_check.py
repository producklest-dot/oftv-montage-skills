#!/usr/bin/env python3
"""Colour QC for an OFTV edit. Samples one frame per shot (scene cut detect), measures per shot:
skin hue (CIE LCh h°, target 40-60 = vectorscope skin line), skin Lab, WB cast (neutral pixels a*/b*),
clipping %, and dE2000 of skin between consecutive shots. usage: color_check.py video [--max 24] [--json out]
Only shots with a detected face get skin/WB gates (graphics/B-roll are stylised).
Gates: skin hue 35..70, |cast a*|,|cast b*| <= 8 (warm b* 5-7 is DUCK house look), highlight clip on person shots <= 2%, consecutive skin dE00 <= 6."""
import sys, json, subprocess, argparse, re, numpy as np, cv2, colour, os, tempfile
def skin_mask(bgr):
    y=cv2.cvtColor(bgr,cv2.COLOR_BGR2YCrCb); m=cv2.inRange(y,(40,135,80),(240,172,125))
    k=np.ones((5,5),np.uint8); return cv2.morphologyEx(cv2.morphologyEx(m,cv2.MORPH_OPEN,k),cv2.MORPH_CLOSE,k)>0
_YN="/Volumes/CLAUDE/2_Apps/_resources/models/face/face_detection_yunet_2023mar.onnx"
def face_region(bgr):
    """Boolean mask of detected faces (expanded). None if no person -> shot is graphics/B-roll."""
    h0,w0=bgr.shape[:2]; d=cv2.FaceDetectorYN.create(_YN,"",(w0,h0),0.8); _,f=d.detect(bgr)
    if f is None or len(f)==0: return None
    f=f[(f[:,2]*f[:,3])>=0.008*w0*h0]   # only a dominant face (model on camera), not crowds
    if len(f)==0: return None
    m=np.zeros((h0,w0),bool)
    for x,y,w,h in f[:,:4].astype(int): m[max(0,y-h//4):y+int(h*1.3),max(0,x-w//6):x+int(w*1.17)]=True
    return m
def lab(bgr): return colour.XYZ_to_Lab(colour.sRGB_to_XYZ(bgr[...,::-1].astype(np.float32)/255.))
MEAS_W=640   # every skin measurement (QC here AND color_match) runs at this width: YuNet misses big faces in 4K frames
def small(bgr): return bgr if bgr.shape[1]==MEAS_W else cv2.resize(bgr,(MEAS_W,int(MEAS_W*bgr.shape[0]/bgr.shape[1])),interpolation=cv2.INTER_AREA)
def skin_pixels(bgr):
    """(face-skin Lab pixels or None, Lab of the frame) on the MEAS_W frame - the one definition of 'skin' shared with
    color_match.py (it once measured 4K frames: no face found -> walls/wood as 'skin', hue ~60 -> pushed faces to ~28)."""
    bgr=small(bgr); L=lab(bgr); fr=face_region(bgr)
    if fr is None: return None, L
    m=skin_mask(bgr)&fr
    return (L[m] if m.sum()>300 else None), L
def measure(bgr):
    bgr=small(bgr); L=lab(bgr); fr=face_region(bgr); r={"person":fr is not None}
    m=skin_mask(bgr)&fr if fr is not None else np.zeros(bgr.shape[:2],bool)
    if m.sum()>300:
        s=L[m].mean(0); r["skin_lab"]=[round(float(x),2) for x in s]; r["skin_hue"]=round(float(np.degrees(np.arctan2(s[2],s[1]))%360),1); r["skin_pct"]=round(float(m.mean()*100),1)
    C=np.hypot(L[...,1],L[...,2]); n=(C<12)&(L[...,0]>20)&(L[...,0]<90)&~m
    if fr is not None and n.mean()>0.02: r["cast_ab"]=[round(float(L[n][:,1].mean()),2),round(float(L[n][:,2].mean()),2)]
    g=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY); r["clip_pct"]=round(float((g>=250).mean()*100),2); return r
def shots(v,mx):
    out=subprocess.run(["ffmpeg","-hide_banner","-i",v,"-vf","select='gt(scene,0.3)',showinfo","-an","-f","null","-"],capture_output=True,text=True).stderr
    dur=float(re.search(r"Duration: (\d+):(\d+):([\d.]+)",out).group(3))+60*float(re.search(r"Duration: (\d+):(\d+)",out).group(2))+3600*float(re.search(r"Duration: (\d+)",out).group(1))
    cuts=[0]+[float(x) for x in re.findall(r"pts_time:([\d.]+)",out)]+[dur]
    mids=[(a+b)/2 for a,b in zip(cuts,cuts[1:]) if b-a>1.0]
    if len(mids)>mx: mids=[mids[int(i*len(mids)/mx)] for i in range(mx)]
    return mids
def grab(v,t):
    p=subprocess.run(["ffmpeg","-v","error","-ss",str(t),"-i",v,"-frames:v","1","-f","image2pipe","-vcodec","png","-"],capture_output=True).stdout
    return cv2.imdecode(np.frombuffer(p,np.uint8),1)
if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("v"); ap.add_argument("--max",type=int,default=24); ap.add_argument("--json"); a=ap.parse_args()
    rows=[]; prev=None; fails=[]
    for t in shots(a.v,a.max):
        r={"t":round(t,1),**measure(grab(a.v,t))}
        if prev is not None and "skin_lab" in r and r.get("person"): r["dE_prev"]=round(float(colour.delta_E(np.array(prev),np.array(r["skin_lab"]),method="CIE 2000")),2)
        if "skin_lab" in r: prev=r["skin_lab"]
        f=[]
        if "skin_hue" in r and not 35<=r["skin_hue"]<=70: f.append(f"skin hue {r['skin_hue']}")
        if "cast_ab" in r and max(map(abs,r["cast_ab"]))>8: f.append(f"cast {r['cast_ab']}")
        if r.get("person") and r["clip_pct"]>2: f.append(f"clip {r['clip_pct']}%")
        if r.get("dE_prev",0)>6: f.append(f"skin jump dE {r['dE_prev']}")
        r["fails"]=f; rows.append(r); fails+= [f"{r['t']}s: "+x for x in f]
        print(r)
    res={"shots":rows,"fails":fails,"verdict":"PASS" if not fails else "FAIL"}
    if a.json: json.dump(res,open(a.json,"w"),indent=1)
    print(res["verdict"],len(fails),"issues")
