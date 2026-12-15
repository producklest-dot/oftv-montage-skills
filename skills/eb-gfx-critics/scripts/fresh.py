#!/usr/bin/env python3
"""fresh.py - c_fresh "Свіже око" on a whole video (the viewer's eye). Two halves:

1. measured (no judgement): framing changes from frames (2 per second, thumbnail difference) UNION detector cuts (ffmpeg
   scene > 0.3) UNION timeline cuts -> longest static stretch (k_ref_0), longest shot in the first 30 s (k_ref_1),
   per-minute changes (k_ref_4), last-minute pace (k_ref_3), pace breathing over 3-min windows (k_ref_5), a graphic or
   structural marker in every 3-min window (k_ref_7), graphics density 2-4/min evenly (k_gfx_density), rhythm = share of
   cuts on a music beat / word gap (k_fresh_x3, only when music beats + timeline exist).
   Graphics events come from 30_elements/gfx + timeline (project) or, for an old final, from the eb-screen-critics scan
   cache (steady overlay text outside the subtitle band) given with --scan.
2. judgement (a LOOKING agent, not the maker): contact sheets 1 frame / 2 s and the first 30 s at 2 frames / s, plus the
   fixed whole-video questionnaire 40_checks/fresh_look/fresh_look.json; answers are merged on the next run.

  python fresh.py <project>                         # 50_build/FINAL.mp4 (else proxy.mp4)
  python fresh.py --video V.mp4 --out DIR [--scan scan.jsonl] [--genre g_travel]
"""
import argparse, glob, json, os, re, subprocess, sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

STATIC_T = 20.0      # mean abs diff (0-255, brightness-normalised 64x36 grey) between a frame and the FIRST frame of the run:
                     # below = same framing. v20 1-s diffs: p10 6.2, p25 9.7, p50 18.2 (handheld walking footage) -> 20 keeps
                     # handheld sway inside one framing and breaks on reframes / walking past things (see SKILL.md Tested on)
QUESTIONS = [
    ("boring", "k_fresh_0", "Where is it boring? list timecodes (sheet + first-30s) or 'none'"),
    ("unclear", "k_fresh_1", "Where is it unclear what happens / where we are? timecodes or 'none'"),
    ("looks_500", "k_fresh_2", "Looks like a $500 edit, not $20? yes/no + why"),
    ("gfx_not_raw", "k_fresh_3", "Graphics look finished (not raw)? yes/no + worst timecode"),
    ("vs_reference", "k_fresh_4", "Against the genre reference (eb genre <g>, 'Чим перебиваємо еталони'): does it beat them? yes/no + what is missing"),
    ("modern", "k_fresh_x0", "Graphics modern / in trend? yes/no"),
    ("no_presets", "k_fresh_x1", "No template presets visible? yes/no + timecode"),
    ("in_space", "k_fresh_x2", "Graphics live in the space of the shot? yes/no + timecode"),
    ("rhythm", "k_fresh_x3", "Cuts land on music and speech? yes/no (agent judgement; measured share is evidence)"),
    ("one_style", "k_fresh_x4", "One thought-through style for the whole video? yes/no"),
    ("first30", "k_fresh_x5", "First 30 s impress AND hook with the story? yes/no + why"),
    ("not_reading", "k_fresh_y0", "She never visibly reads from a screen? yes/no + timecode"),
    ("first3", "k_ref_2", "First 3 s = action or her phrase from THIS video (no logo, no template intro, no warm-up)? yes/no"),
    ("pov_ok", "k_ref_6", "No POV/action stretch > 20 s without a cutaway (face, other angle, detail)? yes/no + timecode"),
    ("explain_ok", "k_ref_8", "No explanation block (map, history, rules) > ~20 s before the action? yes/no + timecode"),
]


def thumbs(video, fps=2):
    out = []
    for f in C.frames(video, 64, 36, "gray", fps=fps):
        out.append(f.astype(np.float32))
    return out


def scene_cuts(video):
    cmd = ["nice", "-n", "10", "ffmpeg", "-v", "info", "-nostdin", "-threads", "4", "-i", video, "-vf",
           "scale=320:180,select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    return [float(m) for m in re.findall(r"pts_time:([0-9.]+)", err)]


def gfx_events_scan(scan, dur):
    """Graphic text events from an eb-screen-critics scan cache (steady overlay text outside the subtitle band)."""
    sys.path.insert(0, C.SCREEN)
    import screen_critics as SC
    frames = [json.loads(l) for l in open(scan)]
    W, H = frames[0]["w"], frames[0]["h"]
    rows = SC.text_rows(frames, W, H); band = SC.learn_band(rows, W, H); SC.classify_rows(rows, band, W, H)
    objs = SC.track(rows, W)
    ev = [{"s": o["s"], "e": o["e"], "text": o["text"]} for o in objs if o["cls"] == "gfx" and o["e"] - o["s"] >= 0.5]
    ev.sort(key=lambda x: x["s"]); merged = []
    for e in ev:   # lines of one card appear together -> one event
        if merged and e["s"] - merged[-1]["s"] < 1.0: merged[-1]["text"] += " / " + e["text"]; merged[-1]["e"] = max(merged[-1]["e"], e["e"])
        else: merged.append(dict(e))
    return merged, "eb-screen-critics scan %s (%d frames, band %s)" % (os.path.basename(scan), len(frames), (band or {}).get("src"))


def sheet(video, times, cols, tw, th, path, label=True):
    rows = (len(times) + cols - 1) // cols
    img = np.zeros((rows * th, cols * tw, 3), np.uint8)
    for i, t in enumerate(times):
        f = C.grab(video, t, tw, th, fmt="rgb24", tonemap=False)
        if f is None: continue
        r, c = divmod(i, cols); img[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = f[..., ::-1]
        if label:
            s = C.tc(t)
            cv2.putText(img, s, (c * tw + 6, r * th + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
            cv2.putText(img, s, (c * tw + 6, r * th + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    cv2.imwrite(path, img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?"); ap.add_argument("--video"); ap.add_argument("--out"); ap.add_argument("--scan")
    ap.add_argument("--genre"); ap.add_argument("--no-sheets", action="store_true")
    a = ap.parse_args()
    P = C.ebio.Project(a.target) if a.target and os.path.isdir(os.path.join(a.target, "10_analysis")) else None
    video = a.video or (next((P.path(r) for r in ("50_build/FINAL.mp4", "50_build/proxy.mp4") if P.exists(r)), None) if P else None)
    if not video: raise SystemExit("no video (give --video or a project with 50_build/FINAL.mp4)")
    out = P.root if P else os.path.abspath(a.out or os.path.join(C.SCRATCH, "fresh_" + os.path.splitext(os.path.basename(video))[0]))
    ld = os.path.join(out, "40_checks", "fresh_look"); os.makedirs(ld, exist_ok=True)
    pr = C.probe(video); dur = pr["dur"]
    genre = a.genre or ((P.load("10_analysis/profile.json", default={}) or {}).get("genre") if P else None)
    L = dict(C.brain_checks("c_fresh"))

    # ---------------- framing changes
    cache = os.path.join(ld, "cache_%d.npz" % int(os.path.getmtime(video)))
    if os.path.exists(cache):
        z = np.load(cache); th = list(z["th"]); det = list(z["det"])
    else:
        th = thumbs(video, 2); det = scene_cuts(video)
        np.savez(cache, th=np.array(th), det=np.array(det))
    tl = None
    if P and P.exists("20_plan/edl.json"):
        try: tl = P.timeline(write=False)
        except SystemExit: tl = None
    tcuts = (tl or {}).get("cuts", [])
    # pace = real cuts (detector + timeline); static = same framing measured on frames (the detector misses dissolves/zooms)
    cuts = sorted(set([round(t, 2) for t in det] + [round(t, 2) for t in tcuts]))
    ch = [0.0]
    for t in cuts:
        if t - ch[-1] >= 0.4: ch.append(t)
    ch.append(dur)
    nd = lambda x: x - x.mean()
    runs, a0 = [], 0
    for i in range(1, len(th)):
        t = i / 2.0
        cut_between = any(a0 / 2.0 < c <= t for c in ch[1:-1])
        if cut_between or float(np.abs(nd(th[i]) - nd(th[a0])).mean()) > STATIC_T:
            runs.append((a0 / 2.0, t)); a0 = i
    runs.append((a0 / 2.0, dur))
    shots = runs
    longest = max(shots, key=lambda s: s[1] - s[0])
    nmin = int(np.ceil(dur / 60))
    permin = [sum(1 for t in ch[1:-1] if m * 60 <= t < (m + 1) * 60) for m in range(nmin)]
    full_min = permin[:-1] if dur % 60 < 30 and len(permin) > 1 else permin
    K = []
    # k_ref_0 static > 20 s (warn > 12 s: dials.json global max_static_talk_s)
    st20 = [s for s in shots if s[1] - s[0] > 20]; st12 = [s for s in shots if 12 < s[1] - s[0] <= 20]
    K.append(C.check_row("k_ref_0", L["k_ref_0"], [{"atom": "tl", "tl": round(s[0], 1), "tl_end": round(s[1], 1), "problem": "no framing change for %.1f s (%s-%s)" % (s[1] - s[0], C.tc(s[0]), C.tc(s[1])),
                          "rule": "k_ref_0 / rs1", "fix": "punch-in 120-140% or cutaway at 8-12 s", "route": "cutter", "severity": "fail"} for s in st20] +
                         [{"atom": "tl", "tl": round(s[0], 1), "problem": "%.1f s one framing (%s) > 12 s house limit" % (s[1] - s[0], C.tc(s[0])), "rule": "dials global max_static_talk_s 12",
                           "fix": "change framing at 8-12 s", "route": "cutter", "severity": "warn"} for s in st12],
                         "%d cuts (detector %d, timeline %d), %d same-framing runs (frame diff vs run start <= %.0f); longest %.1f s at %s" % (len(ch) - 2, len(det), len(tcuts), len(runs), STATIC_T, longest[1] - longest[0], C.tc(longest[0]))))
    cshots = [(ch[i], ch[i + 1]) for i in range(len(ch) - 1)]
    f30 = [s for s in cshots if s[0] < 30]
    m30 = max(min(s[1], 30) - s[0] for s in f30)
    K.append(C.check_row("k_ref_1", L["k_ref_1"], [] if m30 <= 10 else [{"atom": "tl", "tl": 0, "problem": "a shot of %.1f s in the first 30 s" % m30, "rule": "k_ref_1", "fix": "cut it under 10 s", "route": "cutter", "severity": "fail"}],
                         "first 30 s: %d changes, longest %.1f s (dials: target >= 10 changes)" % (len([s for s in f30]) - 1, m30)))
    low = [(m, n) for m, n in enumerate(full_min) if n <= 2]
    K.append(C.check_row("k_ref_4", L["k_ref_4"], [{"atom": "tl", "tl": m * 60, "problem": "minute %d has %d framing changes" % (m + 1, n), "rule": "k_ref_4", "fix": "cutaways / punch-ins", "route": "cutter",
                          "severity": "fail" if len(low) > 1 else "warn"} for m, n in low], "changes per minute %s" % permin,
                         manual="one deliberate hold before a stunt / 'train with me' is allowed - the agent decides if the only low minute is that"))
    med = float(np.median(full_min)) if full_min else 0
    lastm = permin[-1] * 60.0 / max(1.0, dur - (nmin - 1) * 60) if permin else 0
    lastshot = runs[-1][1] - runs[-1][0]
    it3 = []
    if lastm < 0.5 * med: it3.append({"atom": "tl", "tl": round(dur - 60, 1), "problem": "last minute %.1f changes/min < half of median %.1f" % (lastm, med), "rule": "k_ref_3", "fix": "tighten the outro", "route": "cutter", "severity": "fail"})
    if lastshot > 20: it3.append({"atom": "tl", "tl": round(runs[-1][0], 1), "problem": "final shot %.1f s" % lastshot, "rule": "k_ref_3", "fix": "<= 20 s", "route": "cutter", "severity": "fail"})
    K.append(C.check_row("k_ref_3", L["k_ref_3"], it3, "last minute %.1f/min, median %.1f/min, last shot %.1f s" % (lastm, med, lastshot)))
    flat = []
    for m in range(0, max(0, len(full_min) - 2)):
        w = full_min[m:m + 3]; mu = np.mean(w)
        if mu > 0 and max(abs(x - mu) for x in w) <= 0.15 * mu: flat.append((m, w))
    K.append(C.check_row("k_ref_5", L["k_ref_5"], [{"atom": "tl", "tl": m * 60, "problem": "minutes %d-%d same pace %s" % (m + 1, m + 3, w), "rule": "k_ref_5 (+-15%% over 3 min = flat; first value)",
                          "fix": "fast block after a place change, a slow breath after", "route": "cutter", "severity": "fail"} for m, w in flat], "3-min windows checked: %d" % max(0, len(full_min) - 2)))

    # ---------------- graphics events
    gev, gsrc = [], None
    if P and tl:
        for sp in sorted(glob.glob(P.path("30_elements/gfx/G*/spec.json"))):
            g = json.load(open(sp)); w = (g.get("anchor") or {}).get("word")
            if g.get("retired") or w not in tl.get("words", {}): continue
            s = tl["words"][w][0] + float((g.get("anchor") or {}).get("offset", 0))
            gev.append({"s": s, "e": s + float(g.get("dur", 3)), "text": g["id"] + " " + str(g.get("recipe"))})
        gsrc = "30_elements/gfx + timeline (%d)" % len(gev)
    elif a.scan:
        gev, gsrc = gfx_events_scan(a.scan, dur)
    if gsrc:
        rate = len(gev) / max(1e-6, dur / 60)
        wins = [(t0, sum(1 for e in gev if t0 <= e["s"] < t0 + 60)) for t0 in np.arange(0, max(1, dur - 60) + 1e-6, 10.0)]
        zero = [w for w in wins if w[1] == 0]; many = [w for w in wins if w[1] > 6]
        items = []
        if not 2 <= rate <= 4: items.append({"atom": "gfx", "problem": "%.1f graphics/min overall (DUCK 2-4)" % rate, "rule": "DUCK 2-4/min; d_gfx", "fix": "add/remove graphics", "route": "eb-motion", "severity": "fail"})
        for z in zero[:12]: items.append({"atom": "gfx", "tl": float(z[0]), "problem": "no graphic in %s-%s" % (C.tc(z[0]), C.tc(z[0] + 60)), "rule": "DUCK evenly spread", "fix": "a graphic in this minute", "route": "eb-motion", "severity": "fail"})
        for z in many[:6]: items.append({"atom": "gfx", "tl": float(z[0]), "problem": "%d graphics in %s-%s (cluster > 6/min, MrBeast turning-point peak)" % (z[1], C.tc(z[0]), C.tc(z[0] + 60)), "rule": "RECIPES G2", "fix": "spread them", "route": "eb-motion", "severity": "fail"})
        K.append(C.check_row("k_gfx_density", "Графіка 2-4 на хвилину, рівно по відео", items, "%s: %d events, %.2f/min; empty 60-s windows %d of %d" % (gsrc, len(gev), rate, len(zero), len(wins))))
        w3 = [(t0, sum(1 for e in gev if t0 <= e["s"] < t0 + 180)) for t0 in np.arange(0, max(1, dur - 180) + 1e-6, 30.0)]
        K.append(C.check_row("k_ref_7", L["k_ref_7"], [{"atom": "gfx", "tl": float(t0), "problem": "no graphic/structural marker %s-%s" % (C.tc(t0), C.tc(t0 + 180)), "rule": "k_ref_7", "fix": "marker in this stretch", "route": "eb-motion", "severity": "fail"} for t0, n in w3 if n == 0],
                             "3-min windows (step 30 s): %d, empty %d" % (len(w3), sum(1 for _, n in w3 if n == 0)),
                             manual="structural markers that are not text (dip to black, real sign as chapter) are invisible to the scan - agent checks empty windows on the sheet"))
    else:
        K.append(C.check_row("k_gfx_density", "Графіка 2-4 на хвилину, рівно по відео", [], "", na="no gfx list (no timeline) and no --scan"))
        K.append(C.check_row("k_ref_7", L["k_ref_7"], [], "", na="no gfx list (no timeline) and no --scan"))
    # rhythm: share of cuts on a music beat or a word gap (evidence only)
    beats = []
    if P and P.exists("30_elements/music/music.json"):
        for sp in P.load("30_elements/music/music.json").get("spans", []):
            bg = sp.get("beat_grid")
            if bg and P.exists(bg): beats += (P.load(bg).get("tl_beats") or [])
    rh = None
    if beats and tcuts:
        on = sum(1 for c in tcuts if min(abs(c - b) for b in beats) <= 2 / 30.0); rh = on / len(tcuts)

    # ---------------- sheets for the looking agent
    sheets = {}
    if not a.no_sheets and not os.path.exists(os.path.join(ld, "first3.jpg")):
        ts = list(np.arange(0, dur, 2.0)); pages = [ts[i:i + 60] for i in range(0, len(ts), 60)]
        sheets["contact"] = [sheet(video, p, 10, 320, 180, os.path.join(ld, "sheet_%02d.jpg" % (k + 1))) for k, p in enumerate(pages)]
        sheets["first30"] = sheet(video, list(np.arange(0, min(30, dur), 0.5)), 10, 384, 216, os.path.join(ld, "first30.jpg"))
        sheets["first3"] = sheet(video, [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0], 7, 480, 270, os.path.join(ld, "first3.jpg"))
    if not sheets and os.path.exists(os.path.join(ld, "first3.jpg")):
        sheets = {"contact": sorted(glob.glob(os.path.join(ld, "sheet_*.jpg"))), "first30": os.path.join(ld, "first30.jpg"), "first3": os.path.join(ld, "first3.jpg")}
    lp = os.path.join(ld, "fresh_look.json")
    look = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else {"schema": "fresh-look/1", "made_by": "looking-agent", "video": video,
        "rules": "Answer as a viewer, not as the editor. yes/no + timecodes + one-line reason. maker != critic.",
        "genre_card": "eb genre %s" % (genre or "<genre>"), "answers": {q: None for q, _, _ in QUESTIONS}, "reasons": {q: "" for q, _, _ in QUESTIONS},
        "questions": {q: txt for q, _, txt in QUESTIONS}}
    look.update(sheets=sheets, measured={"changes": len(ch) - 2, "permin": permin, "longest": [round(longest[0], 1), round(longest[1] - longest[0], 1)]})
    json.dump(look, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    neg = {"boring", "unclear"}
    for q, cid, txt in QUESTIONS:
        v = look["answers"].get(q); why = look["reasons"].get(q, "")
        if v is None:
            K.append(C.check_row(cid, L.get(cid, cid), [], "", na="looking agent has not answered (fill %s)" % lp)); continue
        bad = (q in neg and str(v).strip().lower() not in ("none", "no", "false", "")) or (q not in neg and v is False)
        ev = "agent: %s - %s" % (v, why)
        if q == "rhythm" and rh is not None: ev += "; measured cuts on beat %.0f%%" % (100 * rh)
        K.append(C.check_row(cid, L.get(cid, cid), [{"atom": "tl", "problem": "%s: %s %s" % (q, v, why), "rule": cid, "fix": why, "route": "conductor", "severity": "fail"}] if bad else [], ev))
    v, p = C.write_check(out, "c_fresh", "final:" + os.path.basename(video), K, extra={"video": video, "dur": round(dur, 2), "sheets": sheets})
    print("c_fresh", v, p)
    for k in K: print("  %-14s %-4s %s" % (k["id"], k["result"], k["evidence"][:120]))


if __name__ == "__main__":
    main()
