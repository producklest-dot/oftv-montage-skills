#!/usr/bin/env python3
"""Step 4 - build 10_analysis/words.json (words + phrases + flags + duplicate takes) from the ASR cache and the agent's review.

usage: words_build.py <project>            build words.json (merges review if present)
       words_build.py <project> --dump     print phrases for the agent to review (key | lang | flags | text)

Review file (written by the AGENT after reading the dump - grammar/sense is judged by reading, not by a script):
  50_build/cache/analyst/phrase_review.json
  {"phrases": {"F05@12.34": {"grammar_ok": false, "note": "...", "take_of": "F05@3.10" | null, "clarity": 0.6,
                             "flags": ["edge"], "drop": false}},
   "words":   {"F05@12.34": {"fix": "Jaffa", "flags": ["place"]}},       # key = clip@word start (2 decimals)
   "lexicon": {"place": ["Jaffa", ...], "brand": [...], "name": [...]}}
Phrase key = <clip>@<start of its first word, 2 decimals>; stable as long as the ASR cache is not re-run.
Auto flags: filler, stumble (repeated word / cut-off), unclear (conf < 0.40), foreign (lang != en), number, price, swear,
place/brand/name (lexicon). Phrases: split on . ! ? , on pauses > 0.8 s, on language change, max 30 words.
take_of (auto): an earlier phrase (same clip or <= 3 clips away) with >= 5 words and word-sequence similarity >= 0.7
(difflib) -> the earliest such phrase. The review can set or clear it.
Hallucinations are REMOVED from words.json (not flagged): phrase-level loops (>= 6 words, unique/total < 0.35) and every
phrase the review marks "hallucination": true. They are listed in notes.removed_hallucinations.
"""
import difflib, os, re, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import project, sources, cache, jload, MADE_BY

FILLERS = {"um", "uh", "erm", "er", "hmm", "mm", "mhm", "ah", "eh", "uhm", "umm", "uhh"}
SWEARS = {"fuck", "fucking", "fucked", "shit", "shitty", "bitch", "damn", "ass", "asshole", "bullshit", "dick", "crap", "hell", "wtf"}
NUMWORDS = set("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
               "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million half".split())
MONEY = {"shekel", "shekels", "dollar", "dollars", "euro", "euros", "bucks", "nis", "price", "cost", "costs", "paid", "pay", "₪", "$", "€"}
PUNCT_END = re.compile(r"[.!?…]+[\"')\]]*$")


def norm(t):
    return re.sub(r"[^\w'₪$€-]+", "", t.lower()).strip("-'")


def key(f, s):
    return "%s@%.2f" % (f, s)


def near(table, k, tol=1.0):
    """Review entry for key 'F05@12.34'; if the exact key is gone (ASR re-run shifted a start), take the same clip's entry
    within +-tol s. Returns (entry, matched_key)."""
    if k in table: return table[k], k
    f, t = k.split("@"); t = float(t); best = None
    for kk in table:
        ff, tt = kk.split("@")
        if ff == f and abs(float(tt) - t) <= tol and (best is None or abs(float(tt) - t) < abs(float(best.split("@")[1]) - t)):
            best = kk
    return (table[best], best) if best else ({}, None)


def load_all(P):
    rows = []
    for f in sources(P):
        a = jload(cache(P, "asr", f["id"] + ".json"))
        if a is None and "--partial" in sys.argv:
            continue
        if a is None:
            raise SystemExit("ASR cache missing for %s - run transcribe.py first" % f["id"])
        for sg in a["segments"]:
            for w in sg["words"]:
                rows.append(dict(w, f=f["id"], lang=sg["lang"], src=sg["src"]))
    rows.sort(key=lambda r: (r["f"], r["s"]))
    return rows


def build(P, review):
    rows = load_all(P)
    removed = []
    # review-marked hallucinations: the phrase starting at the key word, up to sentence end or a > 0.8 s pause
    drop_idx = set()
    for k, v in (review.get("phrases") or {}).items():
        if not v.get("hallucination"): continue
        f, t0 = k.split("@"); t0 = float(t0)
        idx = [i for i, r in enumerate(rows) if r["f"] == f and abs(r["s"] - t0) <= 0.3]
        if not idx: continue
        i = idx[0]
        while True:
            drop_idx.add(i)
            if PUNCT_END.search(rows[i]["t"]) or i + 1 >= len(rows) or rows[i + 1]["f"] != f or rows[i + 1]["s"] - rows[i]["e"] > 0.8: break
            i += 1
        removed.append(k)
    rows = [r for i, r in enumerate(rows) if i not in drop_idx]
    lex = {k: {x.lower() for x in v} for k, v in (review.get("lexicon") or {}).items()}
    wrev = review.get("words") or {}
    words = []
    for i, r in enumerate(rows):
        tok = r["t"]
        m = re.match(r"^(.*?)([,.!?;:…\"')\]]*)$", tok)
        core, punct = m.group(1), m.group(2)
        n = norm(core)
        flags = []
        if r["lang"] != "en": flags.append("foreign")
        if n in FILLERS: flags.append("filler")
        if n in SWEARS: flags.append("swear")
        if r["p"] < 0.40: flags.append("unclear")
        if re.search(r"\d", n) or n in NUMWORDS: flags.append("number")
        if n in MONEY or "₪" in tok or "$" in tok or "€" in tok: flags.append("price")
        if core.endswith("-"): flags.append("stumble")
        if i and rows[i - 1]["f"] == r["f"] and norm(rows[i - 1]["t"]) == n and n and r["s"] - rows[i - 1]["e"] < 0.6 and n not in {"very", "so", "bye", "no", "yeah", "ha", "really"}:
            flags.append("stumble")
        for cat in ("place", "brand", "name"):
            if n in lex.get(cat, set()) or core.lower() in lex.get(cat, set()): flags.append(cat)
        k = key(r["f"], r["s"])
        wr = wrev.get(k) or near(wrev, k, 0.3)[0]
        flags += [x for x in wr.get("flags", []) if x not in flags]
        words.append({"id": "W%05d" % (i + 1), "f": r["f"], "s": round(r["s"], 3), "e": round(r["e"], 3), "t": core or tok, "punct": punct,
                      "fix": wr.get("fix"), "conf": r["p"], "lang": r["lang"], "flags": flags})
    # money context: a number next to a money word is a price
    for i, w in enumerate(words):
        if "number" in w["flags"]:
            ctx = words[max(0, i - 3):i + 4]
            if any("price" in x["flags"] and x["f"] == w["f"] and "number" not in x["flags"] for x in ctx) and "price" not in w["flags"]:
                w["flags"].append("price")
    # phrases
    phrases, cur = [], []
    def close():
        if cur: phrases.append(list(cur)); cur.clear()
    for i, w in enumerate(words):
        if cur and (w["f"] != cur[-1]["f"] or w["s"] - cur[-1]["e"] > 0.8 or w["lang"] != cur[-1]["lang"] or len(cur) >= 30):
            close()
        cur.append(w)
        if PUNCT_END.search(w["punct"] or "") or PUNCT_END.search(w["t"]):
            close()
    close()
    for ws in list(phrases):
        toks = [norm(x["t"]) for x in ws]
        if len(toks) >= 6 and len(set(toks)) / len(toks) < 0.35:
            removed.append("%s@%.2f (loop)" % (ws[0]["f"], ws[0]["s"])); phrases.remove(ws)
    keep_ids = {x["id"] for ws in phrases for x in ws}
    words = [w for w in words if w["id"] in keep_ids]
    prev = review.get("phrases") or {}
    used_keys = set()
    out, bykey = [], {}
    for j, ws in enumerate(phrases):
        text = " ".join((x["t"] + x["punct"]) for x in ws)
        k = key(ws[0]["f"], ws[0]["s"])
        fl = sorted({fl for x in ws for fl in x["flags"]})
        conf = round(sum(x["conf"] for x in ws) / len(ws), 3)
        pr, used = near(prev, k)
        if used: used_keys.add(used)
        clean = not any(f in fl for f in ("filler", "stumble", "unclear"))
        ph = {"id": "P%03d" % (j + 1), "key": k, "f": ws[0]["f"], "w": [x["id"] for x in ws], "s": ws[0]["s"], "e": ws[-1]["e"],
              "lang": ws[0]["lang"], "text": text, "flags": fl, "take_of": None,
              "quality": {"clean": clean, "grammar_ok": pr.get("grammar_ok"), "clarity": pr.get("clarity", conf), "conf": conf},
              "note": pr.get("note"), "drop": pr.get("drop", False)}
        for extra in pr.get("flags", []):
            if extra not in ph["flags"]: ph["flags"].append(extra)
        if pr.get("grammar_ok") is False and "grammar_error" not in ph["flags"]:
            ph["flags"].append("grammar_error")
        out.append(ph); bykey[k] = ph
    # duplicate takes
    for i, ph in enumerate(out):
        pr, _ = near(prev, ph["key"])
        if "take_of" in pr:
            tgt = near({q["key"]: q for q in out}, pr["take_of"])[0] if pr["take_of"] else None
            ph["take_of"] = tgt["id"] if tgt else None
            ph["take_of_by"] = "review"; continue
        a = [norm(x) for x in ph["text"].split()]
        if len(a) < 5 or ph["lang"] != "en": continue
        for q in out[:i]:
            if q["lang"] != "en" or abs(int(q["f"][1:]) - int(ph["f"][1:])) > 3: continue
            b = [norm(x) for x in q["text"].split()]
            if len(b) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7:
                ph["take_of"] = q["take_of"] or q["id"]; ph["take_of_by"] = "auto"; break
    unused = sorted(k for k in set(prev) - used_keys if not prev[k].get("hallucination"))
    if unused: print("WARNING review entries that matched no phrase:", ", ".join(unused))
    build.removed = removed
    return words, out


def main():
    P = project(sys.argv)
    review = jload(cache(P, "phrase_review.json"), {}) or {}
    words, phrases = build(P, review)
    if "--dump" in sys.argv:
        for ph in phrases:
            print("%s %s %-11s %s %s%s | %s" % (ph["id"], ph["key"], "%.1f-%.1f" % (ph["s"], ph["e"]), ph["lang"],
                                                 ",".join(ph["flags"]), " TAKE_OF " + ph["take_of"] if ph["take_of"] else "", ph["text"]))
        return
    reviewed = sum(1 for p in phrases if p["quality"]["grammar_ok"] is not None)
    P.save("10_analysis/words.json", {"lang": "en", "words": words, "phrases": phrases,
                                      "notes": {"asr": "mlx-whisper large-v3-turbo on RAW audio 16 kHz, no initial prompt, Silero VAD gate, per-segment language id + decode log-prob comparison (accented English vs real foreign speech), hallucination guards", "grammar_scope": "grammar_ok is judged for English phrases only; foreign phrases and pure fillers stay null",
                                                "phrases_reviewed_by_agent": "%d/%d" % (reviewed, len(phrases)),
                                                "removed_hallucinations": getattr(build, "removed", []),
                                                "extra_fields": "word.punct (trailing punctuation), word.lang, phrase.key/f/s/e/lang/text/flags/note/drop, take_of_by"}},
           schema="words/1", made_by=MADE_BY)
    print("words %d, phrases %d (reviewed %d), foreign words %d, takes %d" % (len(words), len(phrases), reviewed,
          sum("foreign" in w["flags"] for w in words), sum(1 for p in phrases if p["take_of"])))


if __name__ == "__main__":
    main()
