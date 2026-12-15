#!/usr/bin/env python3
"""subs_build.py <project> [--dump] [--restyle] [--allow-uncorrected]

Builds 30_elements/subs/subs.json (cues of WORD IDS, no seconds) + style.json for the words the EDL actually uses.

  --dump      print every used sentence with grammar flag / analyst note / low-confidence words, so the AGENT can write
              30_elements/subs/corrections.json (r106: her grammar mistakes stay in the voice, the subtitle is correct
              English as close to her words as possible; r13: slips -> the right word). Nothing is written.
  --restyle   re-derive style.json from 10_analysis/style_pack.json even if it exists (it is otherwise kept, the agent
              may have tuned it).

corrections.json (written by the agent, owned by eb-subber):
  {"phrases": {"P041": {"text": "And all of this breakfast cost me 73 shekels.", "why": "grammar: cost for me -> cost me"}},
   "words":   {"W00501": {"t": "goat's", "why": "ASR God's; 2nd ASR + sense (knafeh, goat cheese)", "evidence": "..."}}}
  phrase keys may also be a word span "W00194-W00203". A correction applies only when the whole phrase is in the EDL.
Exit 3 = a used phrase has grammar_ok false and no correction (r106 needs one) unless --allow-uncorrected.
"""
import argparse, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sublib as L  # noqa: E402
import os as _os
_EBL = ("en", _os.environ.get("EB_LANG", "en"))  # 2026-11-26: speech language of the project (EB_LANG=es for Spanish-speaking models)


def derive_style(cx, restyle=False):
    old = cx.load("style.json", default={})
    pack = cx.P.load("10_analysis/style_pack.json", default={})
    ps = pack.get("subs") or {}
    src_hash = L.sha(ps)
    if old and not restyle and old.get("from_pack_hash") == src_hash: return old
    prof = cx.P.load("10_analysis/profile.json", default={})
    dsubs = ((prof.get("dials") or {}).get("d_subs") or {}).get("value", "")
    font = ps.get("font") or "library/fonts/rubik/Rubik[wght].ttf"
    W, H = cx.size
    st = {
        "font": font, "family": ps.get("family", "Rubik"), "weight": int(ps.get("weight", 600)),
        "emph_weight": min(900, int(ps.get("weight", 600)) + 200),
        "size_pct_h": float(ps.get("size_pct_h", 4.6)),
        "line_gap": 1.18,
        "baseline_y_pct": float(ps.get("y_pct", 88)),
        "colour": (pack.get("palette") or {}).get("text", "#ffffff"),
        "highlight": ps.get("highlight") or (pack.get("palette") or {}).get("accent", "#ffd400"),
        # rs74: contour AND shadow, never a filled plate (G6). The pack proposed outline 0 -> raised to a thin contour
        # (2.5 px at 1080p) after the 480p look; shadow kept from the pack.
        "outline": {"px_1080": max(2.5, float(ps.get("outline_px", 0) or 0)), "colour": (ps.get("shadow") or {}).get("colour", "#000000"), "alpha": 0.85},
        "shadow": {"blur_px_1080": float((ps.get("shadow") or {}).get("blur_px", 8)), "alpha": float((ps.get("shadow") or {}).get("alpha", 0.7)),
                   "colour": (ps.get("shadow") or {}).get("colour", "#000000"), "dy_em": 0.04},
        "plate": None,
        "case": ps.get("case", "sentence"),
        "hl_mode": "word",            # the spoken word changes colour (karaoke by word); "none" disables
        "emph_flags": L.EMPH_FLAGS_DEFAULT,
        "emph_mode": "weight",        # emphasised words are drawn heavier (colour stays free for the highlight)
        "emoji": False,               # travel/calm profile: no emoji (the font has none; rendering refuses emoji)
        "max_lines": L.MAX_LINES, "max_chars": L.MAX_LINE,
        "position": {"anchor": "bottom_center", "fixed": True},
        "profile_d_subs": dsubs,
        "from_pack_hash": src_hash,
    }
    if "капс" in dsubs.lower() or "caps" in dsubs.lower(): st["case"] = "upper"
    # band = the area the subtitles may use (2 lines + shadow); eb-motion / eb-screen-critics read position.y0/y1
    from PIL import ImageFont
    size = round(H * st["size_pct_h"] / 100)
    f = ImageFont.truetype(L.font_path(font), size)
    asc, desc = f.getmetrics()
    lh = size * st["line_gap"]; base = H * st["baseline_y_pct"] / 100
    pad = st["shadow"]["blur_px_1080"] * H / 1080 * 2 + st["outline"]["px_1080"] * H / 1080
    y0 = base - lh - asc - pad; y1 = base + desc + pad + size * st["shadow"]["dy_em"]
    st["position"].update({"y0": round(y0 / H, 4), "y1": round(min(1.0, y1 / H), 4), "y0_px": int(y0), "y1_px": int(math.ceil(y1)),
                           "baseline_px": int(round(base)), "line_h_px": round(lh, 1), "size_px": size})
    cx.save("style.json", st, "subs_style/1")
    return st


def sentences(cx, fixes, corr):
    """per A clip: list of sentence dicts {phrase, words:[ids], spoken:[(wid, text)], tokens:[{'t','a'}], said, corrected}"""
    ph_of = {}
    for p in cx.wj["phrases"]:
        for w in p["w"]: ph_of[w] = p["id"]
    phrases = {p["id"]: p for p in cx.wj["phrases"]}
    spans = {}
    for k, v in (corr.get("phrases") or {}).items():
        if "-" in k and k.startswith("W"): a, b = k.split("-"); spans[(a, b)] = v
    out, problems = [], []
    for row, ids in cx.used_words():
        groups = []
        for w in ids:
            ww = cx.W[w]
            if ww.get("lang", "en") not in _EBL or "filler" in ww.get("flags", []) or "foreign" in ww.get("flags", []): continue
            pid = ph_of.get(w)
            if groups and groups[-1]["phrase"] == pid: groups[-1]["words"].append(w)
            else: groups.append({"phrase": pid, "words": [w], "clip": row["id"]})
        for g in groups:
            g["spoken"] = [(w, L.display_word(cx, w, fixes)) for w in g["words"]]
            g["said"] = " ".join(L.display_word(cx, w, fixes, raw=True) for w in g["words"])
            p = phrases.get(g["phrase"])
            full = p is not None and list(p["w"]) == [w for w in p["w"] if w in g["words"]] and set(p["w"]) <= set(g["words"])
            c = (corr.get("phrases") or {}).get(g["phrase"]) if full else None
            if c is None:
                for (a, b), v in spans.items():
                    if g["words"][0] == a and g["words"][-1] == b: c = v
            if c:
                g["tokens"] = L.align_tokens(g["spoken"], c["text"].split())
                g["corrected"] = " ".join(t for _, t in g["spoken"]) != c["text"]; g["why"] = c.get("why", "")
            else:
                g["tokens"] = [{"t": t, "a": w} for w, t in g["spoken"]]; g["corrected"] = False
                if p is not None and (p.get("quality") or {}).get("grammar_ok") is False:
                    problems.append("%s (%s) grammar_ok=false, no correction: %s" % (g["phrase"], g["clip"], g["said"]))
            out.append(g)
    return out, problems


def split_run(toks, T, names2, flagsof):
    """DP over cue boundaries inside one run of tokens. Returns list of (i, j) slices."""
    n = len(toks)
    texts = [t["t"] for t in toks]

    def cue_cost(i, j):
        tt = texts[i:j]
        lines = L.split_lines(tt, names2, [flagsof(toks[k]["a"]) for k in range(i, j)])
        if lines is None: return math.inf, None
        s = T[toks[i]["a"]][0]; e = T[toks[j - 1]["a"]][1]
        if any(toks[k]["a"] == toks[k - 1]["a"] for k in [j] if 0 < k < n): return math.inf, None   # never split a highlight group
        chars = len(" ".join(tt)); d = max(e - s + L.LINGER, 0.05)
        c = 12.0                                             # every cue costs: prefer fewer, fuller cues
        cps = chars / d
        c += 60 if cps > L.CPS_HARD else 15 if cps > L.CPS else 0
        if d < L.MIN_DUR: c += 25
        if e - s > L.MAX_DUR: c += 40
        if len(lines) == 2: c += 10
        if e - s > 4.0: c += (e - s - 4.0) * 8                # long karaoke cues are heavy to follow
        if j - i == 1 and n > 1: c += 80                    # orphan word
        if chars < 20 and n > 1: c += 10
        if j < n:
            bc = L.break_cost(texts[j - 1], texts[j], names2, flagsof(toks[j - 1]["a"]), flagsof(toks[j]["a"]))
            if bc == math.inf: return math.inf, None
            gap = T[toks[j]["a"]][0] - e
            c += bc - (15 if gap >= L.PAUSE_RUN else 5 if gap >= 0.3 else 0)
        return c, lines

    best = [math.inf] * (n + 1); best[0] = 0.0; back = [None] * (n + 1)
    for j in range(1, n + 1):
        for i in range(max(0, j - 16), j):
            if best[i] == math.inf: continue
            c, _ = cue_cost(i, j)
            if best[i] + c < best[j]: best[j] = best[i] + c; back[j] = i
    if best[n] == math.inf:            # fallback: greedy by line length, still never inside a protected pair
        out, i = [], 0
        while i < n:
            j = i + 1
            while j < n and len(" ".join(texts[i:j + 1])) <= L.MAX_LINE * 2: j += 1
            out.append((i, j)); i = j
        return out
    out, j = [], n
    while j > 0: i = back[j]; out.append((i, j)); j = i
    return out[::-1]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--dump", action="store_true")
    ap.add_argument("--restyle", action="store_true"); ap.add_argument("--allow-uncorrected", action="store_true")
    a = ap.parse_args()
    cx = L.Ctx(a.project)
    corr = cx.load("corrections.json", default={"phrases": {}, "words": {}})
    fixes = corr.get("words") or {}
    sents, problems = sentences(cx, fixes, corr)
    if a.dump:
        phrases = {p["id"]: p for p in cx.wj["phrases"]}
        for g in sents:
            p = phrases.get(g["phrase"]) or {}
            q = p.get("quality") or {}
            low = [cx.W[w]["t"] + "(%.2f)" % cx.W[w].get("conf", 1) for w in g["words"] if cx.W[w].get("conf", 1) < 0.6]
            print("%-5s %-5s grammar_ok=%-5s %s" % (g["clip"], g["phrase"], q.get("grammar_ok"), "CORRECTED" if g["corrected"] else ""))
            print("   SAID: " + g["said"])
            if g["corrected"]: print("   SUB : " + " ".join(t["t"] for t in g["tokens"]))
            if p.get("note"): print("   NOTE: " + p["note"])
            if low: print("   LOW CONF: " + ", ".join(low))
            print("   WORDS: " + " ".join("%s=%s" % (w, cx.W[w]["t"]) for w in g["words"]))
        if problems: print("\nNEED A CORRECTION (r106):\n  " + "\n  ".join(problems))
        return
    if problems and not a.allow_uncorrected:
        print("STOP - r106: these used phrases have grammar mistakes and no correction in corrections.json:\n  " + "\n  ".join(problems))
        sys.exit(3)
    style = derive_style(cx, a.restyle)
    names2 = L.multiword_names()
    flagsof = lambda w: tuple(cx.W[w].get("flags", []))
    allw = [w for g in sents for w in g["words"]]
    T = L.word_times(cx, allw)
    old = cx.load("subs.json", default={"cues": [], "retired": []})
    old_by_w = {tuple(q["w"]): q["id"] for q in old["cues"]}
    used_ids = [q["id"] for q in old["cues"]] + old.get("retired", [])
    # runs = sentences of one clip glued (a cue may hold two short sentences of the same clip)
    runs = {}
    for g in sents: runs.setdefault(g["clip"], []).append(g)
    cues = []
    for clip, gs in runs.items():
        toks, owner = [], []
        for gi, g in enumerate(gs):
            for t in g["tokens"]: toks.append(dict(t)); owner.append(gi)
        for i, j in split_run(toks, T, names2, flagsof):
            part = toks[i:j]
            anchors = [t["a"] for t in part]
            gis = sorted(set(owner[i:j]))
            # spoken words covered = every word of the involved sentences between first and last anchor (incl. dropped)
            ws = [w for gi in gis for w in gs[gi]["words"]]
            lo, hi = ws.index(anchors[0]), ws.index(anchors[-1])
            if j == len(toks): hi = len(ws) - 1
            if i == 0: lo = 0
            w_ids = ws[lo:hi + 1]
            # words dropped from the text that sit between this cue and the next stay with this cue
            texts = [t["t"] for t in part]
            if style.get("case") == "upper": texts = [t.upper() for t in texts]
            lines = L.split_lines(texts, names2, [flagsof(x) for x in anchors]) or [" ".join(texts)]
            emph_set = set(style.get("emph_flags", []))
            for t in part:
                fl = set(cx.W[t["a"]].get("flags", []))
                t["e"] = 1 if (fl & emph_set and L.norm(t["t"]) == L.norm(L.display_word(cx, t["a"], fixes))) or L.is_number(t["t"]) else 0
            said = " ".join(L.display_word(cx, w, fixes, raw=True) for w in w_ids)
            text = " ".join(texts)
            qid = old_by_w.get(tuple(w_ids)) or L.ebio.new_id("Q", used_ids)
            used_ids.append(qid)
            cues.append({"id": qid, "w": w_ids, "said": said, "text": text, "lines": lines,
                         "emph": sorted({t["a"] for t in part if t["e"]}), "tok": [{"t": x, "a": t["a"], "e": t["e"]} for x, t in zip(texts, part)],
                         "phrase": ",".join(gs[gi]["phrase"] or "-" for gi in gis), "corrected": [L.norm(x) for x in said.split()] != [L.norm(x) for x in text.split()],
                         "clip": clip})
    # cover the gaps: every spoken word id belongs to exactly one cue (dropped words between cues -> previous cue)
    seen = set(w for q in cues for w in q["w"])
    for g in sents:
        for w in g["words"]:
            if w not in seen:
                q = max((q for q in cues if q["clip"] == g["clip"] and q["w"][0] <= w), key=lambda q: q["w"][0], default=None)
                if q: q["w"] = sorted(q["w"] + [w]); seen.add(w)
    retired = sorted(set(old.get("retired", [])) | ({q["id"] for q in old["cues"]} - {q["id"] for q in cues}))
    data = {"cues": cues, "retired": retired, "lang": "en",
            "rules": {"max_lines": L.MAX_LINES, "max_chars": L.MAX_LINE, "cps": L.CPS, "cps_hard": L.CPS_HARD, "min_dur": L.MIN_DUR,
                      "max_dur": L.MAX_DUR, "source": "old engine caption_qa.py + Netflix English TTSG; DUCK notes (torn names)"},
            "edl_sha1": L.ebio.hashlib.sha1(open(cx.P.path("20_plan/edl.json"), "rb").read()).hexdigest()[:16]}
    cx.save("subs.json", data, "subs/1")
    tm = {r["id"]: r for r in L.cue_timing(cx, cues)}
    for q in cues:
        r = tm[q["id"]]; d = r["e"] - r["s"]
        print("%s %5.2f-%5.2f %4.1fcps %s%s" % (q["id"], r["s"], r["e"], len(q["text"]) / max(d, .01), " | ".join(q["lines"]),
                                            "   [corrected; said: %s]" % q["said"] if q["corrected"] else ""))
    print("%d cues, %d corrected, style %s" % (len(cues), sum(q["corrected"] for q in cues), cx.rel("style.json")))


if __name__ == "__main__":
    main()
