#!/usr/bin/env python3
"""subs_render - burn-in subtitles for eb-assembler (r52: subtitles only burned in, part of the design).

Reads 30_elements/subs/subs.json (cues = word ids, never seconds) + subs/style.json (fallback: style_pack.json "subs").
Timing is DERIVED here from the frame-accurate timeline: a cue shows from its first word's start to its last word's end
(+ hold up to 0.4 s, never into the next cue). Each cue -> one transparent PNG at the output size (cached by content);
all cues + transparent gaps -> one ffconcat stream (a single overlay input, top layer).

If eb-subber delivers its own rendered overlay (subs/render.mov with alpha covering the whole timeline), that file is
used instead and nothing is drawn here.
Style keys used: font (path rel. to ~/Editor), weight, size_pct_h, y_pct (baseline of the LAST line, % of height),
position, outline_px, shadow{blur_px, alpha, colour}, colour/text_colour (default #ffffff), highlight, case, max_lines.
No filled plate (G6).
"""
import hashlib, json, os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
HOLD = 0.4


def _font(style, px, weight=None):
    f = style.get("font") or "library/fonts/rubik/Rubik[wght].ttf"
    p = f if os.path.isabs(f) else os.path.join(EDITOR, f)
    ft = ImageFont.truetype(p, px)
    try:
        ft.set_variation_by_axes([float(weight or style.get("weight", 600))])
    except Exception:
        pass
    return ft


def _hex(c, a=255):
    c = c.lstrip("#"); return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)


def _tokens(cue):
    """[(line_no, text, word_id, emph)] - from eb-subber's `tok` list when present, else split lines and match words in order."""
    lines = cue.get("lines") or [cue.get("text", "")]
    toks = cue.get("tok") or []
    out, k = [], 0
    for li, line in enumerate(lines):
        for t in line.split(" "):
            if not t: continue
            if k < len(toks):
                out.append((li, t, toks[k].get("a"), bool(toks[k].get("e")))); k += 1
            else:
                out.append((li, t, None, False))
    if not toks:
        emph = set(cue.get("emph") or []); ws = cue.get("w") or []
        out = [(li, t, ws[i] if i < len(ws) else None, (ws[i] in emph) if i < len(ws) else False) for i, (li, t, _, _) in enumerate(out)]
    return out, lines


def draw_cue(cue, style, W, H, active=None):
    """One RGBA frame of a cue. active = word id spoken now (hl_mode word) -> drawn in the highlight colour.
    emph_mode weight -> emphasised tokens in emph_weight; emph_mode colour -> in the highlight colour."""
    px = int(round(H * float(style.get("size_pct_h", 4.6)) / 100.0))
    ft = _font(style, px); fe = _font(style, px, style.get("emph_weight", 800))
    toks, lines = _tokens(cue)
    if style.get("case") == "upper": toks = [(li, t.upper(), a, e) for li, t, a, e in toks]
    lh = int(px * float(style.get("line_gap", 1.25)))
    y_last = int(H * float(style.get("baseline_y_pct", style.get("y_pct", 88))) / 100.0)
    ys = [y_last - (len(lines) - 1 - i) * lh for i in range(len(lines))]
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(txt)
    col = _hex(style.get("text_colour") or style.get("colour") or "#ffffff")
    hl = _hex(style["highlight"]) if style.get("highlight") else col
    o = style.get("outline")
    if isinstance(o, dict):
        ow = max(1, int(round(float(o.get("px_1080", 2)) * H / 1080))); oc = _hex(o.get("colour", "#000000"), int(255 * float(o.get("alpha", 1))))
    else:
        ow = int(style.get("outline_px", 0) or 0); oc = (0, 0, 0, 255)
    emph_w = style.get("emph_mode", "colour") == "weight"
    for li, y in enumerate(ys):
        lt = [x for x in toks if x[0] == li]
        fonts = [(fe if (e and emph_w) else ft) for _, _, _, e in lt]
        widths = [d.textlength(t, font=f_) for (_, t, _, _), f_ in zip(lt, fonts)]
        space = d.textlength(" ", font=ft)
        x = (W - (sum(widths) + space * max(0, len(lt) - 1))) / 2
        for (_, t, a, e), f_, w_ in zip(lt, fonts, widths):
            c = hl if (active is not None and a == active) or (e and not emph_w and active is None) else col
            d.text((x, y), t, font=f_, fill=c, anchor="ls", stroke_width=ow, stroke_fill=oc if ow else None)
            x += w_ + space
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh = style.get("shadow") or {}
    if sh:
        a = np.array(txt)[..., 3].astype(np.float32) * float(sh.get("alpha", 0.75))
        dy = int(round(float(sh.get("dy_em", 0)) * px))
        if dy: a = np.roll(a, dy, axis=0)
        blur = float(sh.get("blur_px_1080", sh.get("blur_px", 10))) * H / 1080
        shadow = Image.new("RGBA", (W, H), _hex(sh.get("colour", "#000000"), 0))
        shadow.putalpha(Image.fromarray(a.clip(0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(blur)))
        img = Image.alpha_composite(img, shadow)
    img = Image.alpha_composite(img, txt)
    band = (max(0, min(ys) - px), min(H, y_last + int(px * 0.4)))
    return img, band


def build(B):
    P = B.P; fo = B.fps; W, H = B.W, B.H
    # CONTRACTS v2: eb-subber delivers 30_elements/subs/subs.mov (+ render.json) = full-length alpha overlay at timeline
    # size/fps, laid at 0:00 unscaled. Used only when it is current (frames == timeline frames, newer than subs.json/style.json);
    # otherwise the assembler draws the subtitles itself (fallback) and says why. (old name subs/render.mov still accepted)
    for name in ("subs.mov", "render.mov"):
        own = P.path("30_elements/subs/" + name)
        if not os.path.exists(own): continue
        rj = P.load("30_elements/subs/render.json", default={}) if P.exists("30_elements/subs/render.json") else {}
        newest_src = max(os.path.getmtime(P.path(r)) for r in ("30_elements/subs/subs.json", "30_elements/subs/style.json") if P.exists(r))
        frames = rj.get("frames")
        if rj.get("file", "").endswith(name) and frames == B.total and rj.get("frames_ok", True) and os.path.getmtime(own) >= newest_src:
            return {"mode": "subber " + name, "file": own, "concat": None, "sha": "%s_%d" % (rj.get("source_hash"), int(os.path.getmtime(own))),
                    "note": "using eb-subber's own overlay (%d frames)" % frames}
        B.warn.append("subs: %s not used (frames %s vs timeline %d, or older than subs.json/style.json) -> assembler draws the subtitles; "
                      "eb-subber must re-render" % (name, frames, B.total))
        break
    subs = P.load("30_elements/subs/subs.json")
    style = P.load("30_elements/subs/style.json", default={}) if P.exists("30_elements/subs/style.json") else {}
    if not style:
        style = (P.load("10_analysis/style_pack.json", default={}) or {}).get("subs") or {}
        B.notes.append("subs: no subs/style.json -> style_pack.json 'subs' used")
    style = {k: v for k, v in style.items() if k not in ("schema", "made_by", "saved")}
    tw = B.tl["words"]; cues = []
    for q in subs.get("cues", []):
        ws = [w for w in q.get("w", []) if w in tw]
        if not ws:
            B.warn.append("subs %s: none of its words are on the timeline -> not shown" % q.get("id")); continue
        if len(ws) < len(q.get("w", [])):
            B.warn.append("subs %s: %d of %d words are not on the timeline" % (q.get("id"), len(q["w"]) - len(ws), len(q["w"])))
        s = min(tw[w][0] for w in ws); e = max(tw[w][1] for w in ws)
        F1 = int(round((e + HOLD) * fo))
        # never hold a cue across a cut into the next shot (seen on the first 4K build: "a lot of food." over the cafe shot)
        Fe = int(round(e * fo))
        for c in B.tl["clips"]:
            if c.get("track", "A") == "A" and c["tl_f"] <= Fe < c["tl_f"] + c["n"]:
                F1 = min(F1, c["tl_f"] + c["n"]); break
        cues.append({"q": q, "F0": int(round(s * fo)), "F1": max(F1, Fe + 1)})
    cues.sort(key=lambda c: c["F0"])
    for a, b in zip(cues, cues[1:]):
        if a["F1"] > b["F0"]: a["F1"] = b["F0"]
    cdir = P.path("50_build/cache/subs_%dx%d" % (W, H)); os.makedirs(cdir, exist_ok=True)
    blank = os.path.join(cdir, "_blank.png")
    if not os.path.exists(blank): Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
    lines = ["ffconcat version 1.0"]; t = 0; placed = []; band = None
    sh = hashlib.sha1(json.dumps(style, sort_keys=True).encode()).hexdigest()[:10]
    wordmode = style.get("hl_mode") == "word"
    for c in cues:
        q = c["q"]
        if c["F1"] <= c["F0"]: continue
        # states: [(F_start, active word id or None)] - one PNG per state, cached by content
        states = [(c["F0"], None)]
        if wordmode:
            toks, _ = _tokens(q); states = []
            for i, (_, _, a, _) in enumerate(toks):
                if a in tw: states.append((max(c["F0"], int(round(tw[a][0] * fo))), a))
            if not states or states[0][0] > c["F0"]: states.insert(0, (c["F0"], None))
        bounds = [s_[0] for s_ in states] + [c["F1"]]
        if c["F0"] > t: lines += ["file '%s'" % blank, "duration %.9f" % ((c["F0"] - t) / fo)]
        for (F0, act), F1 in zip(states, bounds[1:]):
            F1 = min(F1, c["F1"])
            if F1 <= F0: continue
            key = hashlib.sha1(json.dumps([q.get("lines"), q.get("text"), q.get("tok"), q.get("emph"), act, sh, W, H], sort_keys=True).encode()).hexdigest()[:12]
            png = os.path.join(cdir, "%s_%s.png" % (q.get("id", "Q"), key))
            if not os.path.exists(png) and not getattr(B, "dry", False):
                img, bd = draw_cue(q, style, W, H, act); img.save(png); band = bd
            lines += ["file '%s'" % png, "duration %.9f" % ((F1 - F0) / fo)]
        placed.append({"id": q.get("id"), "tl_f": c["F0"], "n": c["F1"] - c["F0"], "tl_s": round(c["F0"] / fo, 3), "states": len(states)})
        t = c["F1"]
    if t < B.total: lines += ["file '%s'" % blank, "duration %.9f" % ((B.total - t) / fo)]
    lines += ["file '%s'" % blank]       # concat demuxer needs the last file repeated for the last duration to count
    cp = os.path.join(cdir, "_subs_concat.txt"); open(cp, "w").write("\n".join(lines) + "\n")
    return {"mode": "rendered by assembler", "concat": cp, "cues": placed, "band_px": band, "style_hash": sh,
            "sha": hashlib.sha1(open(cp, "rb").read()).hexdigest()[:16]}
