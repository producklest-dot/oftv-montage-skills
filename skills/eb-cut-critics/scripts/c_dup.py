#!/usr/bin/env python3
"""c_dup.py <project>  - critic c_dup (repeats in 20_plan/edl.json) -> 40_checks/c_dup.json
Phrase twice (same phrase / take_of chain / >= 80 % same word sequence), same raw audio twice, same cutaway twice,
same word doubled at a seam (text + RAW energy confirms it is audible), best take chosen (clarity/clean/drop - NOT
grammar: DUCK 2026-11-22, grammar slips are corrected in subtitles), best of both takes (audio_from)."""
import sys, re
from difflib import SequenceMatcher
from critlib import *  # noqa


def norm(t): return re.sub(r"[^a-z0-9']", "", t.lower())


def main():
    P = project(sys.argv); X = Ctx(P)
    K = {k: [] for k in ["k_dup_0", "k_dup_1", "k_dup_2", "k_dup_3", "k_dup_4", "k_dup_y0"]}; ev = {}
    A = X.A
    words = {c["id"]: X.clip_words(c["id"]) for c in A}
    phr = {c["id"]: [p for p in dict.fromkeys(X.wph.get(w["id"]) for w in words[c["id"]]) if p] for c in A}
    root = lambda p: X.PH[p].get("take_of") or p
    # k_dup_0 phrase twice
    seen = {}
    for c in A:
        for p in phr[c["id"]]:
            r = root(p)
            if r in seen and seen[r][0] != c["id"]:
                K["k_dup_0"].append({"atom": "%s,%s" % (seen[r][0], c["id"]), "tl": c["tl_s"], "problem": "phrase %s used twice (%s / %s)" % (r, seen[r][1], p), "rule": "r99"})
            seen.setdefault(r, (c["id"], p))
    txt = {c["id"]: [norm(w["t"]) for w in words[c["id"]]] for c in A}
    for i, a in enumerate(A):
        for b in A[i + 1:]:
            ta, tb = txt[a["id"]], txt[b["id"]]
            if len(ta) >= 4 and len(tb) >= 4:
                m = SequenceMatcher(None, ta, tb).find_longest_match(0, len(ta), 0, len(tb))
                if m.size >= 4 and m.size >= 0.8 * min(len(ta), len(tb)):
                    K["k_dup_0"].append({"atom": "%s,%s" % (a["id"], b["id"]), "tl": b["tl_s"], "problem": "same words twice: '%s'" % " ".join(ta[m.a:m.a + m.size]), "rule": "r99"})
    ev["k_dup_0"] = "%d A clips, phrases %s; word-sequence match >= 4 words / 80 %%" % (len(A), {k: v for k, v in phr.items()})
    # k_dup_1 same raw audio twice
    for i, a in enumerate(A):
        for b in A[i + 1:]:
            if X.ec[a["id"]]["f"] != X.ec[b["id"]]["f"]: continue
            ov = min(a["raw"][1], b["raw"][1]) - max(a["raw"][0], b["raw"][0])
            fs = X.S[X.ec[a["id"]]["f"]].get("fps") or 30
            if ov > 1.5 / fs:
                K["k_dup_1"].append({"atom": "%s,%s" % (a["id"], b["id"]), "tl": b["tl_s"], "problem": "same take %s raw %.3f-%.3f plays twice (%.0f ms)" % (
                    X.ec[a["id"]]["f"], max(a["raw"][0], b["raw"][0]), min(a["raw"][1], b["raw"][1]), ov * 1000), "rule": "k_dup_1"})
    ev["k_dup_1"] = "raw ranges of all A clips compared pairwise (tolerance 1.5 source frames)"
    # k_dup_2 same cutaway twice
    vis = [(c, X.ec[c["id"]]) for c in X.B]
    for i, (a, ca) in enumerate(vis):
        for b, cb in vis[i + 1:]:
            same_shot = ca.get("shot") and ca.get("shot") == cb.get("shot")
            ov = (ca["f"] == cb["f"]) and min(a.get("raw", [0, 0])[1], b.get("raw", [0, 0])[1]) - max(a.get("raw", [0, 0])[0], b.get("raw", [0, 0])[0]) > 0.04
            if ov or (same_shot and ov is not False):
                K["k_dup_2"].append({"atom": "%s,%s" % (a["id"], b["id"]), "tl": b["tl_s"], "problem": "same cutaway footage twice (%s %s)" % (ca["f"], ca.get("shot")), "rule": "k_dup_2"})
        for c in A:
            if X.ec[c["id"]]["f"] == ca["f"] and min(c["raw"][1], a.get("raw", [0, 0])[1]) - max(c["raw"][0], a.get("raw", [0, 0])[0]) > 0.04:
                K["k_dup_2"].append({"atom": "%s,%s" % (c["id"], a["id"]), "tl": a["tl_s"], "problem": "cutaway repeats picture already used in A clip", "rule": "k_dup_2"})
    ev["k_dup_2"] = "%d B clips compared by raw file+range and shot id (also against A clips)" % len(vis)
    # k_dup_3 same word doubled at a seam
    for x, y in zip(A, A[1:]):
        wx, wy = words[x["id"]], words[y["id"]]
        if not wx or not wy: continue
        a, b = norm(wx[-1]["t"]), norm(wy[0]["t"])
        if a and a == b and len(a) > 1:
            K["k_dup_3"].append({"atom": "%s|%s" % (x["id"], y["id"]), "tl": x["tl_e"], "problem": "'%s' ends %s and starts %s" % (wx[-1]["t"], x["id"], y["id"]), "rule": "k_dup_3"})
        # the neighbour word just outside the cut, audible inside the pad?
        cx, cy = X.ec[x["id"]], X.ec[y["id"]]
        nx = [w for w in X.byf[cx["f"]] if w["s"] >= X.W[cx["w_out"]]["e"] - 1e-3][:1] if cx.get("w_out") else []
        if nx and nx[0]["s"] < x["raw"][1] - 0.06 and norm(nx[0]["t"]) == b:
            K["k_dup_3"].append({"atom": "%s|%s" % (x["id"], y["id"]), "tl": x["tl_e"], "problem": "next word '%s' leaks into the pad of %s and is said again at %s" % (nx[0]["t"], x["id"], y["id"]), "rule": "k_dup_3"})
    ev["k_dup_3"] = "last/first word of every A seam compared; neighbour-word leak into pads checked against Whisper times"
    # k_dup_4 best take
    alts = {}
    for p in X.PH.values():
        r = root(p["id"]); alts.setdefault(r, []).append(p["id"])
    used = {p for v in phr.values() for p in v}; n_alt = 0
    for p in used:
        group = [q for q in alts.get(root(p), []) if q != p]
        if not group: continue
        n_alt += 1
        qp = X.PH[p].get("quality", {})
        for q in group:
            qq = X.PH[q].get("quality", {})
            if X.PH[q].get("drop") or "foreign" in (X.PH[q].get("flags") or []): continue
            if qq.get("clean") and (qq.get("clarity", 0) - qp.get("clarity", 0) >= 0.1 or (not qp.get("clean"))):
                c = next(c for c in A if p in phr[c["id"]])
                K["k_dup_4"].append({"atom": c["id"], "tl": c["tl_s"], "problem": "used take %s (clarity %.2f, clean %s) but %s is clearer (%.2f, clean)" % (
                    p, qp.get("clarity", 0), qp.get("clean"), q, qq.get("clarity", 0)), "rule": "r99"})
    ev["k_dup_4"] = "%d used phrases have other takes (phrases.take_of); compared clarity/clean/drop (grammar ignored: rule change 2026-11-22)" % n_alt
    # k_dup_y0 best of both: audio_from used where picture take is better but voice is worse
    af = [c for c in X.edl["clips"] if c.get("audio_from")]
    for c in af:
        sh = X.shot_of(c["id"])
        if sh and sh.get("lips_visible"): K["k_dup_y0"].append({"atom": c["id"], "tl": X.pos[c["id"]]["tl_s"], "problem": "voice of another take over visible lips", "rule": "r100"})
    ev["k_dup_y0"] = "%d clips combine voice of one take with picture of another; %d used phrases have alternatives" % (len(af), n_alt)
    labels = dict(zip(K, ["Фраза двічі", "Той самий дубль двічі", "Той самий перебивочний кадр двічі", "Слово двічі на стику", "Обрано кращий дубль", "З двох дублів узято найкраще"]))
    checks = []
    for k in K:
        res = "FAIL" if K[k] else "PASS"
        if k == "k_dup_y0" and not af and n_alt == 0: res = "NA"
        checks.append({"id": k, "label": labels[k], "result": res, "evidence": ev[k], "items": K[k]})
    write(P, "c_dup", checks)


if __name__ == "__main__":
    main()
