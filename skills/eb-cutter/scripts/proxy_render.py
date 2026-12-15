#!/usr/bin/env python3
"""proxy_render.py <project> [--height 540] [--fps 30] [--out 50_build/cache/cutter/review.mp4] [--frames]

Fast low-res REVIEW proxy of the whole EDL for critics (never shown to DUCK): built from the 1080p proxies
(50_build/cache/proxy/F##.mp4, picture AND their audio - fine for review, the sync critic uses RAW), punch crops applied,
B clips overlaid at their word anchors, burned in: clip id + raw file + raw time (top left), B clip id (top right),
timeline timecode (top centre), current word large + the clip's text small (bottom).
Per-clip parts are cached by content hash (only changed clips re-render), then ONE re-encoding pass joins them
(no stream-copy concat: lesson x_1). --frames also writes a JPG pair around every cut (last frame / first frame) to
50_build/cache/cutter/cuts/ for the agent to LOOK at."""
import sys, os, json, hashlib, argparse, time
from cutlib import *  # noqa

FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"


def part(P, f, rs, dur, punch, H, fps, audio, vertical):
    key = hashlib.sha1(json.dumps([f["id"], round(rs, 4), round(dur, 4), punch, H, fps, audio, vertical] + ([] if f.get("audio") else ["silent-v2"])).encode()).hexdigest()[:16]
    out = cache(P, "proxy_parts", key + ".mp4")
    if os.path.exists(out): return out, False
    Wd = int(round(H * 16 / 9 / 2)) * 2
    src = P.path(f.get("proxy") or "50_build/cache/proxy/%s.mp4" % f["id"])
    vf = []
    if punch:
        s = punch["scale"]; vf.append("crop=iw/%f:ih/%f:(iw-iw/%f)*%f/(1-1/%f):(ih-ih/%f)*%f/(1-1/%f)" % (
            s, s, s, (punch["cx"] - 0.5 / s), s, s, (punch["cy"] - 0.5 / s), s))
    vf.append("scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2" % (Wd, H, Wd, H))
    vf.append("fps=%d,setsar=1,format=yuv420p" % fps)
    args = ["-ss", "%.4f" % rs, "-t", "%.4f" % dur, "-i", src, "-vf", ",".join(vf), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", str(fps)]
    if audio and not f.get("audio"):   # e2e 2026-11-22: raw without an audio stream (F83) -> silent track, else concat [n:a] fails
        args[6:6] = ["-f", "lavfi", "-t", "%.4f" % dur, "-i", "anullsrc=r=48000:cl=stereo"]
        args += ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "96k", "-t", "%.4f" % dur]
    elif audio: args += ["-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2", "-af", "apad", "-t", "%.4f" % dur]
    else: args += ["-an"]
    ffmpeg(*args, out + ".tmp.mp4"); os.replace(out + ".tmp.mp4", out)
    return out, True


def ass_time(t):
    t = max(0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return "%d:%02d:%05.2f" % (h, m, s)


def esc(t): return t.replace("{", "(").replace("}", ")").replace("\n", " ")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--height", type=int, default=540)
    ap.add_argument("--fps", type=int, default=30); ap.add_argument("--out", default=CACHE + "/review.mp4"); ap.add_argument("--frames", action="store_true")
    a = ap.parse_args(); P = project([sys.argv[0], a.project]); t0 = time.time()
    edl = P.load("20_plan/edl.json"); W = P.words(); S = sources(P)
    tl = P.timeline(write=False); pos = {c["id"]: c for c in tl["clips"]}; ec = {c["id"]: c for c in edl["clips"]}
    H = a.height; Wd = int(round(H * 16 / 9 / 2)) * 2
    A = [c for c in tl["clips"] if c["track"] == "A"]; B = [c for c in tl["clips"] if c["track"] != "A"]
    parts, made = [], 0
    for r in A:
        c = ec[r["id"]]; p, m = part(P, S[c["f"]], r["raw"][0], r["tl_e"] - r["tl_s"], c.get("punch"), H, a.fps, True, c.get("vertical"))
        parts.append(p); made += m
    bparts = []
    for r in B:
        c = ec[r["id"]]; rs = r.get("raw", [c.get("s", 0.0)])[0]
        p, m = part(P, S[c["f"]], rs, r["tl_e"] - r["tl_s"], c.get("punch"), H, a.fps, False, c.get("vertical")); bparts.append((r, p)); made += m
    # subtitles (ASS) with ids and words
    fs = max(14, H // 22)
    ev = []
    for r in A:
        c = ec[r["id"]]; txt = ""
        if c.get("w_in"):
            txt = " ".join(W[w]["t"] for w in sorted([w for w in tl["words"] if W[w]["f"] == c["f"] and c["w_in"] <= w <= c["w_out"]], key=lambda w: W[w]["s"]))
        pz = " x%.2f" % c["punch"]["scale"] if c.get("punch") else ""
        ev.append((r["tl_s"], r["tl_e"], "ID", "%s %s raw %.2f-%.2f%s %s" % (r["id"], c["f"], r["raw"][0], r["raw"][1], pz, c.get("beat", ""))))
        if txt: ev.append((r["tl_s"], r["tl_e"], "TXT", txt))
    for r, _ in bparts: ev.append((r["tl_s"], r["tl_e"], "BID", "B %s %s over %s" % (r["id"], ec[r["id"]]["f"], r.get("over"))))
    ws = sorted(tl["words"].items(), key=lambda kv: kv[1][0])
    for i, (w, (s, e)) in enumerate(ws):
        nxt = ws[i + 1][1][0] if i + 1 < len(ws) else e + 0.4
        ev.append((s, min(max(e, s + 0.15), nxt), "WORD", W[w]["t"]))
    for t in tl["cuts"]: ev.append((t, t + 0.25, "CUT", "CUT %.2f" % t))
    ass = cache(P, "review.ass")
    with open(ass, "w", encoding="utf-8") as fh:
        fh.write("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\n\n[V4+ Styles]\n" % (Wd, H))
        fh.write("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
        for name, size, col, al in (("ID", fs * 0.7, "&H0000FFFF", 7), ("BID", fs * 0.7, "&H0000FF00", 9), ("TXT", fs * 0.6, "&H00FFFFFF", 2),
                                    ("WORD", fs * 1.4, "&H00FFFFFF", 2), ("CUT", fs * 0.8, "&H000000FF", 8)):
            mv = int(H * 0.12) if name == "WORD" else int(H * 0.03)
            fh.write("Style: %s,Arial,%d,%s,&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,2,0,%d,12,12,%d,1\n" % (name, size, col, al, mv))
        fh.write("\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
        for s, e, st, t in ev: fh.write("Dialogue: 0,%s,%s,%s,,0,0,0,,%s\n" % (ass_time(s), ass_time(e), st, esc(t)))
    # one joining pass
    args, fc = [], []
    for p in parts: args += ["-i", p]
    for _, p in bparts: args += ["-i", p]
    n = len(parts)
    fc.append("".join("[%d:v][%d:a]" % (i, i) for i in range(n)) + "concat=n=%d:v=1:a=1[v0][aout]" % n)
    last = "v0"
    for k, (r, _) in enumerate(bparts):
        j = n + k
        fc.append("[%d:v]setpts=PTS-STARTPTS+%f/TB[b%d]" % (j, r["tl_s"], k))
        fc.append("[%s][b%d]overlay=enable='between(t,%f,%f)':eof_action=pass[v%d]" % (last, k, r["tl_s"], r["tl_e"] - 0.001, k + 1)); last = "v%d" % (k + 1)
    fc.append("[%s]subtitles='%s',drawtext=fontfile=%s:text='%%{pts\\:hms}':x=(w-tw)/2:y=4:fontsize=%d:fontcolor=white:box=1:boxcolor=black@0.5[vout]" % (
        last, ass.replace("'", "\\'"), FONT, int(fs * 0.7)))
    out = P.path(a.out)
    ffmpeg(*args, "-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out + ".tmp.mp4")
    os.replace(out + ".tmp.mp4", out)
    print("review proxy %s  %.1f s, %d A + %d B clips, %d parts rendered (%d cached), %.0f s wall" % (
        a.out, tl["dur"], len(A), len(B), made, len(parts) + len(bparts) - made, time.time() - t0))
    if a.frames:
        d = cache(P, "cuts", "x"); d = os.path.dirname(d)
        for f in os.listdir(d):
            if f.endswith(".jpg"): os.remove(os.path.join(d, f))   # own cache folder only
        fps_o = a.fps
        for i, t in enumerate(tl["cuts"]):
            for tag, tt in (("a", t - 1.5 / fps_o), ("b", t + 1.5 / fps_o)):
                ffmpeg("-ss", "%.3f" % tt, "-i", out, "-frames:v", "1", "-q:v", "4", os.path.join(d, "cut%02d_%06.2f_%s.jpg" % (i + 1, t, tag)))
        print("cut frames ->", os.path.relpath(d, P.root))


if __name__ == "__main__":
    main()
