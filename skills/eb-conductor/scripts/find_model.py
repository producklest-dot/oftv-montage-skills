#!/usr/bin/env python3
"""find_model.py <MODEL> [topic words]  - r72 start: "монтуй <модель>" -> find the video folder, raw, script, existing projects.

Looks in /Volumes/DUCK_SSD/U/01_OFTV/Моделі/<MODEL>/<YYYY-MM-DD_topic>/ (00_raw, 01_brief, 02_work, 03_final, _status.md)
and in /Volumes/CLAUDE/3_Work/montage/<model>-*/ for editor-brain projects. Read-only. Prints candidates, newest first.
Script may also be a Craft link inside 01_brief/*.md or _status.md - printed as found; open it with the Craft tools.
"""
import glob, os, re, sys

ROOT = "/Volumes/DUCK_SSD/U/01_OFTV/Моделі"
MONTAGE = "/Volumes/CLAUDE/3_Work/montage"
VIDEO_EXT = (".mov", ".mp4", ".m4v", ".mts")


def count_videos(d):
    n, size = 0, 0
    for dp, _, fs in os.walk(d):
        for f in fs:
            if f.lower().endswith(VIDEO_EXT) and not f.startswith("._"):
                n += 1
                try: size += os.path.getsize(os.path.join(dp, f))
                except OSError: pass
    return n, size / 1e9


def main():
    if len(sys.argv) < 2: print(__doc__); return
    model = sys.argv[1].upper(); words = [w.lower() for w in sys.argv[2:]]
    mdir = os.path.join(ROOT, model)
    if not os.path.isdir(mdir):
        print("no model folder %s; models: %s" % (mdir, ", ".join(sorted(os.listdir(ROOT))))); sys.exit(1)
    vids = sorted([d for d in glob.glob(os.path.join(mdir, "*")) if os.path.isdir(d)], reverse=True)
    if words: vids = [d for d in vids if any(w in d.lower() for w in words)] or vids
    for d in vids:
        print("## %s" % d)
        raw = os.path.join(d, "00_raw")
        if os.path.isdir(raw):
            n, gb = count_videos(raw); print("  raw: %s  (%d video files, %.1f GB)" % (raw, n, gb))
        else:
            n, gb = count_videos(d); print("  raw: no 00_raw (%d video files in folder, %.1f GB)" % (n, gb))
        brief = sorted(glob.glob(os.path.join(d, "01_brief", "*")))
        scripts = [f for f in brief if not os.path.basename(f).startswith("._")]
        for f in glob.glob(os.path.join(d, "*.md")) + scripts:
            if os.path.basename(f).startswith("._"): continue
            links = []
            if f.endswith((".md", ".txt")):
                try: links = re.findall(r"https://[^\s)]*craft[^\s)]*", open(f, encoding="utf-8", errors="ignore").read())
                except OSError: pass
            print("  file: %s%s" % (f, ("  craft: " + " ".join(links[:3])) if links else ""))
        if not scripts: print("  script: none in 01_brief -> look in Craft (skill oftv-write / scripts-deliver-craft-only) or ask DUCK once")
        fin = os.path.join(d, "03_final")
        if os.path.isdir(fin): print("  03_final: %d files" % len([f for f in os.listdir(fin) if not f.startswith(".")]))
        slug = os.path.basename(d).split("_", 1)[-1].lower()
        for p in sorted(glob.glob(os.path.join(MONTAGE, "%s-*-%s*" % (model.lower(), slug)))):
            print("  editor project: %s" % p)
    print("\nnext: no editor project yet -> ~/Editor/tools/new-project %s <slug>; then fill project.json (raw_dir, final_dir, script, duck_wishes, urgency)" % model.lower())


if __name__ == "__main__":
    main()
