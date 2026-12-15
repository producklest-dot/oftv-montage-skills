#!/usr/bin/env python3
"""Record the agent's orientation finding in 10_analysis/sources.json (analyst-owned file).

usage: sources_patch.py <project> --rotation-wrong F39,F40,...
iPhone sometimes stores a landscape recording with a portrait display-rotation tag (phone held flat when REC started).
The proxy then shows the picture sideways. For each listed clip: vertical=false, rotation_tag_wrong=true,
decode_hint="ffmpeg -noautorotate (or -display_rotation 0 before -i): picture is upright landscape". Original fields kept.
Decide by LOOKING at the sheet: sideways faces/horizon in a portrait proxy = tag wrong; upright portrait = truly vertical.
"""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import project, MADE_BY


def main():
    P = project(sys.argv)
    ids = set(sys.argv[sys.argv.index("--rotation-wrong") + 1].split(","))
    S = P.load("10_analysis/sources.json")
    n = 0
    for f in S["files"]:
        if f["id"] in ids:
            f.update(vertical=False, rotation_tag_wrong=True, rotation_original=f.get("rotation"),
                     decode_hint="ffmpeg -noautorotate (or -display_rotation 0 before -i): picture is upright landscape 3840x2160; the current proxy is sideways")
            n += 1
    mb = S.get("made_by")
    P.save("10_analysis/sources.json", S, schema=S.get("schema", "sources/1"), made_by=mb if mb and mb != MADE_BY else MADE_BY)
    print("patched", n, "clips")


if __name__ == "__main__":
    main()
