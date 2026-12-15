#!/usr/bin/env python3
"""subs_preview.py <project> [--out DIR] [--n 12] [--no-render]

Agent's eyes for the subtitle layer (NOT the assembler): a quick 1080p60 render of the timeline from the 1080p proxies
(A clips in order, B clips laid over, RAW audio) with 30_elements/subs/subs.mov composited on top, then frames at word
onsets: for N highlight groups spread over the video it extracts the frame BEFORE the highlight switches and the FIRST
highlighted frame, plus a 480p copy, and builds labelled contact sheets. LOOK at them (Read tool):
  right word coloured at the right frame? readable at 480p? bottom line at the same height in every frame?
Output (default /Volumes/CLAUDE/3_Work/scratch/eb-subber/preview/<project name>/): preview_1080p.mp4, frames/*.jpg,
sheet_1080.jpg, sheet_480.jpg, frames.json (frame index, word, audio second).
"""
import argparse, json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sublib as L  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise SystemExit("ffmpeg failed:\n" + r.stderr[-2000:])


def build_preview(cx, out_mp4, overlay):
    fps = cx.fps
    src = cx.sources
    inputs, fv, fa = [], [], []
    A = cx.a_clips()
    k = 0
    for c in A:
        n = c.get("n") or int(round((c["tl_e"] - c["tl_s"]) * fps))
        rs = c["raw"][0]; dur = n / fps + 0.2
        inputs += ["-ss", "%.4f" % rs, "-t", "%.3f" % dur, "-i", cx.P.path(src[c["f"]]["proxy"])]
        inputs += ["-ss", "%.4f" % rs, "-t", "%.3f" % dur, "-i", cx.raw_path(c["f"])]
        fv.append("[%d:v]scale=1920:1080,fps=%s,trim=end_frame=%d,setpts=PTS-STARTPTS[v%d]" % (k, fps, n, len(fv)))
        fa.append("[%d:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=end=%.6f,asetpts=PTS-STARTPTS[a%d]" % (k + 1, n / fps, len(fa)))
        k += 2
    graph = fv + fa
    graph.append("".join("[v%d][a%d]" % (i, i) for i in range(len(A))) + "concat=n=%d:v=1:a=1[base][aud]" % len(A))
    last = "base"
    for c in cx.tl["clips"]:
        if c.get("track", "A") == "A" or "raw" not in c: continue
        n = c.get("n") or int(round((c["tl_e"] - c["tl_s"]) * fps))
        inputs += ["-ss", "%.4f" % c["raw"][0], "-t", "%.3f" % (n / fps + 0.2), "-i", cx.P.path(src[c["f"]]["proxy"])]
        graph.append("[%d:v]scale=1920:1080,fps=%s,trim=end_frame=%d,setpts=PTS-STARTPTS+%.6f/TB[b%d]" % (k, fps, n, c["tl_s"], k))
        graph.append("[%s][b%d]overlay=eof_action=pass:enable='between(t,%.4f,%.4f)'[o%d]" % (last, k, c["tl_s"], c["tl_e"] - 0.5 / fps, k))
        last = "o%d" % k; k += 1
    if overlay:
        inputs += ["-i", overlay]
        graph.append("[%d:v]scale=1920:1080:flags=lanczos,format=rgba[sub]" % k)
        graph.append("[%s][sub]overlay=format=auto:eof_action=pass[vout]" % last)
        last = "vout"
    N = int(cx.tl.get("frames") or round(cx.tl["dur"] * fps))
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "4"] + inputs + ["-filter_complex", ";".join(graph), "-map", "[%s]" % last,
         "-map", "[aud]", "-frames:v", str(N), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps),
         "-c:a", "aac", "-b:a", "192k", out_mp4])


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--out"); ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--no-render", action="store_true"); ap.add_argument("--overlay", default=None)
    a = ap.parse_args()
    cx = L.Ctx(a.project)
    out = a.out or os.path.join(L.SCRATCH, "preview", os.path.basename(cx.P.root.rstrip("/")))
    os.makedirs(os.path.join(out, "frames"), exist_ok=True)
    rj = cx.load("render.json")
    overlay = a.overlay or cx.P.path(rj["file"])
    mp4 = os.path.join(out, "preview_1080p.mp4")
    if not a.no_render: build_preview(cx, mp4, overlay)
    subs = {q["id"]: q for q in cx.load("subs.json")["cues"]}
    groups = [(c["id"], h) for c in rj["cues"] for h in c["hl"] if h["f1"] > h["f0"]]
    step = max(1, len(groups) // a.n)
    pick = groups[::step][:max(a.n, 10)]
    want = []
    for cid, h in pick:
        toks = [subs[cid]["tok"][i]["t"] for i in h["toks"]]
        want.append({"cue": cid, "word": " ".join(toks), "f_before": h["f0"] - 1, "f_first": h["f0"], "t": round(h["f0"] / cx.fps, 3)})
    idx = sorted({w["f_before"] for w in want} | {w["f_first"] for w in want})
    sel = "+".join("eq(n,%d)" % i for i in idx)
    tmp = os.path.join(out, "frames", "sel_%04d.jpg")
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "4", "-i", mp4, "-vf", "select='%s'" % sel, "-fps_mode", "passthrough", "-q:v", "2", tmp])
    names = {}
    for j, i in enumerate(idx):
        src = tmp % (j + 1); dst = os.path.join(out, "frames", "f%05d.jpg" % i)
        os.replace(src, dst); names[i] = dst
    font = ImageFont.truetype(L.font_path("library/fonts/rubik/Rubik[wght].ttf"), 22)
    for res, tag in ((1080, "1080"), (480, "480")):
        tiles = []
        for w in want:
            pair = []
            for key in ("f_before", "f_first"):
                im = Image.open(names[w[key]]).convert("RGB")
                band = im.crop((0, int(im.height * 0.66), im.width, im.height))
                if res == 480:
                    small = im.resize((854, 480), Image.LANCZOS)
                    band = small.crop((0, int(480 * 0.66), 854, 480)).resize((854 * 2, int(480 * 0.34) * 2), Image.NEAREST)
                band = band.resize((960, int(960 * band.height / band.width)))
                d = ImageDraw.Draw(band)
                d.rectangle((0, 0, 960, 28), fill=(0, 0, 0))
                d.text((6, 3), "%s %s frame %d (%s) word '%s'" % (w["cue"], "BEFORE" if key == "f_before" else "FIRST HL", w[key],
                                                                  "%.3fs" % (w[key] / cx.fps), w["word"]), font=font, fill=(255, 255, 0))
                pair.append(band)
            tile = Image.new("RGB", (1920, pair[0].height), (0, 0, 0)); tile.paste(pair[0], (0, 0)); tile.paste(pair[1], (960, 0))
            tiles.append(tile)
        sheet = Image.new("RGB", (1920, sum(t.height for t in tiles)), (0, 0, 0)); y = 0
        for t in tiles: sheet.paste(t, (0, y)); y += t.height
        sheet.save(os.path.join(out, "sheet_%s.jpg" % tag), quality=88)
    json.dump(want, open(os.path.join(out, "frames.json"), "w"), indent=1)
    print("preview %s\nsheets %s/sheet_1080.jpg %s/sheet_480.jpg (%d word onsets)" % (mp4, out, out, len(want)))


if __name__ == "__main__":
    main()
