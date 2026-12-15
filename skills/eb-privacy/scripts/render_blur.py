"""Render blur tracks onto a clip excerpt (the assembler calls plib.render_blur / plib.blur_frame directly; this is the CLI).

    python render_blur.py <project> F20 --s 0 --e 20 --out /path/out.mp4 [--ids B001,B002] [--video src.mp4]

Tracks used: every 30_elements/blur/B###.json with "f" == F20 that overlaps s..e (or exactly --ids).
"""
import argparse, glob, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("f"); ap.add_argument("--s", type=float, default=0.0)
ap.add_argument("--e", type=float); ap.add_argument("--out", required=True); ap.add_argument("--ids", default=""); ap.add_argument("--video")
a = ap.parse_args()
P = os.path.abspath(a.project)
vid = a.video or os.path.join(P, "50_build/cache/proxy/%s.mp4" % a.f)
e = a.e if a.e is not None else plib.probe(vid)["dur"]


if __name__ == "__main__":
    tr = plib.load_tracks(P, a.f, a.s, e, set(x for x in a.ids.split(",") if x))
    t0 = time.time(); os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    n = plib.render_blur(vid, a.out, tr, a.s, e)
    print("rendered %s: %d frames, %d tracks (%s) in %.1fs" % (a.out, n, len(tr), ",".join(t["id"] for t in tr), time.time() - t0))
