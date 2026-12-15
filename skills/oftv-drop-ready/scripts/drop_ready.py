#!/usr/bin/env python3
"""Pre-drop gate for one OFTV video folder (Моделі/<MODEL>/<date_topic>).
usage: drop_ready.py <folder> [--fast]   -> checklist + READY/NOT READY, writes <folder>/_drop_check.md
Checks: final video in 03_final (newest non-preview mp4); oftv-check --quick; sound_check; color_check (skip with --fast);
cover 1920x1080 image in 03_final; title <=40 & description <=600 (file *title*/*desc* or _status.md lines 'Title:'/'Description:');
drop date in _status.md ('Drop: YYYY-MM-DD') not in the past; no Google Drive link prepared for upload (direct upload only)."""
import sys, os, glob, subprocess, re, json, datetime, argparse
ap=argparse.ArgumentParser(); ap.add_argument("folder"); ap.add_argument("--fast",action="store_true"); a=ap.parse_args()
F=a.folder.rstrip("/"); fin=os.path.join(F,"03_final"); PY=next((c for c in ("/Users/lest/Projects/MONTAGE/env/engine/bin/python", os.path.expanduser("~/Apps/_venvs/engine/bin/python")) if os.path.exists(c)), sys.executable); SK=os.path.expanduser("~/.claude/skills")
res=[]; ok=lambda n,c,d="": res.append((n,bool(c),d))
vids=sorted([v for v in glob.glob(fin+"/*.mp4")+glob.glob(fin+"/*.mov") if "preview" not in v.lower()],key=os.path.getmtime)
v=vids[-1] if vids else None; ok("final video",v,os.path.basename(v) if v else "no mp4 in 03_final")
if v:
    oc=os.path.expanduser("~/oftv-checker/oftv-check.py")
    if os.path.exists(oc):
        r=subprocess.run([os.path.expanduser("~/oftv-checker/venv/bin/python"),oc,v,"--quick"],capture_output=True,text=True); ok("oftv-check",r.returncode==0,(r.stdout+r.stderr).strip().splitlines()[-1][:120] if (r.stdout+r.stderr).strip() else "")
    r=subprocess.run([PY,SK+"/oftv-sound/scripts/sound_check.py",v],capture_output=True,text=True)
    try: j=json.loads(r.stdout); ok("sound",j["verdict"]=="PASS",f"I {j['I']} TP {j['TP']} "+"; ".join(j["fails"]))
    except Exception as e: ok("sound",False,str(e)[:80])
    if not a.fast:
        r=subprocess.run([PY,SK+"/oftv-color/scripts/color_check.py",v,"--max","16"],capture_output=True,text=True)
        last=r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-120:]; ok("colour",last.startswith("PASS"),last)
covers=[]
for c in glob.glob(fin+"/*.jpg")+glob.glob(fin+"/*.jpeg")+glob.glob(fin+"/*.png")+glob.glob(F+"/*cover*.*"):
    r=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height","-of","csv=p=0",c],capture_output=True,text=True).stdout.strip()
    if r=="1920,1080": covers.append(os.path.basename(c))
ok("cover 1920x1080",covers,", ".join(covers) or "none found")
st=open(F+"/_status.md").read() if os.path.exists(F+"/_status.md") else ""
td="\n".join(open(p).read() for p in glob.glob(F+"/**/*title*",recursive=True)+glob.glob(F+"/**/*desc*",recursive=True) if os.path.isfile(p) and p.endswith((".md",".txt")))+"\n"+st
t=re.search(r"(?im)^\s*title\s*[:\-]\s*(.+)$",td); d=re.search(r"(?ims)^\s*description\s*[:\-]\s*(.+?)(?:\n\s*\n|\Z)",td)
ok("title <=40",t and len(t.group(1).strip())<=40,(t.group(1).strip()[:50]+f" ({len(t.group(1).strip())})") if t else "missing -> oftv-title-description")
ok("description <=600",d and len(d.group(1).strip())<=600,f"{len(d.group(1).strip())} chars" if d else "missing")
dm=re.search(r"(?i)drop\s*[:\-]\s*(\d{4}-\d{2}-\d{2})",st)
ok("drop date set & not past",dm and dm.group(1)>=datetime.date.today().isoformat(),dm.group(1) if dm else "no 'Drop: YYYY-MM-DD' in _status.md (see calendar sheet)")
ok("no Drive link for upload",not re.search(r"drive\.google\.com",st),"direct upload only (rule)")
ready=all(c for _,c,_ in res)
md=f"# Drop check {datetime.datetime.now():%Y-%m-%d %H:%M} — {'READY' if ready else 'NOT READY'}\n\n"+"\n".join(f"- [{'x' if c else ' '}] {n}: {d}" for n,c,d in res)
open(F+"/_drop_check.md","w").write(md+"\n"); print(md); sys.exit(0 if ready else 1)
