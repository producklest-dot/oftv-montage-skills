#!/usr/bin/env python3
"""c_picword.py <project> [--sheets-only]  - critic c_picword (picture = words) -> 40_checks/c_picword.json

Picture-vs-words cannot be scored by a script. This script (1) makes one SHEET per B clip and per long uncovered talk
span: 3 frames + the exact words spoken under it + shot descriptions -> 50_build/cache/cut-critics/picword/*.jpg,
(2) writes/keeps the review file 50_build/cache/cut-critics/picword_review.json, which the LOOKING AGENT (not the cutter)
fills: {"clips": {"C010": {"match": true|false, "organic": true|false, "why": "..."}}, "explain": {"C004": {"ok": true, "why": ".."}}},
(3) compiles verdicts + the automatic checks into the report. A B clip without a verdict = FAIL ("nobody looked")."""
import sys, os, re
from critlib import *  # noqa

STOP = set("the a an and or but to of in on at for with this that it's its is are was were be been i you we she he they my your our "
           "me him her them so very just like really some something else what when where here there now right also more much many "
           "will can could would do did does have has had not no yes go going get got come came see saw show".split())
FOODISH = re.compile(r"\b(knafe|knafeh|shakshuka|hummus|falafel|pastry|cake|coffee|bread|salad|ice cream|pancake|pita|burger|wine|beer|cat|dog|bird|camel|fish)\b", re.I)


def toks(t): return {w for w in re.findall(r"[a-z]+", t.lower()) if len(w) > 3 and w not in STOP}


def sheet(P, X, path, frames, title, lines):
    import cv2
    from PIL import Image, ImageDraw, ImageFont
    ims = [cv2.cvtColor(cv2.resize(f, (480, 270)), cv2.COLOR_BGR2RGB) for f in frames if f is not None]
    W = 480 * max(1, len(ims)); H = 270 + 26 * (len(lines) + 1) + 10
    im = Image.new("RGB", (W, H), (20, 20, 20))
    for i, a in enumerate(ims): im.paste(Image.fromarray(a), (480 * i, 0))
    d = ImageDraw.Draw(im)
    try: fnt = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 18)
    except Exception: fnt = None
    d.text((8, 274), title, fill=(255, 220, 0), font=fnt)
    for i, l in enumerate(lines): d.text((8, 300 + 26 * i), l[:150], fill=(255, 255, 255), font=fnt)
    im.save(path, quality=85)


def main():
    P = project(sys.argv); X = Ctx(P); only_sheets = "--sheets-only" in sys.argv
    rp = cache(P, "picword_review.json"); R = jload(rp, {"clips": {}, "explain": {}, "_how": "filled by the looking agent (maker != critic)"})
    d = os.path.dirname(cache(P, "picword", "x"))
    K = {k: [] for k in ["k_picword_0", "k_picword_1", "k_picword_2", "k_picword_3", "k_picword_y0", "k_ref_20", "k_ref_21", "k_ref_22", "k_ref_23", "k_ref_24", "k_ref_62"]}
    ev = {k: "" for k in K}
    # ---- B clips: sheets + verdicts
    for b in X.B:
        c = X.ec[b["id"]]; rs = b.get("raw", [c.get("s") or 0.0])[0]; dur = b["tl_e"] - b["tl_s"]
        fr = [frame(P, X.S, c["f"], rs + dur * k, c.get("punch")) for k in (0.15, 0.5, 0.85)]
        said = X.text_between(b["tl_s"], b["tl_e"]); ctx = X.text_between(b["tl_s"] - 1.5, b["tl_e"] + 1.5)
        shB = X.shot_of(b["id"], rs + dur / 2) or {}; shA = X.shot_of(b.get("over")) or {}
        path = os.path.join(d, "%s.jpg" % b["id"])
        sheet(P, X, path, fr, "%s  B-roll %s %s @%s  over %s" % (b["id"], c["f"], c.get("shot") or "", tc(b["tl_s"]), b.get("over")),
              ["SAID UNDER IT: \"%s\"" % said, "context: \"%s\"" % ctx, "B shot: %s (%s)" % (shB.get("desc", "?"), shB.get("place", "")),
               "A shot: %s" % shA.get("desc", "?"), "cutter note: %s" % c.get("note", "")])
        R["clips"].setdefault(b["id"], {"match": None, "organic": None, "why": ""})
        auto = toks(said) & toks(shB.get("desc", "") + " " + shB.get("place", ""))
        v = R["clips"][b["id"]]
        if v.get("match") is None:
            K["k_picword_0"].append({"atom": b["id"], "tl": b["tl_s"], "problem": "nobody looked yet: open %s (word overlap hint: %s)" % (os.path.relpath(path, P.root), sorted(auto) or "none"), "rule": "r38"})
        elif v["match"] is False:
            K["k_picword_0"].append({"atom": b["id"], "tl": b["tl_s"], "problem": "picture does not show what she says: %s" % v.get("why"), "rule": "r38"})
        if v.get("organic") is False:
            K["k_picword_3"].append({"atom": b["id"], "tl": b["tl_s"], "problem": "not organic: %s" % v.get("why"), "rule": "r38"})
        elif v.get("organic") is None:
            K["k_picword_3"].append({"atom": b["id"], "tl": b["tl_s"], "problem": "organic not judged", "rule": "r38"})
    ev["k_picword_0"] = ev["k_picword_3"] = "%d B clips, sheets in %s, verdicts from %s: %s" % (len(X.B), os.path.relpath(d, P.root), os.path.relpath(rp, P.root),
        "; ".join("%s match=%s organic=%s %s" % (k, v.get("match"), v.get("organic"), v.get("why", "")[:80]) for k, v in R["clips"].items() if k in X.pos))
    # ---- consecutive inserts duplicating each other
    Bs = sorted(X.B, key=lambda b: b["tl_s"])
    for a, b in zip(Bs, Bs[1:]):
        ca, cb = X.ec[a["id"]], X.ec[b["id"]]
        if b["tl_s"] - a["tl_e"] < 5 and (ca["f"] == cb["f"] or (ca.get("shot") and ca.get("shot") == cb.get("shot"))):
            K["k_picword_1"].append({"atom": "%s,%s" % (a["id"], b["id"]), "tl": b["tl_s"], "problem": "next insert repeats the same footage within 5 s", "rule": "k_picword_1"})
    ev["k_picword_1"] = "%d neighbouring B pairs compared (same raw file/shot within 5 s)" % max(0, len(Bs) - 1)
    # ---- stickers / AI / stock / numbers (exist only after motion; at EDL stage usually NA)
    gfx = []
    gd = P.path("30_elements/gfx")
    for g in (sorted(os.listdir(gd)) if os.path.isdir(gd) else []):
        sp = os.path.join(gd, g, "spec.json")
        if os.path.exists(sp): gfx.append(jload(sp))
    ins = []
    idir = P.path("30_elements/inserts")
    for f in (sorted(os.listdir(idir)) if os.path.isdir(idir) else []):
        if f.endswith(".json"): ins.append(jload(os.path.join(idir, f)))
    stick = [g for g in gfx if "sticker" in str(g.get("recipe", ""))]
    for g in stick:
        said = X.text_between(*(lambda t: (t - 1, t + g.get("dur", 3) + 1))(X.tl["words"].get((g.get("anchor") or {}).get("word"), [0])[0]))
        if not toks(said) & toks(json.dumps(g.get("text", {}))): K["k_picword_2"].append({"atom": g["id"], "tl": None, "problem": "sticker '%s' vs words '%s' - agent check" % (g.get("text"), said), "rule": "k_picword_2"})
    ev["k_picword_2"] = "%d sticker graphics" % len(stick)
    for i in ins:
        if str(i.get("kind", "")).startswith("ai") and i.get("depicts_model"): K["k_picword_y0"].append({"atom": i["id"], "tl": None, "problem": "AI insert depicts the model", "rule": "ai_none"})
        if i.get("kind") in ("stock", "ai_image", "ai_video") and not (R.get("inserts", {}).get(i["id"], {}).get("match")):
            K["k_ref_23"].append({"atom": i["id"], "tl": None, "problem": "stock/AI insert not confirmed to match the real place/thing (agent)", "rule": "rs20"})
    ev["k_picword_y0"] = ev["k_ref_23"] = "%d inserts (30_elements/inserts)" % len(ins)
    nums = [g for g in gfx if re.search(r"\d", json.dumps(g.get("text", {})))]
    for g in nums:
        if not g.get("facts"): K["k_ref_21"].append({"atom": g["id"], "tl": None, "problem": "number on screen without a source (facts[])", "rule": "rs21"})
    ev["k_ref_21"] = "%d graphics with numbers" % len(nums)
    # ---- dishes/animals named on screen at first appearance (needs graphics; at EDL stage = handoff list)
    named = set()
    for s0, e0, cid, tr in X.visible_segments():
        sh = X.shot_of(cid) or {}; m = FOODISH.findall((sh.get("desc", "") + " " + X.text_between(s0, e0)))
        for thing in m:
            if thing.lower() not in named:
                named.add(thing.lower())
                has = any(thing.lower() in json.dumps(g.get("text", {})).lower() for g in gfx)
                if not has: K["k_ref_22"].append({"atom": cid, "tl": round(s0, 3), "problem": "first appearance of '%s' - no name card yet (motion)" % thing, "rule": "rs37", "doubt": not gfx})
    ev["k_ref_22"] = "first appearances found: %s; graphics present: %d" % (sorted(named), len(gfx))
    # ---- explanation on a static face > 4 s / proof detail every 40 s
    usable_broll = [s for s in X.SH.values() if s.get("usable") and s.get("kind") in ("broll", "detail", "wide", "drone", "pov")]
    segs = [s for s in X.visible_segments() if s[3] == "A"]
    longest = 0
    for s0, e0, cid, tr in segs:
        L = e0 - s0; longest = max(longest, L)
        if L > EXPLAIN_STATIC_MAX:
            said = X.text_between(s0, e0); tk = toks(said)
            sugg = [s["id"] for s in usable_broll if tk & toks(s.get("desc", "") + " " + s.get("place", ""))][:5]
            R["explain"].setdefault(cid, {"ok": None, "why": ""}) if sugg else None
            v = R["explain"].get(cid, {})
            if sugg and v.get("ok") is None:
                path = os.path.join(d, "explain_%s.jpg" % cid); c = X.ec[cid]; r = X.pos[cid]
                sheet(P, X, path, [frame(P, X.S, c["f"], r["raw"][0] + (s0 - r["tl_s"]) + L * k, c.get("punch")) for k in (0.1, 0.5, 0.9)],
                      "%s static talk %.1f s @%s" % (cid, L, tc(s0)), ["SAID: \"%s\"" % said, "footage that may show it: %s" % ", ".join("%s %s" % (i, X.SH[i]["desc"][:40]) for i in sugg)])
                K["k_ref_20"].append({"atom": cid, "tl": round(s0, 3), "problem": "%.1f s on her face while she explains (%s); footage exists: %s - agent decides (sheet %s)" % (L, said[:60], sugg, os.path.relpath(path, P.root)), "rule": "rs31"})
            elif v.get("ok") is False:
                K["k_ref_20"].append({"atom": cid, "tl": round(s0, 3), "problem": "explanation on a static face: %s" % v.get("why"), "rule": "rs31"})
        if L > DETAIL_EVERY: K["k_ref_24"].append({"atom": cid, "tl": round(s0, 3), "problem": "%.0f s talk without any cutaway/detail" % L, "rule": "rs32"})
    ev["k_ref_20"] = "uncovered talk pieces > %.0f s whose words match usable b-roll descriptions; verdicts: %s" % (EXPLAIN_STATIC_MAX, R.get("explain"))
    ev["k_ref_24"] = "longest uncovered talk piece %.1f s (limit %.0f s)" % (longest, DETAIL_EVERY)
    ev["k_ref_62"] = "genre %s" % P.load("10_analysis/profile.json", default={}).get("genre")
    jsave(rp, R)
    if only_sheets: print("sheets in", d, "- fill", rp); return
    labels = dict(zip(K, ["Кадр відповідає словам", "Вставка не дублює наступну", "Стікер про те, що вона каже", "Вставка органічна", "ШІ-вставка не зображає саму модель",
                          "Пояснення не стоїть на статичному лиці довше ~4 с", "Кожна цифра на екрані має джерело", "Тварина, вправа, крок, страва названі на екрані при першій появі",
                          "Сток чи ШІ-вставка збігається з реальним місцем", "Деталь-доказ щонайменше раз на 40 с", "На виставці кожен предмет підписаний"]))
    checks = []
    for k in K:
        res = "FAIL" if [i for i in K[k] if not i.get("doubt")] else "PASS"
        if k == "k_picword_2" and not stick: res = "NA"
        if k in ("k_picword_y0", "k_ref_23") and not ins: res = "NA"
        if k == "k_ref_21" and not nums: res = "NA"
        if k == "k_ref_22" and not gfx: res = "NA"; ev[k] += " - no graphics yet: items are a handoff list for motion; re-run on the final"
        if k == "k_ref_62" and "exhib" not in ev[k] and "car" not in ev[k]: res = "NA"
        if k == "k_picword_1" and len(Bs) < 2: res = "NA"
        checks.append({"id": k, "label": labels[k], "result": res, "evidence": ev[k], "items": K[k]})
    write(P, "c_picword", checks)


if __name__ == "__main__":
    main()
