#!/usr/bin/env python3
"""Step 3 - contact sheets for the agent to LOOK at (Read tool), one frame every --every seconds.

usage: sheets.py <project> [--every 2] [--cols 5] [--rows 4] [--thumb 384] [--only F01,F02] [--tag dense]

Frames are taken at t = 0.5, 0.5+every, ... and the clip's last second, from the 1080p proxy (raw if no proxy).
Thumbs keep aspect (vertical clips are letterboxed in grey inside their cell - grey, not black, so it is not mistaken for
picture). Each cell is labelled "F07 12.5s". Clips run continuously across sheets; a sheet never splits a clip label.
Output: 50_build/cache/analyst/sheets[_<tag>]/sheet_###.jpg + index.json {sheet: [[F, t], ...]}.
"""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image, ImageDraw, ImageFont
from common import project, sources, video_for_frames, cache, jsave


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else default


def grab_clip(path, ts, fd, fid):
    """One ffmpeg per clip (sequential decode, much cheaper than one seek per frame on a slow disk)."""
    every = ts[1] - ts[0] if len(ts) > 1 else 1.0
    pat = os.path.join(fd, "%s_seq_%%04d.jpg" % fid)
    subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-y", "-ss", "%.3f" % ts[0], "-i", path,
                    "-vf", "fps=1/%g:round=near,scale=640:-2" % every, "-q:v", "4", pat], capture_output=True)
    out = []
    for i, t in enumerate(ts):
        fp = os.path.join(fd, "%s_%07.2f.jpg" % (fid, t))
        sp = pat % (i + 1)
        if os.path.exists(sp): os.replace(sp, fp)
        if not os.path.exists(fp):   # tail frame (or a missing one): single seek
            subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", path,
                            "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", fp], capture_output=True)
        if os.path.exists(fp): out.append((fid, t, fp))
    for x in os.listdir(fd):
        if x.startswith(fid + "_seq_"): os.remove(os.path.join(fd, x))
    return out


def main():
    P = project(sys.argv)
    every, cols, rows, tw = float(arg("--every", 2)), int(arg("--cols", 5)), int(arg("--rows", 4)), int(arg("--thumb", 384))
    only = set(arg("--only", "").split(",")) - {""}
    tag = arg("--tag")
    d = os.path.dirname(cache(P, "sheets" + ("_" + tag if tag else ""), "x"))
    fd = os.path.dirname(cache(P, "frames", "x"))
    th = int(tw * 9 / 16)
    try: font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 18)
    except Exception: font = ImageFont.load_default()
    cells = []
    for f in sources(P):
        if only and f["id"] not in only: continue
        src, _ = video_for_frames(P, f)
        ts, t = [], 0.5
        while t < f["dur"] - 0.3:
            ts.append(round(t, 2)); t += every
        if f["dur"] - 0.5 - (ts[-1] if ts else 0) > every / 2: ts.append(round(f["dur"] - 0.5, 2))
        have = [os.path.join(fd, "%s_%07.2f.jpg" % (f["id"], t)) for t in ts]
        if all(os.path.exists(x) for x in have):
            cells += [(f["id"], t, x) for t, x in zip(ts, have)]
        else:
            cells += grab_clip(src, ts, fd, f["id"])
    per = cols * rows
    index, n = {}, 0
    for i in range(0, len(cells), per):
        n += 1
        sheet = Image.new("RGB", (cols * tw, rows * (th + 22)), (40, 40, 40))
        dr = ImageDraw.Draw(sheet)
        for j, (fid, t, fp) in enumerate(cells[i:i + per]):
            im = Image.open(fp).convert("RGB"); im.thumbnail((tw, th))
            x, y = (j % cols) * tw, (j // cols) * (th + 22)
            cell = Image.new("RGB", (tw, th), (110, 110, 110)); cell.paste(im, ((tw - im.width) // 2, (th - im.height) // 2))
            sheet.paste(cell, (x, y + 22))
            dr.text((x + 4, y + 2), "%s %.1fs" % (fid, t), fill=(255, 230, 0), font=font)
        name = "sheet_%03d.jpg" % n
        sheet.save(os.path.join(d, name), quality=82)
        index[name] = [[fid, t] for fid, t, _ in cells[i:i + per]]
    jsave(os.path.join(d, "index.json"), {"every": every, "cells": index})
    print("%d frames -> %d sheets in %s" % (len(cells), n, d))


if __name__ == "__main__":
    main()
