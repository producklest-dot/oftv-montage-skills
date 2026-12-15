#!/usr/bin/env python3
"""c_split.py <project> [--evidence DIR]  -> 40_checks/c_split.json   (critic "Розбивка і темп")

Measures the RENDERED overlay (30_elements/subs/subs.mov), not the maker's numbers:
  cue on/off frames = runs of identical glyph masks in the subtitle band; first word onset = critic's own pause-aware energy
  onset on RAW timeline audio (critlib.onsets). Checks (eb critic c_split):
  k_split_0 phrase not torn (name / article+noun / number+unit across a line or cue break = FAIL; dangling preposition = warn)
  k_split_1 reading speed (chars / on-screen s): > 21 FAIL, > 17 warn      [old engine caption_qa.py; Netflix TTSG]
  k_split_2 min duration 0.8 s FAIL (and > 6 s warn)                       [same]
  k_split_3 no orphan word (1-word cue in a longer sentence; 1-word line in a 2-line cue)
  k_split_4 word not shown early: cue appears > 0.20 s before its first word's onset = FAIL, > 0.10 warn
            [0.20 = the old engine's own maximum pre-roll (subtitler.py PREROLL); DUCK note "she" appears too early]
  k_ref_25  every spoken word from the first cue to the last is subtitled; one style; bottom line at one height
  k_ref_26  readable at 480p: line height >= 3.5% H, contour/shadow present, no filled plate (+ agent looks at the jpgs)
  k_ref_27  Q&A question 2-4 s (NA when no cue has kind qa_question)
"""
import argparse, json, os, re, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import critlib as C  # noqa: E402
import os as _os
_EBL = ("en", _os.environ.get("EB_LANG", "en"))  # 2026-11-26: speech language of the project (EB_LANG=es for Spanish-speaking models)

DET = set("a an the my your his her our their its this that these those some any every each no another".split())
DANGLE = set("to of in on at for with from by and but or is are was were i".split())
UNITS = set("shekel shekels nis ₪ dollar dollars $ euro euros € pound pounds £ km kilometres kilometers meters metres kg minutes minute hours hour years year days percent % degrees".split())
NUMW = set("one two three four five six seven eight nine ten twenty thirty forty fifty hundred thousand".split())
STRIP = "¡!¿?.,;:…\"'«»()“”—–"


def nm(t): return t.strip(STRIP).lower().replace("’", "'")
def isnum(t): return bool(re.match(r"^[#$€£₪]?\d[\d.,:/]*%?$", nm(t))) or nm(t) in NUMW


def torn(a, b, multi, fa, fb):
    if re.search(r"[.!?,;:]$", a): return None
    if (nm(a) + " " + nm(b)) in multi: return "name split: %s | %s" % (a, b)
    if nm(a) in DET: return "article/determiner split from its noun: %s | %s" % (a, b)
    if isnum(a) and (nm(b) in UNITS or nm(b).rstrip("s") in UNITS): return "number split from its unit: %s | %s" % (a, b)
    named = {"name", "place", "brand"}
    if named & fa and named & fb and a.strip(STRIP)[:1].isupper() and b.strip(STRIP)[:1].isupper(): return "name split: %s | %s" % (a, b)
    return None


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--evidence"); ap.add_argument("--cache")
    a = ap.parse_args()
    J = C.Proj(a.project, a.cache)
    fps, (W, H) = J.fps, J.size
    ev = a.evidence or J.P.path("40_checks/evidence_c_split"); os.makedirs(ev, exist_ok=True)
    cues = J.subs["cues"]
    multi = {k.lower() for k in C.names()["names"] if " " in k} | {"tel aviv", "only fans", "new york", "dead sea"}
    flags = lambda w: set(J.W[w].get("flags", []))
    rows = J.scan_overlay(scale=4)
    segs = C.segments(rows)
    checks, items = [], {k: [] for k in ["0", "1", "2", "3", "4", "25", "26", "27"]}
    # ---- map measured segments to cues
    mapping_ok = len(segs) == len(cues)
    meas = {}
    for q, s in zip(cues, segs): meas[q["id"]] = (s[0] / fps, s[1] / fps)
    on = J.onsets()
    # k0 torn + k3 orphans (text level, from subs.json lines / cue order)
    for i, q in enumerate(cues):
        toks = q["tok"]; k = 0
        bounds = []
        for li, line in enumerate(q["lines"][:-1]):
            k += len(line.split(" ")); bounds.append((k - 1, k, "line break"))
        for (x, y, what) in bounds:
            r = torn(toks[x]["t"], toks[y]["t"], multi, flags(toks[x]["a"]), flags(toks[y]["a"]))
            if r: items["0"].append({"atom": q["id"], "tl": round(meas.get(q["id"], (0, 0))[0], 2), "problem": "%s (%s)" % (r, what), "severity": "fail", "rule": "r23"})
            elif C and nm(toks[x]["t"]) in DANGLE and not re.search(r"[.!?,;:]$", toks[x]["t"]):
                items["0"].append({"atom": q["id"], "problem": "line ends on '%s' (%s)" % (toks[x]["t"], what), "severity": "warn"})
        if i + 1 < len(cues) and cues[i + 1].get("clip") == q.get("clip"):
            a_, b_ = toks[-1], cues[i + 1]["tok"][0]
            r = torn(a_["t"], b_["t"], multi, flags(a_["a"]), flags(b_["a"]))
            if r: items["0"].append({"atom": q["id"] + "/" + cues[i + 1]["id"], "tl": round(meas.get(cues[i + 1]["id"], (0, 0))[0], 2),
                                    "problem": r + " (cue break)", "severity": "fail", "rule": "r23"})
            elif nm(a_["t"]) in DANGLE and not re.search(r"[.!?,;:]$", a_["t"]):
                items["0"].append({"atom": q["id"], "problem": "cue ends on '%s'" % a_["t"], "severity": "warn"})
        if len(toks) == 1:
            sent_words = len(q["w"])
            nb = (i > 0 and cues[i - 1].get("clip") == q.get("clip")) or (i + 1 < len(cues) and cues[i + 1].get("clip") == q.get("clip"))
            if nb or sent_words > 1: items["3"].append({"atom": q["id"], "problem": "single-word cue '%s'" % toks[0]["t"], "severity": "fail"})
        if len(q["lines"]) == 2 and min(len(l.split(" ")) for l in q["lines"]) == 1:
            items["3"].append({"atom": q["id"], "problem": "one-word line in a 2-line cue: %s" % " | ".join(q["lines"]), "severity": "fail"})
        if len(q["lines"]) > 2 or any(len(l) > 42 for l in q["lines"]):
            items["1"].append({"atom": q["id"], "problem": "more than 2 lines or a line over 42 chars", "severity": "fail"})
    # k1, k2, k4 from measured times
    early_list = []
    for q in cues:
        if q["id"] not in meas: continue
        s, e = meas[q["id"]]; d = e - s; ch = len(q["text"])
        cps = ch / max(d, 0.01)
        if cps > 21: items["1"].append({"atom": q["id"], "tl": round(s, 2), "problem": "%.1f chars/s (%d chars in %.2f s)" % (cps, ch, d), "severity": "fail", "rule": "r23"})
        elif cps > 17: items["1"].append({"atom": q["id"], "tl": round(s, 2), "problem": "%.1f chars/s" % cps, "severity": "warn"})
        if d < 0.8 - 0.5 / fps: items["2"].append({"atom": q["id"], "tl": round(s, 2), "problem": "on screen %.2f s < 0.8" % d, "severity": "fail"})
        elif d > 6.0: items["2"].append({"atom": q["id"], "tl": round(s, 2), "problem": "on screen %.2f s > 6" % d, "severity": "warn"})
        w0 = q["tok"][0]["a"]
        o = on.get(w0); src = "energy onset after pause"
        if o is None: o = J.tl["words"][w0][0]; src = "Whisper start (no clear onset; lenient - Whisper is early)"
        early = o - s
        early_list.append(early); n_fb = locals().get("n_fb", 0) + (src.startswith("Whisper"))
        if early > 0.20: items["4"].append({"atom": q["id"], "tl": round(s, 2), "problem": "cue appears %.0f ms before '%s' is spoken (%s %s)" % (early * 1000, q["tok"][0]["t"], src, C.tc(o)), "severity": "fail", "rule": "c_split k4"})
        elif early > 0.10: items["4"].append({"atom": q["id"], "tl": round(s, 2), "problem": "%.0f ms early" % (early * 1000), "severity": "warn"})
    # k25 coverage + one style + one position
    used = []
    for c in J.a_clips():
        for w, (s, e) in J.tl["words"].items():
            if J.W[w]["f"] == c["f"] and c["tl_s"] - 1e-3 <= s <= c["tl_e"]: used.append((s, w))
    used.sort()
    eng = [w for _, w in used if J.W[w].get("lang", "en") in _EBL and not ({"filler", "foreign"} & flags(w))]
    covered = {w for q in cues for w in q["w"]}
    miss = [w for w in eng if w not in covered]
    if cues:
        first = min(J.tl["words"][q["w"][0]][0] for q in cues); last = max(J.tl["words"][q["w"][-1]][0] for q in cues)
        for w in miss:
            t = J.tl["words"][w][0]
            items["25"].append({"atom": w, "tl": round(t, 2), "problem": "spoken word '%s' has no subtitle%s" % (J.W[w]["t"], " (inside the subtitled span)" if first <= t <= last else ""), "severity": "fail", "rule": "rs73"})
    if not mapping_ok:
        items["25"].append({"problem": "overlay shows %d text segments, subs.json has %d cues (extra = leftover/ghost, fewer = missing)" % (len(segs), len(cues)), "severity": "fail"})
    bots = [r["bot"] for r in rows if r.get("bot") is not None]
    size_px = (J.style.get("position") or {}).get("size_px", H * 0.046)
    spread = (max(bots) - min(bots)) if bots else 0
    if spread > 0.5 * size_px:
        items["25"].append({"problem": "bottom edge of subtitles moves %d px (> half the font size %.0f) - position not constant" % (spread, size_px), "severity": "fail", "rule": "c_onetext"})
    # k26 480p readability (+ jpgs for the agent)
    from PIL import Image
    import subprocess
    mid = [((s0 + s1) // 2) for s0, s1, _ in segs[:3]] + ([(segs[-1][0] + segs[-1][1]) // 2] if segs else [])
    hs, halo_ratio, plate = [], [], []
    for f in mid:
        b = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", J.overlay_path(), "-vf", "select=eq(n\\,%d)" % f, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True).stdout
        if len(b) < W * H * 4: continue
        im = Image.frombytes("RGBA", (W, H), b[:W * H * 4])
        for bgname, bg in (("white", (235, 235, 230)), ("grey", (128, 128, 128))):
            base = Image.new("RGBA", (W, H), bg + (255,)); comp = Image.alpha_composite(base, im).convert("RGB").resize((854, 480), Image.LANCZOS)
            comp.crop((0, 300, 854, 480)).save(os.path.join(ev, "f%05d_480_%s.png" % (f, bgname)))
        A = np.asarray(im)[:, :, 3]; RGB = np.asarray(im)[:, :, :3].astype(float)
        op = A > 200; lum = RGB.mean(axis=2)
        fill = op & (lum > 150); dark = (A > 100) & (lum < 80)
        halo_ratio.append(dark.sum() / max(1, fill.sum()))
        ys = np.nonzero(fill.any(axis=1))[0]
        if len(ys):
            # height of the bottom text line (fill rows, grouped)
            gaps = np.nonzero(np.diff(ys) > 3)[0]
            last_line = ys[gaps[-1] + 1:] if len(gaps) else ys
            hs.append((last_line[-1] - last_line[0] + 1) / H)
            xs = np.nonzero(fill.any(axis=0))[0]
            box = A[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
            plate.append(float((box >= 250).mean()))   # shadow alpha <= ~0.75 -> only glyph+contour or a plate reach 250
    hmin = min(hs) if hs else 0
    if hmin < 0.035: items["26"].append({"problem": "text line height %.1f%% of frame (< 3.5%%) - too small for 480p" % (hmin * 100), "severity": "fail", "rule": "rs74"})
    if halo_ratio and min(halo_ratio) < 0.15: items["26"].append({"problem": "no contour/shadow around the letters (dark/fill ratio %.2f)" % min(halo_ratio), "severity": "fail", "rule": "rs74"})
    if plate and max(plate) > 0.6: items["26"].append({"problem": "filled plate behind text (alpha coverage %.2f of the text box)" % max(plate), "severity": "fail", "rule": "G6"})
    qa = [q for q in cues if q.get("kind") == "qa_question"]
    for q in qa:
        s, e = meas.get(q["id"], (0, 0))
        if not 2.0 <= e - s <= 4.0: items["27"].append({"atom": q["id"], "problem": "Q&A question on screen %.2f s (need 2-4)" % (e - s), "severity": "fail"})

    def res(k): return "FAIL" if any(x.get("severity") == "fail" for x in items[k]) else "PASS"
    E = early_list
    checks = [
        {"id": "k_split_0", "label": "Фраза не рветься", "result": res("0"), "evidence": "%d line breaks + %d cue breaks checked against names dict (%d multi-word), article+noun, number+unit, flagged names" % (sum(len(q["lines"]) - 1 for q in cues), len(cues) - 1, len(multi)), "items": items["0"]},
        {"id": "k_split_1", "label": "Встигаєш прочитати", "result": res("1"), "evidence": "measured on-screen time from overlay pixels; max %.1f chars/s" % max([len(q["text"]) / max(meas[q["id"]][1] - meas[q["id"]][0], .01) for q in cues if q["id"] in meas] or [0]), "items": items["1"]},
        {"id": "k_split_2", "label": "Мінімальна тривалість", "result": res("2"), "evidence": "shortest cue %.2f s" % min([meas[q["id"]][1] - meas[q["id"]][0] for q in cues if q["id"] in meas] or [0]), "items": items["2"]},
        {"id": "k_split_3", "label": "Нема одиноких слів", "result": res("3"), "evidence": "%d cues, %d single-token" % (len(cues), sum(len(q["tok"]) == 1 for q in cues)), "items": items["3"]},
        {"id": "k_split_4", "label": "Слово не з'являється зарано", "result": res("4"), "evidence": "cue appear - first word onset (critic's pause-aware energy onset on RAW audio; %d of %d fell back to the Whisper start = lenient): median %+.0f ms, worst early %.0f ms" % (locals().get("n_fb", 0), len(E), -np.median(E) * 1000 if E else 0, max(E) * 1000 if E else 0), "items": items["4"]},
        {"id": "k_ref_25", "label": "Субтитри стоять на кожній її фразі від першої до останньої, стиль не змінюється посеред відео.", "result": res("25"),
         "evidence": "%d/%d English words covered; %d overlay segments vs %d cues; one style.json (hash %s); bottom edge spread %d px" % (len(eng) - len(miss), len(eng), len(segs), len(cues), J.render.get("style_hash", "?"), spread), "items": items["25"]},
        {"id": "k_ref_26", "label": "Субтитри читаються на кадрі 480p: не тонкі, не дрібні, з контуром чи тінню, без плашки.", "result": res("26"),
         "evidence": "line height %.1f%% H, halo ratio %.2f, plate coverage %.2f; 480p crops %s (agent must look)" % (hmin * 100, min(halo_ratio or [0]), max(plate or [0]), ev), "items": items["26"]},
        {"id": "k_ref_27", "label": "Текст питання в Q&A стоїть 2-4 с і читається повністю до відповіді.", "result": res("27") if qa else "NA", "evidence": "%d Q&A question cues" % len(qa), "items": items["27"]},
    ]
    v = J.P.check("c_split", "subs", checks)
    print("c_split %s" % v)
    for k in checks:
        print("  %-9s %-4s %s" % (k["id"], k["result"], k["evidence"]))
        for it in k["items"]: print("      - [%s] %s %s" % (it.get("severity"), it.get("atom", ""), it["problem"]))


if __name__ == "__main__":
    main()
