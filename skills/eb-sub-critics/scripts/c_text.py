#!/usr/bin/env python3
"""c_text.py dump|verdict <project>   (critic "Редактор тексту")

The AGENT is the reader; this script only forces the reading to be complete and sentence-by-sentence and adds the
measurable parts.
  dump     second, independent transcription of every cue's audio span (faster-whisper medium int8, CPU - a different
           model family than the analyst's mlx large-v3-turbo) + automatic flags, then prints the WHOLE subtitle text as
           sentences in order: SAID (ASR as heard) / SUBTITLE / 2ND ASR / flags. Writes 40_checks/c_text_dump.json and a
           review template 40_checks/c_text_review.todo.json.
  verdict  reads 40_checks/c_text_review.json written by the agent and writes 40_checks/c_text.json.
Review format (one entry per sentence; every cue must be inside a sentence; stale review = different subs_sha):
  {"subs_sha": "...", "sentences": [{"cues": ["Q001","Q002"], "meaning": "<your paraphrase of what she means>",
     "grammar": "ok|bad", "sense": "ok|bad", "close": "ok|bad|na", "invention": "none|<what>", "note": ""}],
   "resolve": {"Q008:goat's": "keep - 2nd ASR says goat's, knafeh is goat-cheese pastry"}}
  "meaning" is mandatory (>= 4 words): if you cannot paraphrase a sentence, its sense is bad (DUCK: "who checked the
  logic of the sentences?"). Every flag listed under RESOLVE must get an answer.
Checks: k_text_0 grammar, k_text_1 sense, k_text_2 words recognised (2nd ASR disagreements resolved), k_text_3 names
(names.json + flagged names), k_text_4 prices with currency, k_text_y0 corrected text = correct English, her meaning,
close to her words, no invention (r106), k_ref_28 subtitles checked against the spoken words.
"""
import argparse, difflib, json, os, re, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import critlib as C  # noqa: E402

STRIP = "¡!¿?.,;:…\"'«»()“”—–"
FUNC = set("""a an the to of in on at for with from by and but or so is are was were be been am i me my you your it its it's
we our they them he she his her this that these those there here do does did have has had will would can could not no yes
very really just also too as if than then because what which who when where how all some any more most much many one
like oh okay ok well""".split())
NUM_RE = re.compile(r"\d")


def nm(t): return t.strip(STRIP).lower().replace("’", "'")


def toks(s): return [nm(t) for t in s.split() if nm(t)]


def stem(t): return re.sub(r"'s$", "", nm(t))


def second_asr(J, cues):
    path = os.path.join(J.cache, "asr2_medium.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    need = []
    for q in cues:
        s = J.tl["words"][q["w"][0]][0] - 0.15; e = J.tl["words"][q["w"][-1]][1] + 0.20
        key = "%.3f-%.3f" % (s, e)
        q["_asr_key"] = key
        if key not in cache: need.append((key, s, e))
    if need:
        from faster_whisper import WhisperModel
        y = J.timeline_audio()
        m = WhisperModel("medium", device="cpu", compute_type="int8", cpu_threads=4)
        for key, s, e in need:
            seg = y[max(0, int(s * C.SR)):int(e * C.SR)]
            out, _ = m.transcribe(seg.astype(np.float32), language="en", beam_size=5, condition_on_previous_text=False, vad_filter=False)
            cache[key] = " ".join(x.text.strip() for x in out).strip()
        json.dump(cache, open(path, "w"), indent=1, ensure_ascii=False)
    return {q["id"]: cache[q["_asr_key"]] for q in cues}


def flags_for(J, q, asr2, N):
    out = []
    text = q["text"]; T = text.split()
    low = {nm(k): k for k in N["names"]}
    wrong = {}
    for canon, forms in N["names"].items():
        for f in forms: wrong[f.lower()] = canon
    # names: wrong forms (single tokens and bigrams), and canonical spelling/case
    for i, t in enumerate(T):
        for cand in ([t] + ([t + " " + T[i + 1]] if i + 1 < len(T) else [])):
            c = cand.strip(STRIP)
            if c.lower() in wrong and c not in N["names"]:
                out.append({"kind": "name", "severity": "fail", "key": "%s:%s" % (q["id"], c), "problem": "'%s' looks like a misspelling of '%s'" % (c, wrong[c.lower()])})
        c = t.strip(STRIP)
        if nm(c) in low and c != low[nm(c)] and " " not in low[nm(c)] and not (c.lower() == low[nm(c)].lower() and i == 0 and low[nm(c)][0].islower()):
            if c.lower() == low[nm(c)].lower() and c[0].isupper() and low[nm(c)][0].islower() and i == 0: continue
            out.append({"kind": "name", "severity": "fail", "key": "%s:%s" % (q["id"], c), "problem": "'%s' should be written '%s'" % (c, low[nm(c)])})
    parts = {p for k in N["names"] if " " in k for p in k.lower().split()}
    for t in q["tok"]:
        fl = set(J.W[t["a"]].get("flags", []))
        if fl & {"name", "place", "brand"} and stem(t["t"]) not in low and nm(t["t"]) not in FUNC and stem(t["t"]) not in parts:
            out.append({"kind": "name_unknown", "severity": "resolve", "key": "%s:%s" % (q["id"], t["t"].strip(STRIP)), "problem": "name '%s' not in names.json - verify the spelling (2 sources) or add it" % t["t"].strip(STRIP)})
    # prices
    nums = [t for t in T if NUM_RE.search(t) or nm(t) in C.__dict__.get("NUMW", set())]
    ctx = any(nm(t) in N["price_context"] for t in T) or any("price" in J.W[t["a"]].get("flags", []) for t in q["tok"])
    cur = any(nm(t) in N["currency_words"] or any(s in t for s in "$€£₪") for t in T)
    if nums and ctx and not cur:
        out.append({"kind": "price", "severity": "fail", "key": "%s:price" % q["id"], "problem": "price without currency: '%s'" % text})
    # 2nd ASR disagreement (content words only)
    A, B = toks(text), toks(asr2)
    sm = difflib.SequenceMatcher(None, A, B, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal": continue
        a_, b_ = [x for x in A[i1:i2] if x not in FUNC], [x for x in B[j1:j2] if x not in FUNC]
        if not a_ and not b_: continue
        if op == "insert" and len(B[j1:j2]) <= 1 and not b_: continue
        out.append({"kind": "asr2", "severity": "resolve", "key": "%s:%s" % (q["id"], " ".join(A[i1:i2]) or "+" + " ".join(B[j1:j2])),
                    "problem": "subtitle '%s' vs 2nd ASR '%s'" % (" ".join(A[i1:i2]) or "-", " ".join(B[j1:j2]) or "-")})
    # correction (r106): close to her words, no invention
    S = toks(q.get("said", text))
    if S != A:
        ratio = difflib.SequenceMatcher(None, S, A, autojunk=False).ratio()
        SS = {stem(x) for x in S}
        added = [x for x in A if x not in S and stem(x) not in SS and x not in FUNC]
        nums_new = [x for x in A if NUM_RE.search(x) and x not in S]
        if nums_new: out.append({"kind": "correction", "severity": "fail", "key": "%s:numbers" % q["id"], "problem": "number(s) %s in subtitle but not in her words" % nums_new})
        if ratio < 0.6: out.append({"kind": "correction", "severity": "resolve", "key": "%s:far" % q["id"], "problem": "subtitle far from her words (similarity %.2f): said '%s'" % (ratio, q.get("said"))})
        if added: out.append({"kind": "correction", "severity": "resolve", "key": "%s:added" % q["id"], "problem": "content words not said by her: %s (invention? or a recognition fix with evidence)" % added})
        q["_ratio"] = ratio
    return out


def sentences(cues):
    out, cur = [], []
    for q in cues:
        cur.append(q)
        if re.search(r"[.!?…][\"'”»)]*$", q["text"].strip()): out.append(cur); cur = []
    if cur: out.append(cur)
    return out


def subs_sha(cues):
    return C.ebio.hashlib.sha1(json.dumps([[q["id"], q["text"]] for q in cues], ensure_ascii=False).encode()).hexdigest()[:12]


def dump(J):
    cues = J.subs["cues"]; N = C.names()
    asr2 = second_asr(J, cues)
    allf = {}
    for q in cues: allf[q["id"]] = flags_for(J, q, asr2[q["id"]], N)
    sents = sentences(cues)
    print("READ EVERY SENTENCE AS A VIEWER WOULD. For each: is it correct English? does it make SENSE here (what is she")
    print("telling the viewer)? is every word what she really said? names / prices right? corrected = still her meaning?\n")
    tmpl = {"schema": "c_text_review/1", "made_by": "agent (reader)", "subs_sha": subs_sha(cues), "sentences": [], "resolve": {}}
    for i, S in enumerate(sents, 1):
        t0 = J.tl["words"][S[0]["w"][0]][0]
        print("=== SENTENCE %d  [%s]  %s" % (i, ",".join(q["id"] for q in S), C.tc(t0)))
        print("  SAID     : " + " ".join(q.get("said", "") for q in S))
        print("  SUBTITLE : " + " ".join(q["text"] for q in S))
        print("  2ND ASR  : " + " ".join(asr2[q["id"]] for q in S))
        for q in S:
            for f in allf[q["id"]]:
                print("  %-8s %s  [%s]" % (f["severity"].upper(), f["problem"], f["key"]))
                if f["severity"] == "resolve": tmpl["resolve"][f["key"]] = ""
        tmpl["sentences"].append({"cues": [q["id"] for q in S], "meaning": "", "grammar": "", "sense": "", "close": "na" if not any(q.get("corrected") for q in S) else "", "invention": "", "note": ""})
        print()
    json.dump({"schema": "c_text_dump/1", "made_by": "c_text", "subs_sha": tmpl["subs_sha"], "asr2": asr2, "flags": allf}, open(J.P.path("40_checks/c_text_dump.json"), "w"), indent=1, ensure_ascii=False)
    tp = J.P.path("40_checks/c_text_review.todo.json")
    json.dump(tmpl, open(tp, "w"), indent=1, ensure_ascii=False)
    print("template: %s -> fill it and save as 40_checks/c_text_review.json, then: c_text.py verdict" % tp)


def verdict(J):
    cues = J.subs["cues"]
    d = json.load(open(J.P.path("40_checks/c_text_dump.json")))
    rv = json.load(open(J.P.path("40_checks/c_text_review.json")))
    sha = subs_sha(cues)
    items = {k: [] for k in ["0", "1", "2", "3", "4", "y0", "28"]}
    stale = d["subs_sha"] != sha or rv.get("subs_sha") != sha
    covered, per_cue = set(), {}
    for s in rv.get("sentences", []):
        for c in s["cues"]: covered.add(c)
        m = (s.get("meaning") or "").split()
        for c in s["cues"]:
            per_cue[c] = {"grammar": s.get("grammar"), "sense": s.get("sense"), "close": s.get("close"), "invention": s.get("invention"), "meaning": s.get("meaning")}
        tl = J.tl["words"][next(q for q in cues if q["id"] == s["cues"][0])["w"][0]][0]
        if len(m) < 4: items["1"].append({"atom": ",".join(s["cues"]), "tl": round(tl, 2), "problem": "no paraphrase of the meaning -> sense not judged", "severity": "fail"})
        if s.get("grammar") != "ok": items["0"].append({"atom": ",".join(s["cues"]), "tl": round(tl, 2), "problem": "grammar: %s %s" % (s.get("grammar") or "not judged", s.get("note", "")), "severity": "fail", "rule": "r106"})
        if s.get("sense") != "ok": items["1"].append({"atom": ",".join(s["cues"]), "tl": round(tl, 2), "problem": "sense: %s %s" % (s.get("sense") or "not judged", s.get("note", "")), "severity": "fail", "rule": "r13"})
        corr = any(q.get("corrected") for q in cues if q["id"] in s["cues"])
        if corr and (s.get("close") != "ok" or (s.get("invention") or "none") != "none"):
            items["y0"].append({"atom": ",".join(s["cues"]), "tl": round(tl, 2), "problem": "correction: close=%s invention=%s %s" % (s.get("close"), s.get("invention"), s.get("note", "")), "severity": "fail", "rule": "r106"})
    for q in cues:
        if q["id"] not in covered: items["1"].append({"atom": q["id"], "problem": "cue not read (not in any review sentence)", "severity": "fail"})
    res = rv.get("resolve", {})
    for cid, fl in d["flags"].items():
        for f in fl:
            k = {"name": "3", "name_unknown": "3", "price": "4", "asr2": "2", "correction": "y0"}[f["kind"]]
            if f["severity"] == "fail": items[k].append({"atom": cid, "problem": f["problem"], "severity": "fail"})
            elif not (res.get(f["key"]) or "").strip():
                items[k].append({"atom": cid, "problem": "unresolved: " + f["problem"], "severity": "fail"})
            else:
                ans = res[f["key"]]
                bad = ans.lower().startswith(("fix", "wrong", "bad"))
                it = {"atom": cid, "problem": f["problem"] + " -> agent: " + ans, "severity": "fail" if bad else "info"}
                if "doubt" in ans.lower(): it["doubt"] = True; it["for_duck"] = "перевірити на слух"
                items[k].append(it)
    if stale: items["28"].append({"problem": "review/dump is stale (subs text changed since) - run dump again and re-read", "severity": "fail"})
    nflag = sum(1 for fl in d["flags"].values() for f in fl if f["kind"] == "asr2")
    for k in ("2",):
        for it in items[k]:
            items["28"].append(dict(it))

    def r(k): return "FAIL" if any(i["severity"] == "fail" for i in items[k]) else "PASS"
    corr = [q for q in cues if q.get("corrected")]
    checks = [
        {"id": "k_text_0", "label": "Граматика", "result": r("0"), "evidence": "agent read %d sentences (%d cues) - review 40_checks/c_text_review.json" % (len(rv.get("sentences", [])), len(covered)), "items": items["0"]},
        {"id": "k_text_1", "label": "Зміст речення", "result": r("1"), "evidence": "every sentence paraphrased by the agent (meaning field)", "items": items["1"]},
        {"id": "k_text_2", "label": "Слова розпізнані правильно", "result": r("2"), "evidence": "2nd independent ASR (faster-whisper medium) per cue; %d content-word disagreements, all must be resolved" % nflag, "items": items["2"]},
        {"id": "k_text_3", "label": "Імена й назви", "result": r("3"), "evidence": "names.json (%d canonical names) + words flagged name/place/brand" % len(C.names()["names"]), "items": items["3"]},
        {"id": "k_text_4", "label": "Ціни з валютою", "result": r("4"), "evidence": "numbers in a price context need a currency word/symbol in the cue", "items": items["4"]},
        {"id": "k_text_y0", "label": "Субтитри граматично правильні, навіть коли вона сказала з помилкою", "result": r("y0"),
         "evidence": "%d corrected cues; similarity to her words %s; agent judged close/no invention" % (len(corr), ", ".join("%s %.2f" % (q["id"], C.__dict__.get("x", 0) or __import__("difflib").SequenceMatcher(None, toks(q.get("said", "")), toks(q["text"])).ratio()) for q in corr) or "-"), "items": items["y0"]},
        {"id": "k_ref_28", "label": "Субтитри звірено зі словами: нема помилок розпізнавання.", "result": r("28"), "evidence": "subs_sha %s, dump sha %s, review sha %s" % (sha, d["subs_sha"], rv.get("subs_sha")), "items": items["28"]},
    ]
    checks[0]["per_cue"] = per_cue
    v = J.P.check("c_text", "subs", checks)
    print("c_text %s" % v)
    for k in checks:
        print("  %-9s %-4s %s" % (k["id"], k["result"], k["evidence"]))
        for it in k["items"]: print("      - [%s] %s %s" % (it["severity"], it.get("atom", ""), it["problem"]))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("mode", choices=["dump", "verdict"]); ap.add_argument("project"); ap.add_argument("--cache")
    a = ap.parse_args()
    J = C.Proj(a.project, a.cache)
    dump(J) if a.mode == "dump" else verdict(J)


if __name__ == "__main__":
    main()
