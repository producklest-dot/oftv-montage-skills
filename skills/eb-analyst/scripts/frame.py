#!/usr/bin/env python3
"""Helper for the agent's close look: full-size frames (or a 2-up/4-up grid of them) from the 1080p proxy.

usage: frame.py <project> F05 2.5 [8.5 ...] [--crop x,y,w,h] [--out path.jpg]
  one time  -> one 1920-wide frame;  several -> grid, 2 columns, each 960 wide (labelled).
  --crop in proxy pixels (e.g. right half of a cabin shot: 960,0,960,1080), output scaled x2 for small figures.
Output default: /Volumes/CLAUDE/3_Work/scratch/eb-analyst/look_<F>_<t>.jpg  -> open it with the Read tool.
"""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image, ImageDraw, ImageFont
from common import project, sources, video_for_frames

TMP = "/Volumes/CLAUDE/3_Work/scratch/eb-analyst"


def main():
    P = project(sys.argv)
    a = sys.argv[2:]
    crop = out = None
    if "--crop" in a: i = a.index("--crop"); crop = [int(v) for v in a[i + 1].split(",")]; del a[i:i + 2]
    if "--out" in a: i = a.index("--out"); out = a[i + 1]; del a[i:i + 2]
    fid, ts = a[0], [float(x) for x in a[1:]]
    f = {x["id"]: x for x in sources(P)}[fid]
    src, _ = video_for_frames(P, f)
    os.makedirs(TMP, exist_ok=True)
    ims = []
    for t in ts:
        p = os.path.join(TMP, "_f_%s_%.2f.jpg" % (fid, t))
        vf = ("crop=%d:%d:%d:%d,scale=iw*2:-2" % (crop[2], crop[3], crop[0], crop[1])) if crop else "null"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", src, "-frames:v", "1", "-vf", vf, "-q:v", "2", p], check=True)
        ims.append((t, Image.open(p).convert("RGB")))
    out = out or os.path.join(TMP, "look_%s_%s.jpg" % (fid, "_".join("%.1f" % t for t in ts)))
    if len(ims) == 1:
        ims[0][1].save(out, quality=90)
    else:
        w = 960
        cells = []
        for t, im in ims:
            im = im.copy(); im.thumbnail((w, 10000)); cells.append((t, im))
        h = max(im.height for _, im in cells)
        rows = (len(cells) + 1) // 2
        g = Image.new("RGB", (2 * w, rows * (h + 24)), (40, 40, 40)); d = ImageDraw.Draw(g)
        try: font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 20)
        except Exception: font = ImageFont.load_default()
        for i, (t, im) in enumerate(cells):
            x, y = (i % 2) * w, (i // 2) * (h + 24)
            g.paste(im, (x, y + 24)); d.text((x + 4, y + 2), "%s %.2fs" % (fid, t), fill=(255, 230, 0), font=font)
        g.save(out, quality=88)
    print(out)


if __name__ == "__main__":
    main()
