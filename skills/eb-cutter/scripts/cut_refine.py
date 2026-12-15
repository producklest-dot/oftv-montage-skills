#!/usr/bin/env python3
"""cut_refine.py <project> [--dry] [--only C001,C002] [--margin 0.20] [--join-gap 1.0]

Snaps every word-bounded cut of 20_plan/edl.json to the REAL speech boundary measured on the RAW audio:
  onset/offset = edge of the nearest >=60 ms run of frames within 6 dB of the local noise floor, searched around the
  Whisper word time (Whisper phrase starts run 0.1-0.3 s early -> the search is biased +0.10 s for starts).
  cut = onset - breath margin (0.20 s preferred, 0.10 s minimum), never past the neighbouring word's silence.
Consecutive A clips of the same raw file whose words follow each other with a pause < join-gap are JOINED: both cuts
go to the middle of the pause -> the picture runs on, no jump cut, the pause is kept whole.
The result is written back as word-relative pads (pad_in = word.s - cut, pad_out = cut - word.e; never timeline seconds).
Report per cut: 50_build/cache/cutter/refine.json + printed table (correction in ms vs. the previous cut)."""
import sys, argparse, math
import numpy as np
from cutlib import *  # noqa


def edge_in(P, w, prev, margin):
    e = energy_db(P, w["f"]); floor, peak = local_levels(e, w["s"])
    ql = floor + QUIET_DB; voiced = floor + 0.5 * (peak - floor)
    lo = (prev["e"] - 0.15) if prev else w["s"] - 0.8
    hi = min(w["s"] + 0.35, w["e"] - 0.05)
    flags, best = [], None
    for r0, r1 in quiet_runs(e, max(0, lo), hi, ql):
        after = e[fr(r1):fr(r1 + 0.3)]
        if len(after) and after.max() >= voiced:
            d = abs(r1 - (w["s"] + 0.10))
            if best is None or d < best[0]: best = (d, r0, r1)
    if best:
        _, r0, onset = best
        cut = onset - margin
        if prev:   # keep the breath, but never reach back into the previous word's voiced energy
            a0 = fr(max(0, prev["s"])); b0 = fr(onset - 0.05)
            vv = np.where(e[a0:b0] >= voiced)[0] if b0 > a0 else []
            bound = tm(a0 + int(vv[-1])) + 0.03 if len(vv) else r0 + 0.03
            if cut < bound:   # first quiet frame after the previous word's tail, if there is one before the onset
                qq = np.where(e[fr(bound):fr(onset - 0.03)] < ql)[0]
                cut = tm(fr(bound) + int(qq[0])) if len(qq) else bound
    else:
        a, b = fr(w["s"] - 0.2), fr(w["s"] + 0.15)
        onset = tm(a + int(np.argmin(e[a:b]))); r0 = onset; cut = onset; flags.append("no_silence")
    cut = max(0.0, cut)
    if onset - cut < MARGIN_MIN - 1e-6: flags.append("tight_head")
    if peak - floor < 12: flags.append("low_snr")
    return round(cut, 3), round(onset, 3), round(r0, 3), flags, (floor, peak)


def edge_out(P, w, nxt, margin):
    e = energy_db(P, w["f"]); floor, peak = local_levels(e, w["e"])
    ql = floor + QUIET_DB; voiced = floor + 0.5 * (peak - floor)
    lo = max(w["e"] - 0.08, w["s"] + 0.05)
    hi = (nxt["s"] + 0.15) if nxt else w["e"] + 0.8
    flags, best = [], None
    for r0, r1 in quiet_runs(e, lo, min(hi, len(e) * HOP), ql):
        before = e[max(0, fr(r0 - 0.3)):fr(r0)]
        if len(before) and before.max() >= voiced:
            d = abs(r0 - (w["e"] + 0.03))
            if best is None or d < best[0]: best = (d, r0, r1)
    if best:
        _, offset, r1 = best
        cut = offset + margin
        if nxt:
            a0 = fr(offset + 0.05); b0 = fr(nxt["e"])
            vv = np.where(e[a0:b0] >= voiced)[0] if b0 > a0 else []
            bound = tm(a0 + int(vv[0])) - 0.03 if len(vv) else r1 - 0.03
            if cut > bound:
                qq = np.where(e[fr(offset + 0.03):fr(bound)] < ql)[0]
                cut = tm(fr(offset + 0.03) + int(qq[-1])) if len(qq) else bound
    else:
        a, b = fr(w["e"] - 0.1), fr(w["e"] + 0.2)
        offset = tm(a + int(np.argmin(e[a:b]))); r1 = offset; cut = offset; flags.append("no_silence")
    if cut - offset < MARGIN_MIN - 1e-6: flags.append("tight_tail")
    if peak - floor < 12: flags.append("low_snr")
    return round(cut, 3), round(offset, 3), round(r1, 3), flags, (floor, peak)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--dry", action="store_true")
    ap.add_argument("--only", default=""); ap.add_argument("--margin", type=float, default=MARGIN_PREF)
    ap.add_argument("--join-gap", type=float, default=JOIN_GAP)
    a = ap.parse_args()
    P = project([sys.argv[0], a.project])
    if P.edl_locked_ok() and not a.dry: raise SystemExit("edl is locked - edl_tools.py unlock first (then re-lock)")
    edl = P.load("20_plan/edl.json"); W = P.words(); byf = words_by_file(W)
    only = set(x for x in a.only.split(",") if x)
    pos = {w["id"]: (w["f"], i) for f, ws in byf.items() for i, w in enumerate(ws)}

    def nb(wid, d):
        f, i = pos[wid]; j = i + d
        return byf[f][j] if 0 <= j < len(byf[f]) else None

    A = [c for c in edl["clips"] if c.get("track", "A") == "A" and not c.get("retired")]
    rep, new = [], {}
    for c in A:
        if not (c.get("w_in") and c.get("w_out")) or (only and c["id"] not in only): continue
        wi, wo = W[c["w_in"]], W[c["w_out"]]
        old_in, old_out = P.clip_raw_range(c, W)
        ci, on, _, fi, lv = edge_in(P, wi, nb(c["w_in"], -1), a.margin)
        co, off, _, fo, lv2 = edge_out(P, wo, nb(c["w_out"], +1), a.margin)
        new[c["id"]] = {"in": ci, "out": co, "onset": on, "offset": off, "fi": fi, "fo": fo, "old": (old_in, old_out), "lv": (lv, lv2)}
    # join consecutive phrases of one take
    joins = []
    for x, y in zip(A, A[1:]):
        if x["id"] not in new or y["id"] not in new or x["f"] != y["f"]: continue
        nx = nb(x["w_out"], +1)
        if nx is None or nx["id"] != y["w_in"]: continue          # words were removed between them -> real jump
        gap = new[y["id"]]["onset"] - new[x["id"]]["offset"]
        if gap < a.join_gap:
            mid = round(new[x["id"]]["offset"] + max(0.0, gap) / 2, 3)
            new[x["id"]]["out"] = new[y["id"]]["in"] = mid
            new[x["id"]]["fo"] = [f for f in new[x["id"]]["fo"] if f != "tight_tail"] + ["joined"]
            new[y["id"]]["fi"] = [f for f in new[y["id"]]["fi"] if f != "tight_head"] + ["joined"]
            joins.append((x["id"], y["id"], round(gap, 3)))
    print("%-5s %-6s %-12s %9s %9s %8s  %s" % ("clip", "edge", "word", "old_cut", "new_cut", "delta_ms", "flags"))
    for c in A:
        if c["id"] not in new: continue
        n = new[c["id"]]; wi, wo = W[c["w_in"]], W[c["w_out"]]
        for edge, w, oc, nc, fl, sp in (("in", wi, n["old"][0], n["in"], n["fi"], n["onset"]), ("out", wo, n["old"][1], n["out"], n["fo"], n["offset"])):
            d = int(round((nc - oc) * 1000))
            rep.append({"clip": c["id"], "edge": edge, "f": c["f"], "word": w["id"], "text": w["t"], "whisper": w["s"] if edge == "in" else w["e"],
                        "speech_edge": sp, "old_cut": round(oc, 3), "new_cut": nc, "delta_ms": d,
                        "whisper_error_ms": int(round((sp - (w["s"] if edge == "in" else w["e"])) * 1000)),
                        "margin_ms": int(round(abs(sp - nc) * 1000)), "flags": fl})
            print("%-5s %-6s %-12s %9.3f %9.3f %+8d  %s" % (c["id"], edge, w["t"][:12], oc, nc, d, ",".join(fl)))
        if not a.dry:
            c["pad_in"] = round(wi["s"] - n["in"], 3); c["pad_out"] = round(n["out"] - wo["e"], 3); c["refined"] = "energy-v1"
    for j in joins: print("joined %s|%s (pause %.2f s kept whole, no jump cut)" % j)
    # CONTRACTS v2: consecutive A clips of one raw file never share a source frame. ebio quantises a clip to whole frames
    # (start = first source frame at/after the cut, length rounded at EDL fps), so a joined boundary can overlap by a frame;
    # shorten the earlier clip's pad_out until its last frame ends at/before the next clip's first frame.
    overlaps = []
    if not a.dry:
        fo_, srcfps = P._fps_info()
        for x, y in zip(A, A[1:]):
            if x["f"] != y["f"]: continue
            xs, xe = P.clip_raw_range(x, W); ys, ye = P.clip_raw_range(y, W)
            if xe > ys + 1e-6 and ye > xs and fo_ and x.get("w_out"):
                sp_ = x.get("speed", 1.0) or 1.0
                n_ok = int(math.floor((ys - xs) / sp_ * fo_ + 1e-6))          # whole output frames that fit before y's first frame
                x["pad_out"] = round(xs + n_ok / fo_ * sp_ - W[x["w_out"]]["e"], 6)
            xs, xe = P.clip_raw_range(x, W); ys, _ = P.clip_raw_range(y, W)
            if xe > ys + 1e-6: overlaps.append((x["id"], y["id"], round((xe - ys) * 1000, 1)))
        for o in overlaps: print("WARNING still overlapping raw frames %s|%s by %.1f ms - fix by hand" % o)
    # CONTRACTS v2: refined word times for the words the cutter measured (clip edge words) -> 20_plan/word_times.json.
    # Raw time, refined by audio energy; subber / motion / critics read them via ebio.Project.word_start(); never timeline seconds.
    if not a.dry:
        wt = P.load("20_plan/word_times.json", default={}) if P.exists("20_plan/word_times.json") else {}
        words_t = wt.get("words", {})
        for c in A:
            if c["id"] not in new: continue
            n = new[c["id"]]
            # e2e 2026-11-22: a JOINED edge is cut mid-pause in continuous audio; its "onset/offset" there is not a word edge
            # (C005 "It's" got 7.08 = 2nd syllable of "knafeh", subtitles 0.4 s early). Do not publish it; drop stale entries.
            for wk, fl, key, val in ((c["w_in"], n["fi"], "s", n["onset"]), (c["w_out"], n["fo"], "e", n["offset"])):
                if "joined" in fl:
                    if wk in words_t:
                        words_t[wk][key] = None
                        if words_t[wk].get("s") is None and words_t[wk].get("e") is None: words_t.pop(wk)
                elif "no_silence" not in fl: words_t.setdefault(wk, {}).update({key: val, "method": "energy-v1", "clip": c["id"]})
        for v in words_t.values(): v.setdefault("s", None); v.setdefault("e", None)
        P.save("20_plan/word_times.json", {"words": dict(sorted(words_t.items())), "note": "refined RAW times of clip edge words (cut_refine energy-v1); "
               "words without an entry use words.json"}, schema="word_times/1", made_by=MADE_BY)
        print("20_plan/word_times.json: %d words refined" % len(words_t))
    ab = [abs(r["delta_ms"]) for r in rep]
    if ab: print("cuts %d, |correction| median %d ms, max %d ms" % (len(ab), int(np.median(ab)), max(ab)))
    jsave(P.path(CACHE + "/refine.json"), {"schema": "cutter_refine/1", "made_by": MADE_BY, "cuts": rep, "joins": joins,
                                           "margin": a.margin, "join_gap": a.join_gap})
    if not a.dry: P.save("20_plan/edl.json", edl, schema="edl/1", made_by=MADE_BY); print("edl.json updated")


if __name__ == "__main__":
    main()
