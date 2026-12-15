#!/usr/bin/env python3
"""Compile the agent's compact visual notes (a .py file calling S(f, s, e, kind, desc, place, people, **kw)) into
50_build/cache/analyst/visual_notes.json for shots_build.py.

usage: notes_compile.py <project> <notes_src.py> [--sampling "text"]
The source file is copied next to the json (visual_notes_src.py) so the notes stay with the project.
People tokens: m model, fr friend, sN N strangers, sf stranger faces clear, ch child, cl child-like.
"""
import os, shutil, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import project, cache, jsave, sources


def main():
    P = project(sys.argv)
    src = sys.argv[2]
    g = {}
    exec(compile(open(src).read(), src, "exec"), g)
    notes = g["NOTES"]
    samp = sys.argv[sys.argv.index("--sampling") + 1] if "--sampling" in sys.argv else None
    ids = [f["id"] for f in sources(P)]
    missing = [i for i in ids if i not in notes]
    durs = {f["id"]: f["dur"] for f in sources(P)}
    gaps = []
    for f, shots in notes.items():
        shots.sort(key=lambda x: x["s"])
        if shots[0]["s"] > 0.3: gaps.append("%s starts at %.1f" % (f, shots[0]["s"]))
        for a, b in zip(shots, shots[1:]):
            if b["s"] - a["e"] > 0.3: gaps.append("%s gap %.1f-%.1f" % (f, a["e"], b["s"]))
        if durs[f] - shots[-1]["e"] > 0.5: gaps.append("%s ends at %.1f of %.1f" % (f, shots[-1]["e"], durs[f]))
        shots[-1]["e"] = min(shots[-1]["e"], durs[f])
    jsave(cache(P, "visual_notes.json"), {"sampling": samp, "clips": {f: {"shots": v} for f, v in notes.items()}})
    shutil.copy(src, cache(P, "visual_notes_src.py"))
    print("clips %d/%d, shots %d; missing: %s; gaps: %s" % (len(notes), len(ids), sum(len(v) for v in notes.values()),
          ",".join(missing) or "none", "; ".join(gaps) or "none"))


if __name__ == "__main__":
    main()
