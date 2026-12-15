#!/usr/bin/env python3
"""oftv_dump.py - run DUCK's oftv-check (~/oftv-checker) on one file and dump every finding + the raw audio numbers as JSON.

Runs under the oftv-checker venv (called by c_oftv.py, never by hand):
    nice -n 10 ~/oftv-checker/venv/bin/python oftv_dump.py <video> <out.json> [--frames-out <dir>] [--no-frames]
oftv-check itself is NOT modified; this only imports its package and captures what it measured.
"""
import json, os, sys

sys.path.insert(0, os.path.expanduser("~/oftv-checker"))
from oftvcheck import audio, core, report as rp  # noqa: E402
from oftvcheck import rules as R  # noqa: E402


def main():
    a = sys.argv[1:]
    video, out = a[0], a[1]
    frames_out = a[a.index("--frames-out") + 1] if "--frames-out" in a else None
    do_frames = "--no-frames" not in a
    cap = {}
    orig = audio.check

    def check_spy(report, meta, data):   # keep the measured numbers (lufs_i, true_peak, max_volume, peaks ...)
        cap.update({k: v for k, v in (data or {}).items() if k != "peaks"})
        cap["peaks_n"] = len((data or {}).get("peaks") or [])
        return orig(report, meta, data)
    audio.check = check_spy
    core.audio.check = check_spy
    r = core.check_file(video, log=lambda m: print(m, file=sys.stderr, flush=True), do_frames=do_frames, do_video=True,
                        out_root=frames_out, require_subs=False)
    doc = {"video": os.path.abspath(video), "verdict": r.verdict, "verdict_line": r.verdict_line,
           "findings": [{"section": f.section, "check": f.check, "status": f.status, "message": f.message, "fix": f.fix,
                         "timecodes": f.timecodes, "rule": f.rule} for f in r.findings],
           "meta": {k: v for k, v in r.meta.items() if isinstance(v, (int, float, str, bool, type(None)))},
           "audio": cap, "artifacts": r.artifacts, "errors": r.errors,
           "rules": {"PEAK_MAX": R.PEAK_MAX, "MIN_DURATION": R.MIN_DURATION, "TRUE_PEAK_MAX": R.TRUE_PEAK_MAX},
           "text_report": rp.render_text(r)}
    json.dump(doc, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    print(r.verdict_line)


if __name__ == "__main__":
    main()
