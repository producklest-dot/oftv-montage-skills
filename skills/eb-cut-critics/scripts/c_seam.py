#!/usr/bin/env python3
"""c_seam.py <project>  - critic c_seam (every cut of 20_plan/edl.json) -> 40_checks/c_seam.json
Audio checks run on the RAW audio at the exact frame-accurate cut points from ebio.timeline(); picture checks on the
1080p proxies (punch crop applied); evidence frames + a sheet in 50_build/cache/cut-critics/seam/ for the agent to LOOK at."""
import sys, os, re, statistics
import numpy as np
from critlib import *  # noqa


def main():
    P = project(sys.argv); X = Ctx(P); S = X.S
    import cv2
    ev_dir = os.path.dirname(cache(P, "seam", "x"))
    for f in os.listdir(ev_dir):
        if f.endswith(".jpg"): os.remove(os.path.join(ev_dir, f))
    K = {k: [] for k in ["k_seam_0", "k_seam_1", "k_seam_2", "k_seam_3", "k_seam_4", "k_seam_5", "k_seam_6", "k_seam_x0", "k_seam_y0",
                         "k_seam_y1", "k_seam_y2", "k_ref_30", "k_ref_31", "k_ref_32", "k_ref_33", "k_cut_static", "x_events", "x_pace"]}
    ev = {k: [] for k in K}; doubt = []
    cuts = []
    for i, (x, y) in enumerate(zip(X.A, X.A[1:])):
        cx, cy = X.ec[x["id"]], X.ec[y["id"]]; t = x["tl_e"]
        fsx = S[cx["f"]].get("fps") or 30
        gap = y["raw"][0] - x["raw"][1]
        cont = cx["f"] == cy["f"] and abs(gap) <= 1.5 / fsx
        row = {"i": i + 1, "t": t, "x": x["id"], "y": y["id"], "cont": cont, "gap": gap}
        # ---- audio: clipped word + breath
        ex, ey = energy(P, S, cx["f"]), energy(P, S, cy["f"])
        flx, pkx = levels(ex, x["raw"][1]); fly, pky = levels(ey, y["raw"][0])
        vx, vy = flx + 0.5 * (pkx - flx), fly + 0.5 * (pky - fly)
        tail_db, head_db = seg_db(ex, x["raw"][1] - 0.03, x["raw"][1]), seg_db(ey, y["raw"][0], y["raw"][0] + 0.03)
        # silence lengths: from the cut back to the last voiced frame / forward to the first voiced frame (within 1.5 s)
        a = ex[max(0, int((x["raw"][1] - 1.5) / HOP)):int(x["raw"][1] / HOP)]; vv = np.where(a >= vx)[0]
        tail = (len(a) - 1 - vv[-1]) * HOP if len(vv) else 1.5
        b = ey[int(y["raw"][0] / HOP):int((y["raw"][0] + 1.5) / HOP)]; vv = np.where(b >= vy)[0]
        head = vv[0] * HOP if len(vv) else 1.5
        row.update(tail_s=round(tail, 3), head_s=round(head, 3), tail_db=round(tail_db - flx, 1), head_db=round(head_db - fly, 1))
        # e2e 2026-11-22: a wordless clip (s/e bounds, no w_in/w_out: teaser, title, b-roll on track A) has no speech to clip -
        # its side is not measured for clipped words / breath (ambience energy there was reported as "clipped word")
        spx, spy = bool(cx.get("w_out")), bool(cy.get("w_in"))
        if not spx: tail = 1.5
        if not spy: head = 1.5
        row.update(speech=(spx, spy))
        if not cont and (spx or spy):
            for side, db, v, fl, cid, tt, sp in (("end of " + x["id"], tail_db, vx, flx, x["id"], t - 0.03, spx), ("start of " + y["id"], head_db, vy, fly, y["id"], t, spy)):
                if not sp: continue
                if db >= v: K["k_seam_0"].append({"atom": cid, "tl": round(tt, 3), "problem": "speech energy AT the cut (%s: %.0f dB over floor, voiced level %.0f) -> clipped word" % (side, db - fl, v - fl), "rule": "r10"})
                elif db >= fl + 6: doubt.append({"atom": cid, "tl": round(tt, 3), "problem": "%s not silent (%.0f dB over floor) - listen" % (side, db - fl), "doubt": True})
            # word-span rule: Whisper word ENDS are accurate (median 20 ms, eb-analyst calibration); starts run up to 0.3 s early
            if cx.get("w_out") and X.W[cx["w_out"]]["e"] > x["raw"][1] + 0.10:
                K["k_seam_0"].append({"atom": x["id"], "tl": round(t, 3), "problem": "last word '%s' ends %d ms AFTER the cut -> word cut off" % (X.W[cx["w_out"]]["t"], (X.W[cx["w_out"]]["e"] - x["raw"][1]) * 1000), "rule": "r10"})
            if cy.get("w_in") and X.W[cy["w_in"]]["e"] < y["raw"][0] + 0.05:
                K["k_seam_0"].append({"atom": y["id"], "tl": round(t, 3), "problem": "first word '%s' is over before the clip starts -> word cut off" % X.W[cy["w_in"]]["t"], "rule": "r10"})
            prob = []
            if tail < TAIL_MIN: prob.append("only %.0f ms after her last word" % (tail * 1000))
            if head < HEAD_MIN: prob.append("only %.0f ms before her first word" % (head * 1000))
            if tail + head < SEAM_PAUSE_MIN: prob.append("pause across the cut %.0f ms < %.0f" % ((tail + head) * 1000, SEAM_PAUSE_MIN * 1000))
            if prob: K["k_seam_1"].append({"atom": "%s|%s" % (x["id"], y["id"]), "tl": round(t, 3), "problem": "; ".join(prob), "rule": "r10"})
        # ---- picture: jump
        px, py = cx.get("punch"), cy.get("punch")
        ia = frame(P, S, cx["f"], x["raw"][1] - 1.0 / fsx, px); ib = frame(P, S, cy["f"], y["raw"][0] + 1.0 / (S[cy["f"]].get("fps") or 30), py)
        if ia is not None and ib is not None:
            fa, fb = faces(ia), faces(ib); hc = hist_corr(ia, ib)
            pa = os.path.join(ev_dir, "cut%02d_%s_a.jpg" % (i + 1, x["id"])); pb = os.path.join(ev_dir, "cut%02d_%s_b.jpg" % (i + 1, y["id"]))
            cv2.imwrite(pa, cv2.resize(ia, (640, 360))); cv2.imwrite(pb, cv2.resize(ib, (640, 360)))
            row.update(hist=round(hc, 3), faces=(len(fa), len(fb)))
            if fa and fb:
                A_ = max(fa, key=lambda r: (r[2] - r[0])); B_ = max(fb, key=lambda r: (r[2] - r[0]))
                ratio = (B_[2] - B_[0]) / max(1.0, A_[2] - A_[0]); W_ = ia.shape[1]
                shift = abs((A_[0] + A_[2]) / 2 - (B_[0] + B_[2]) / 2) / W_
                row.update(face_ratio=round(ratio, 3), face_shift=round(shift, 3))
                same_scene = cx["f"] == cy["f"] or hc > 0.80
                if same_scene and 1 / PUNCH_MIN < ratio < PUNCH_MIN and shift < 0.10 and not cont:
                    cov = X.covered(t)
                    item = {"atom": "%s|%s" % (x["id"], y["id"]), "tl": round(t, 3), "rule": "r58",
                            "problem": "jump cut: %s, face size x%.2f, shift %.0f%% of width, colour corr %.2f%s" % (
                                "same take %s (%.2f s removed)" % (cx["f"], gap) if cx["f"] == cy["f"] else "different takes %s/%s that look alike" % (cx["f"], cy["f"]),
                                ratio, shift * 100, hc, " - hidden under %s" % cov if cov else ""), "evidence": [os.path.relpath(pa, P.root), os.path.relpath(pb, P.root)]}
                    K["k_seam_2"].append(dict(item))
                    if not cov: K["k_seam_x0"].append(item)
        cuts.append(row)
    ev["k_seam_0"] = ev["k_seam_1"] = ["%d cuts measured on RAW audio (%d continuous joins skipped): %s" % (
        len(cuts), sum(c["cont"] for c in cuts), "; ".join("%s|%s tail %d ms/%+.0f dB head %d ms/%+.0f dB" % (c["x"], c["y"], c["tail_s"] * 1000, c["tail_db"], c["head_s"] * 1000, c["head_db"]) for c in cuts if not c["cont"]))]
    ev["k_seam_2"] = ev["k_seam_x0"] = ["face/colour test on every cut: " + "; ".join("%s|%s %s ratio %s shift %s corr %s" % (
        c["x"], c["y"], "cont" if c["cont"] else "", c.get("face_ratio"), c.get("face_shift"), c.get("hist")) for c in cuts), "frames: " + os.path.relpath(ev_dir, P.root)]
    # ---- flashes / short pieces
    segs = X.visible_segments(); fr = 1.0 / X.fps
    for s, e, cid, tr in segs:
        d = e - s
        if d < (FLASH_FRAMES + 0.5) * fr: K["k_seam_3"].append({"atom": cid, "tl": round(s, 3), "problem": "visible for %d frame(s)" % round(d / fr), "rule": "k_seam_3"})
        elif d < MIN_PIECE: K["k_seam_4"].append({"atom": cid, "tl": round(s, 3), "problem": "visible piece %.2f s < %.2f s" % (d, MIN_PIECE), "rule": "rs13"})
    ev["k_seam_3"] = ev["k_seam_4"] = ["%d visible picture pieces (A cut by B), shortest %.2f s" % (len(segs), min(e - s for s, e, _, _ in segs))]
    # ---- zoom ping-pong (scale of visible A pieces)
    runs = []
    for s, e, cid, tr in segs:
        sc = (X.ec[cid].get("punch") or {}).get("scale", 1.0) if tr == "A" else None
        if runs and runs[-1][2] == sc and sc is not None and X.ec[runs[-1][3]]["f"] == X.ec[cid]["f"]: runs[-1][1] = e
        else: runs.append([s, e, sc, cid])
    for a, b, c in zip(runs, runs[1:], runs[2:]):
        if None in (a[2], b[2], c[2]): continue
        if b[2] > a[2] and b[2] > c[2] and b[1] - b[0] < PUNCH_HOLD_MIN:
            K["k_seam_5"].append({"atom": b[3], "tl": round(b[0], 3), "problem": "punch x%.2f held only %.1f s then back (< %.0f s): zoom in-out" % (b[2], b[1] - b[0], PUNCH_HOLD_MIN), "rule": "rs1"})
    ev["k_seam_5"] = ["scale runs: " + ", ".join("%s x%s %.1fs" % (r[3], r[2], r[1] - r[0]) for r in runs)]
    # ---- transitions
    allowed = {"tr_cut", "tr_motion", "tr_gfx", "tr_mask"}
    fxs = [(c, c.get("fx")) for c in X.edl["clips"] if c.get("fx")]
    beats_change = [(x, y) for x, y in zip(X.A, X.A[1:]) if X.beat_of(x["id"]) != X.beat_of(y["id"])]
    for c in X.edl["clips"]:
        if c.get("transition_in") not in allowed: K["k_seam_6"].append({"atom": c["id"], "tl": X.pos.get(c["id"], {}).get("tl_s"), "problem": "unknown transition %s" % c.get("transition_in"), "rule": "r92"})
    gfx_pending = [y["id"] for x, y in beats_change if X.ec[y["id"]].get("transition_in") == "tr_gfx" and not os.listdir(P.path("30_elements/gfx"))]
    for g in gfx_pending: doubt.append({"atom": g, "tl": X.pos[g]["tl_s"], "problem": "tr_gfx planned but no graphic exists yet (motion) - re-run c_seam on the final", "doubt": True})
    ev["k_seam_6"] = ["transitions: " + ", ".join("%s=%s" % (c["id"], c.get("transition_in")) for c in X.edl["clips"] if c.get("track", "A") == "A") + "; effects: %d" % len(fxs)]
    for x, y in beats_change:
        c = X.ec[y["id"]]
        if not c.get("transition_why"): K["k_seam_y0"].append({"atom": y["id"], "tl": y["tl_s"], "problem": "section change %s->%s without a stated reason (transition_why)" % (X.beat_of(x["id"]), X.beat_of(y["id"])), "rule": "r92"})
    ev["k_seam_y0"] = ["%d section changes: %s" % (len(beats_change), "; ".join("%s %s: %s" % (y["id"], X.ec[y["id"]].get("transition_in"), (X.ec[y["id"]].get("transition_why") or "-")[:60]) for _, y in beats_change))]
    # ---- speed
    sped = [c for c in X.edl["clips"] if (c.get("speed", 1.0) or 1.0) != 1.0 or c.get("ramp")]
    for c in sped:
        r = X.pos.get(c["id"]); 
        if not r: continue
        spoken = [w for w in X.byf.get(c["f"], []) if w["s"] < r.get("raw", [0, 0])[1] and w["e"] > r.get("raw", [0, 0])[0] and "foreign" not in w.get("flags", [])]
        if c.get("track", "A") == "A" and spoken: K["k_seam_y1"].append({"atom": c["id"], "tl": r["tl_s"], "problem": "speed %s/ramp on a clip with %d spoken words" % (c.get("speed"), len(spoken)), "rule": "r95"})
        rp = c.get("ramp") or []
        for (u0, s0), (u1, s1) in zip(rp, rp[1:]):
            if u1 > u0 and abs(s1 - s0) / ((u1 - u0) * (r["tl_e"] - r["tl_s"]) + 1e-6) > 8: K["k_seam_y1"].append({"atom": c["id"], "tl": r["tl_s"], "problem": "ramp step x%.1f->x%.1f in %.2f s (jerky)" % (s0, s1, (u1 - u0) * (r["tl_e"] - r["tl_s"])), "rule": "sp_ramp"})
    ev["k_seam_y1"] = ["%d clips with speed/ramp" % len(sped)]
    # ---- seam between takes
    for x, y in zip(X.A, X.A[1:]):
        px_ = {X.wph.get(w["id"]) for w in X.clip_words(x["id"])}; py_ = {X.wph.get(w["id"]) for w in X.clip_words(y["id"])}
        takes = {p for p in px_ if p and X.PH[p].get("take_of")} | {X.PH[p]["take_of"] for p in px_ if p and X.PH[p].get("take_of")}
        if takes & (py_ | {X.PH[p].get("take_of") for p in py_ if p}) and not X.covered(x["tl_e"]):
            K["k_seam_y2"].append({"atom": "%s|%s" % (x["id"], y["id"]), "tl": x["tl_e"], "problem": "cut between two takes of one phrase is not covered", "rule": "r100"})
    for c in X.edl["clips"]:
        if c.get("audio_from"):
            sh = X.shot_of(c["id"])
            if sh and sh.get("lips_visible") and not X.covered(X.pos[c["id"]]["tl_s"] + 0.3): K["k_seam_y2"].append({"atom": c["id"], "tl": X.pos[c["id"]]["tl_s"], "problem": "voice from another take over visible lips", "rule": "r39"})
    ev["k_seam_y2"] = ["take seams checked via phrases.take_of and audio_from (%d clips with audio_from)" % sum(1 for c in X.edl["clips"] if c.get("audio_from"))]
    # ---- effect transitions (fx = {"type": flash|leak|glitch|blur|dissolve, "frames": n})
    sections = len({X.beat_of(c["id"]) for c in X.A})
    eff = [(c, f) for c, f in fxs if f.get("type") != "dissolve"]
    if len(eff) > sections + 2: K["k_ref_30"].append({"atom": ",".join(c["id"] for c, _ in eff), "tl": None, "problem": "%d effect transitions > sections+2 (%d)" % (len(eff), sections + 2), "rule": "rs16"})
    bc = {y["id"] for _, y in beats_change}
    for c, f in eff:
        if c["id"] not in bc: K["k_ref_30"].append({"atom": c["id"], "tl": X.pos.get(c["id"], {}).get("tl_s"), "problem": "effect %s inside a section" % f.get("type"), "rule": "rs16"})
    from collections import Counter
    for typ, n in Counter(f.get("type") for _, f in eff).items():
        if n > 4: K["k_ref_31"].append({"atom": typ, "tl": None, "problem": "effect %s used %d times > 4" % (typ, n), "rule": "rs16"})
    for c, f in fxs:
        r = X.pos.get(c["id"]); t = r["tl_s"] if r else 0
        if f.get("type") != "dissolve" and X.text_between(t - 0.3, t + 0.3): K["k_ref_32"].append({"atom": c["id"], "tl": t, "problem": "effect over her speech", "rule": "rs16"})
        if f.get("type") == "dissolve" and f.get("frames", 0) > 6: K["k_ref_33"].append({"atom": c["id"], "tl": t, "problem": "dissolve %d frames > 6" % f["frames"], "rule": "rs16"})
    for k in ("k_ref_30", "k_ref_31", "k_ref_32", "k_ref_33"): ev[k] = ["%d effect transitions (%d non-dissolve), %d sections" % (len(fxs), len(eff), sections)]
    # ---- k_cut_static (HARD, e2e 2026-11-22): longest stretch of the SAME FRAMING while she talks, with no B-roll, no visible
    # punch (scale ratio >= 1.25) and no full-screen graphic. Overlay graphics (name tag, fact card) do not change the framing:
    # they count as visual events (x_events) only. A change of raw file counts as a framing change (two takes of one set-up
    # look alike: c_seam k_seam_x0 judges those cuts). Limit: eb numbers glob_refs max_static_talk_s 12 / pace_3.
    gfx = gfx_events(P, X); gfull = [(a_, b_) for a_, b_, _, f_ in gfx if f_]
    def full_at(t): return any(a_ <= t < b_ for a_, b_ in gfull)
    pieces = []      # split visible segments at full-screen graphic edges
    for s0, e0, cid, tr in segs:
        cutp = sorted({s0, e0} | {x for a_, b_ in gfull for x in (a_, b_) if s0 < x < e0})
        pieces += [(x, y, cid, tr) for x, y in zip(cutp, cutp[1:]) if y - x > 1e-4]
    runs, run = [], None
    for s0, e0, cid, tr in pieces:
        c = X.ec[cid]; sh = X.shot_of(cid) or {}
        talk = tr == "A" and bool(c.get("w_in")) and (sh.get("people", {}).get("model", True) if sh else True) and not full_at((s0 + e0) / 2)
        sc = (c.get("punch") or {}).get("scale", 1.0) or 1.0
        if talk and run and run["f"] == c["f"] and abs(run["e"] - s0) < 1e-3 and max(sc, run["sc"]) / min(sc, run["sc"]) < PUNCH_VISIBLE:
            run["e"] = e0; run["ids"].append(cid)
        else:
            if run: runs.append(run)
            run = {"f": c["f"], "sc": sc, "s": s0, "e": e0, "ids": [cid]} if talk else None
    if run: runs.append(run)
    worst = max(runs, key=lambda r: r["e"] - r["s"]) if runs else None
    for r in runs:
        if r["e"] - r["s"] > STATIC_TALK_MAX:
            K["k_cut_static"].append({"atom": ",".join(dict.fromkeys(r["ids"])), "tl": round(r["s"], 3), "severity": "fail", "rule": "pace_3/r136",
                                      "problem": "same framing %.1f s (%s-%s) > %.0f s with no B-roll / visible punch / full-screen graphic" % (r["e"] - r["s"], tc(r["s"]), tc(r["e"]), STATIC_TALK_MAX),
                                      "fix": "eb-cutter edl_tools.py <p> fix-static (B-roll matched to her words or a static punch 1.25 at a phrase boundary, alternating)",
                                      "route": "eb-cutter"})
    ev["k_cut_static"] = ["longest same-framing talk stretch %s (limit %.0f s; punch counts only at scale ratio >= %.2f; overlay gfx %s not counted as a framing change, full-screen gfx %s break it)" % (
        ("%.1f s %s-%s %s" % (worst["e"] - worst["s"], tc(worst["s"]), tc(worst["e"]), ",".join(dict.fromkeys(worst["ids"])))) if worst else "none",
        STATIC_TALK_MAX, PUNCH_VISIBLE + 0.01, [g[2] for g in gfx if not g[3]], [g[2] for g in gfx if g[3]])]
    # ---- x_events (WARN): visual events while she talks: B-roll start, visible punch / other file, graphic start. 2-4/min evenly.
    evs = sorted({round(r["s"], 3) for r in runs[1:]} | {round(b["tl_s"], 3) for b in X.B} | {g[0] for g in gfx})
    talk_t = [(r["s"], r["e"]) for r in runs]
    gaps = []
    for r in runs:
        inside = [t for t in evs if r["s"] < t < r["e"]]; pts = [r["s"]] + inside + [r["e"]]
        gaps += [(y - x, x) for x, y in zip(pts, pts[1:])]
    dur = X.tl["dur"]; per_min = round(len(evs) * 60.0 / max(dur, 1e-6), 1)
    for g, t in gaps:
        if g > EVENT_GAP_MAX: K["x_events"].append({"atom": "t=%s" % tc(t), "tl": round(t, 3), "severity": "warn", "rule": "glob_refs gfx_per_min",
                                                    "problem": "%.1f s of talk without any visual event (2-4/min evenly)" % g})
    ev["x_events"] = ["%d visual events in %.0f s = %.1f/min (target %d-%d/min evenly); longest talk gap without an event %.1f s (warn > %.0f s)" % (
        len(evs), dur, per_min, EVENTS_PER_MIN[0], EVENTS_PER_MIN[1], max([g for g, _ in gaps] or [0]), EVENT_GAP_MAX)]
    # ---- pace per minute vs dials
    changes = [s for s, e, _, _ in segs][1:]
    dur = X.tl["dur"]; nmin = int(np.ceil(dur / 60.0))
    rates = []
    for m in range(nmin):
        a, b = m * 60, min(dur, (m + 1) * 60)
        rates.append(round(sum(1 for t in changes if a <= t < b) * 60.0 / max(1e-6, b - a), 1))
    prof = P.load("10_analysis/profile.json", default={}); dp = ((prof.get("dials") or {}).get("d_pace") or {}).get("value", "")
    mm = re.search(r"(\d+)\s*-\s*(\d+)\s*cuts/min", dp); lo, hi = (int(mm.group(1)), int(mm.group(2))) if mm else (12, 18)
    med = statistics.median(rates) if rates else 0
    pace_items = []
    for m, r in enumerate(rates):
        if (m + 1) * 60 <= dur and r < lo * 0.5: pace_items.append({"atom": "min %d" % (m + 1), "tl": m * 60.0, "problem": "%.1f cuts/min, under half of the target %d-%d" % (r, lo, hi), "rule": "d_pace"})
    for m in range(len(rates) - 3):
        w = rates[m:m + 4]
        if max(w) - min(w) <= 0.15 * max(1, statistics.mean(w)): pace_items.append({"atom": "min %d-%d" % (m + 1, m + 4), "tl": m * 60.0, "problem": "same pace %s for over 3 min (no waves)" % w, "rule": "rs11"})
    if dur >= 120:
        if rates[-1] < 0.5 * med: pace_items.append({"atom": "last minute", "tl": (nmin - 1) * 60.0, "problem": "last minute %.1f < half the median %.1f" % (rates[-1], med), "rule": "rs2"})
        last2 = sum(1 for t in changes if t >= dur - 120) / 2.0
        if last2 < 8: pace_items.append({"atom": "last 2 min", "tl": dur - 120, "problem": "last 2 min %.1f cuts/min < 8" % last2, "rule": "dv_travel_len"})
    K["x_pace"] = pace_items
    ev["x_pace"] = ["picture changes per minute %s (median %.1f) vs profile d_pace %d-%d/min; waves/last-minute rules need >= 2-4 min (video %.0f s)" % (rates, med, lo, hi, dur)]
    # ---- report
    labels = dict(zip(K, ["Обрізане слово", "Нема паузи на вдих", "Стрибок кадру", "Спалах на 1–3 кадри", "Надто короткий кліп", "Зуми туди-сюди",
                          "Рваний перехід або заставка", "Стрибок у розмові схований", "Перехід має причину: рух, графіка, звук або предмет",
                          "Прискорення без ривків, голос не прискорено", "Шов між дублями схований",
                          "Ефектні переходи лише на змінах розділів; не більше, ніж розділів + 2", "Той самий ефект переходу не повторюється більше 4 разів",
                          "Жоден ефект переходу не лежить поверх кадру, де вона говорить", "Мікророзчинення не довше 6 кадрів",
                          "Та сама крупність поки вона говорить не довше 12 с (нема перебивки, пунчу чи повноекранної графіки)", "Extra: 2-4 visual events/min evenly (warn)", "Extra: pace per minute vs dials, waves, last minute"]))
    checks = []
    for k in K:
        res = "FAIL" if [i for i in K[k] if i.get("severity", "fail") == "fail" and not i.get("doubt")] else ("WARN" if K[k] else "PASS")
        if k == "k_seam_2": res = "PASS" if not K["k_seam_x0"] else "FAIL"   # a jump that is hidden is not a defect
        if k in ("k_seam_y1",) and not sped: res = "NA"
        if k in ("k_ref_30", "k_ref_31", "k_ref_32", "k_ref_33") and not fxs: res = "NA"
        checks.append({"id": k, "label": labels[k], "result": res, "evidence": " | ".join(ev[k]), "items": K[k]})
    if doubt: checks.append({"id": "x_doubt", "label": "Doubtful spots - an agent must look/listen", "result": "NA", "evidence": "%d spots" % len(doubt), "items": doubt})
    jsave(cache(P, "seam", "cuts.json"), cuts)
    write(P, "c_seam", checks)


if __name__ == "__main__":
    main()
