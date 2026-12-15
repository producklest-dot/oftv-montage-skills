# -*- coding: utf-8 -*-
"""video-listen: Gemini (via Antigravity CLI) watches AND LISTENS to a finished video and reports defects with timecodes.
usage: python listen.py <video> [work_dir]"""
import sys, json, pathlib
ENGINE = pathlib.Path.home() / "Dev" / "oftv-edit-engine"   # the git clone with the Mac fixes
sys.path.insert(0, str(ENGINE))
from engine import gemini_critic as G
video = pathlib.Path(sys.argv[1])
work = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else video.parent / (video.stem + "_listen")
if not G.available():
    print("Antigravity CLI (agy) not found:", G.AGY); sys.exit(2)
import subprocess
total = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)]).decode().strip())
res = G.review(video, work, total)
(work / "listen.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(res, ensure_ascii=False, indent=1))
