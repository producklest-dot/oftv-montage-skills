#!/usr/bin/env python3
"""strips.py - evidence for the LOOKING agent (maker != critic). For every G##:
  G##_in.jpg / G##_hold.jpg / G##_out.jpg   the render composited over its REAL plate at full render resolution
                                            (raw clip, HLG tone-mapped to SDR; proxy only if the raw is missing - said in look.json)
  G##_strip.jpg                             the three frames side by side (1280 px each)
  G##_edge200.png                           200 % crop (1:1 of 4K = 2x of 1080p) at the busiest graphic edge:
                                            left = plate alone, right = plate + graphic (grain / softness / light match)
  G##_480p.png                              the hold frame downscaled to 854x480 (readability as a phone viewer sees it)
  family.jpg                                every hold frame tiled (one-style question)
and 40_checks/gfx_look/look.json - the fixed questionnaire per graphic (answers null until the looking agent fills them).
Existing answers are kept when re-run (only frames/paths are refreshed).

  python strips.py <project> | --renders DIR --specs DIR --style FILE --project P --out DIR [--only G01]
"""
import argparse, json, os, sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

DURNIEV = os.path.join(C.EDITOR, "references/cards/durniev_IvMRX51CTnE.md")
QUESTIONS = [
    ("designed", "Looks designed for THIS shot (not a template / preset / app lower-third)? yes/no"),
    ("in_space", "Lives in the space of the shot (depth, shadow direction, light, grain, softness match; behind her / on a surface) - or stuck on top? yes = in space"),
    ("modern", "Modern / in trend 2025-26 (not dated: no bevel, no default sans, no 2015 pill)? yes/no"),
    ("consistent", "Same family as the other graphics of this video (fonts, colours, motion, world)? yes/no"),
    ("readable_480p", "Every word readable on G##_480p.png? yes/no"),
    ("motion_ok", "Motion reads right in the 3 frames (blur on entry, no pop, settles, exit not abrupt)? yes/no"),
    ("durniev", "Would the Durniev reference (references/cards/durniev_IvMRX51CTnE.md) do it better? yes/no + HOW in one line"),
]


def comp(gfx_rgba, plate_rgb):
    a = gfx_rgba[..., 3:4].astype(np.float32) / 255.0
    return (gfx_rgba[..., :3].astype(np.float32) * a + plate_rgb.astype(np.float32) * (1 - a)).astype(np.uint8)


def edge_window(alpha, cw, ch):
    """Window (cw x ch) centred on the strongest alpha edges (where pasted-on graphics betray themselves)."""
    a = alpha.astype(np.float32) / 255.0
    g = np.hypot(cv2.Sobel(a, cv2.CV_32F, 1, 0), cv2.Sobel(a, cv2.CV_32F, 0, 1))
    s = cv2.boxFilter(g, -1, (cw // 4 | 1, ch // 4 | 1), normalize=False)
    small = cv2.resize(s, (s.shape[1] // 8, s.shape[0] // 8), interpolation=cv2.INTER_AREA)
    y, x = np.unravel_index(np.argmax(small), small.shape); x, y = x * 8, y * 8
    H, W = a.shape
    x0 = int(np.clip(x - cw // 2, 0, W - cw)); y0 = int(np.clip(y - ch // 2, 0, H - ch))
    return x0, y0


def pick_frames(M):
    e, x = M.get("entry", {}), M.get("exit", {})
    fv, lv = M["first_vis"], M["last_vis"]
    blur = (e.get("blur") or {}).get("frame")
    fin = blur if blur else fv + max(1, e.get("frames", 2) // 2)
    fout = x.get("start_frame", lv) + max(1, x.get("frames", 2) // 2)
    return {"in": int(min(fin, lv)), "hold": int(M["hold_mid_frame"]), "out": int(min(fout, lv))}


def main():
    ap = C.add_common_args(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    a = ap.parse_args()
    S = C.GfxSet(a)
    md = S.check_dir("gfx_measure"); ld = S.check_dir("gfx_look")
    lp = os.path.join(ld, "look.json")
    look = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else {"schema": "gfx-look/1", "made_by": "looking-agent",
        "rules": "maker != critic. Answer every question per graphic with yes/no + one-line reason. A graphic that is 'template' "
                 "(designed=no) or 'stuck on top' (in_space=no) FAILS and goes back to eb-motion with the specific fix. "
                 "attempt = how many times this graphic has failed the look (r125: on the 3rd failure try another approach, then remove).",
        "reference": DURNIEV, "questions": dict(QUESTIONS), "items": {}}
    tiles = []
    for g in S.items:
        mp = os.path.join(md, g.id + ".json")
        if not os.path.exists(mp): print(g.id, "no measure - run measure.py first"); continue
        M = json.load(open(mp))
        if M.get("empty"): print(g.id, "empty render"); continue
        W, H = (g.render.get("size") or [1920, 1080])
        fr = pick_frames(M); paths = {}
        hold_comp = hold_plate = hold_g = None
        for k, fi in fr.items():
            gf = C.grab(g.mov, 0, W, H, fmt="rgba", tonemap=False, frame_index=fi)
            if g.plate:
                vid, s0, kind = g.plate
                pl = C.grab(vid, s0 + fi / M["fps"], W, H, fmt="rgb24")
            else:
                pl = np.full((H, W, 3), 96, np.uint8)
            cp = comp(gf, pl)
            p = os.path.join(ld, "%s_%s.jpg" % (g.id, k))
            cv2.imwrite(p, cv2.cvtColor(cp, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92]); paths[k] = p
            if k == "hold": hold_comp, hold_plate, hold_g = cp, pl, gf
        strip = np.hstack([cv2.resize(cv2.imread(paths[k]), (1280, 720), interpolation=cv2.INTER_AREA) for k in ("in", "hold", "out")])
        for j, k in enumerate(("in f%d" % fr["in"], "hold f%d" % fr["hold"], "out f%d" % fr["out"])):
            cv2.putText(strip, "%s %s" % (g.id, k), (20 + j * 1280, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 5)
            cv2.putText(strip, "%s %s" % (g.id, k), (20 + j * 1280, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2)
        sp = os.path.join(ld, g.id + "_strip.jpg"); cv2.imwrite(sp, strip, [cv2.IMWRITE_JPEG_QUALITY, 90])
        # 200 % crop: 1:1 pixels of a 4K render = 2x of 1080p; 1080p renders are upscaled 2x
        cw, ch = (960, 540) if W >= 3000 else (480, 270)
        x0, y0 = edge_window(hold_g[..., 3], cw, ch)
        A = hold_plate[y0:y0 + ch, x0:x0 + cw]; B = hold_comp[y0:y0 + ch, x0:x0 + cw]
        if W < 3000: A, B = [cv2.resize(z, (960, 540), interpolation=cv2.INTER_NEAREST) for z in (A, B)]
        ep = os.path.join(ld, g.id + "_edge200.png")
        cv2.imwrite(ep, cv2.cvtColor(np.hstack([A, np.full((540, 8, 3), 255, np.uint8), B]), cv2.COLOR_RGB2BGR))
        p480 = os.path.join(ld, g.id + "_480p.png")
        cv2.imwrite(p480, cv2.cvtColor(cv2.resize(hold_comp, (854, 480), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2BGR))
        tiles.append((g.id, cv2.resize(cv2.cvtColor(hold_comp, cv2.COLOR_RGB2BGR), (640, 360), interpolation=cv2.INTER_AREA)))
        it = look["items"].setdefault(g.id, {"recipe": g.recipe, "attempt": 0, "answers": {k: None for k, _ in QUESTIONS},
                                             "reasons": {k: "" for k, _ in QUESTIONS}, "fix": "", "verdict": None})
        it.update(recipe=g.recipe, frames=fr, plate=list(g.plate) if g.plate else None,
                  files={"in": paths["in"], "hold": paths["hold"], "out": paths["out"], "strip": sp, "edge200": ep, "480p": p480,
                         "edge_window_px": [x0, y0, cw, ch]})
        print(g.id, "strip", fr, "plate", (g.plate or ["none"])[-1])
    if tiles:
        cols = 3; rows = (len(tiles) + cols - 1) // cols
        sheet = np.zeros((rows * 360, cols * 640, 3), np.uint8)
        for i, (gid, t) in enumerate(tiles):
            r, c = divmod(i, cols); sheet[r * 360:(r + 1) * 360, c * 640:(c + 1) * 640] = t
            cv2.putText(sheet, gid, (c * 640 + 12, r * 360 + 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        fp = os.path.join(ld, "family.jpg"); cv2.imwrite(fp, sheet, [cv2.IMWRITE_JPEG_QUALITY, 88]); look["family_sheet"] = fp
    json.dump(look, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("look template:", lp)


if __name__ == "__main__":
    main()
