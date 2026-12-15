#!/usr/bin/env python3
"""Critics for the colorist's work (maker != critic: run by a different agent/session than the one that fitted; every
number is RE-MEASURED here on its own frames, never copied from the maker's json).

  critic.py c_skin    --project P [--clips C001 C002 ...]            (default: every A/B clip of edl.json)
  critic.py c_even    --project P [--clips ...]
  critic.py c_flicker --project P --video 50_build/FINAL.mp4|<excerpt.mp4> [--cuts timeline|scene]
  critic.py c_look    --project P [--clips ...]                       (needs render.py excerpts: renders/<key>_{graded,look}.mp4)
  critic.py c_quality --project P [--clips ...]
Test mode (raw targets, scratch): add --out <scratch dir> and give targets instead of clip ids: --clips F86:5-15 F13:2-12 ...
Writes <project>/40_checks/<critic>__<piece>.json via ebio (project mode) or <out>/40_checks/... (test mode).

B35 (2026-11-22): a run with --clips is SCOPED and MERGES into the existing report: every report stores per-clip measurement
`rows` + `coverage`; a scoped run re-measures only the given clips, takes the other clips' rows from the previous report
(ebio.Project.merge_rows), drops rows of clips no longer in the EDL, and recomputes EVERY check (cross-clip ones too) from
the merged rows. A previous report without rows (v1) -> the run silently widens to all clips once.
B34 (2026-11-22): brain checks k_ref_34/35 (c_even), k_ref_36/37 (c_skin), k_ref_38/39 (c_look), k_ref_60/63/64 (c_quality)
are measured here; NA only with the reason it cannot apply (e.g. no action-cam / 360 / fisheye source in the video).
Checks that cannot be measured reliably are "MANUAL" items: result NA + exact agent procedure + the frames to look at, and the
verdict stays FAIL until an agent records the look with --manual k_id=PASS:"what was seen" (ebio: a check without evidence fails)."""
import argparse, os, sys, json, subprocess, hashlib, datetime, re
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(__file__))
import ebc

ap = argparse.ArgumentParser(); ap.add_argument("critic", choices=["c_skin", "c_even", "c_flicker", "c_look", "c_quality"])
ap.add_argument("--project", required=True); ap.add_argument("--clips", nargs="*"); ap.add_argument("--out")
ap.add_argument("--video"); ap.add_argument("--cuts", default="auto"); ap.add_argument("--manual", nargs="*", default=[])
a = ap.parse_args()
P = ebc.ebio.Project(a.project)
OUT = os.path.abspath(a.out) if a.out else P.root
EDL_IDS = [c["id"] for c in P.load("20_plan/edl.json")["clips"]] if P.exists("20_plan/edl.json") else []
if a.clips: specs = a.clips
elif a.critic != "c_flicker": specs = list(EDL_IDS)
else: specs = []
SCOPED = bool(a.clips) and not a.out and a.critic != "c_flicker"
TG = [ebc.Target(a.project, s, out=a.out) for s in specs]
# gates (sources in SKILL.md "Thresholds"): oftv-color gates + values measured on Sakura tests
G = {"skin_dE_ok": 3.0, "skin_dE_max": 6.0, "hue": (35, 70), "pair_dE_max": 6.0, "luma_cut": 0.12,
     "texture_min": 0.55, "sharp_max": 1.6, "look_dE_max": 6.0, "id_cos_min": 0.70, "chroma_noise_max_ratio": 1.1, "chroma_noise_abs_floor": 0.5,
     "shake_res_max": 0.5, "jitter_res_max": 0.12, "clip_hi_max": 2.0,
     # 2026-11-22 (first values, Sakura e2e): look must be VISIBLE but not heavy; WB jump at a cut inside one section;
     # action-cam saturation vs the main camera; silhouette = face much darker than the frame
     "look_vis": (1.5, 6.0), "look_vis_median_min": 2.0, "look_skin_dE_max": 4.5, "wb_jump_ab": 6.0,
     "action_sat_ratio": 1.15, "action_cold_db": 4.0, "action_skin_dC": 1.15, "silhouette_ratio": 0.55, "silhouette_L": 30.0,
     "hi_clip_add": 0.5, "skin_clip_max": 1.0, "closeup_face_h": 0.18, "punch_max_4k": 1.333, "punch_warn_4k": 1.25}
STORY = P.load("20_plan/story.json", default={"beats": []}) if P.exists("20_plan/story.json") else {"beats": []}
ROLE = {b["id"]: b.get("role") for b in STORY.get("beats", [])}
EDLC = {c["id"]: c for c in P.load("20_plan/edl.json")["clips"]} if P.exists("20_plan/edl.json") else {}


def J(T, sub, pre):
    p = T.rel(sub, T.fid(pre) + ".json"); return json.load(open(p)) if os.path.exists(p) else None


def critic_times(T, n=4):
    d = T.e - T.s; return [T.s + d * (i + 1) / (n + 1) for i in range(n)]   # 0.2/0.4/0.6/0.8 - maker used 0.1..0.9


def graded_frames(T, n=4):
    K = J(T, "color", "K"); cube = os.path.join(T.outdir, K["params"]["lut"]) if K and K["params"].get("lut") else None
    fr = [T.frame(t, width=1920) for t in critic_times(T, n)]
    return K, fr, [ebc.apply_cube(f, cube) if cube else f for f in fr]


def chk(cid, label, result, evidence, items=None):
    return {"id": cid, "label": label, "result": result, "evidence": evidence, "items": items or []}


def apply_manual(checks):
    for m in a.manual:
        k, v = m.split("=", 1); res, _, ev = v.partition(":")
        for c in checks:
            if c["id"] == k: c["result"] = res; c["evidence"] = "agent look: " + ev.strip('"')
    return checks


# piece each colorist critic reports on (brain links); c_flicker on a render -> final, c_quality on the catalogue -> shots


# piece each colorist critic reports on (brain links); c_flicker on a render -> final, c_quality on the catalogue -> stab
PIECE = {"c_skin": "color", "c_even": "color", "c_look": "look", "c_flicker": "final", "c_quality": "stab"}


def jsonable(o):
    if isinstance(o, dict): return {k: jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [jsonable(v) for v in o]
    if isinstance(o, (np.floating,)): return round(float(o), 4)
    if isinstance(o, (np.integer,)): return int(o)
    if isinstance(o, np.ndarray): return jsonable(o.tolist())
    return o


def collect_rows(measure, key="key"):
    """Measure one row per target; a SCOPED run (--clips) merges with the previous report's rows (B35, ebio.merge_rows).
    Returns (rows, coverage). Rows of clips that left the EDL are dropped."""
    rows = [jsonable(measure(T)) for T in TG]; cov = [T.key for T in TG]
    if SCOPED:
        merged, cov, base = P.merge_rows(a.critic, PIECE[a.critic], rows, key=key, covered=cov)
        if base == "no_rows":
            print("B35: the previous %s report has no per-clip rows (v1) -> this scoped run widens to all EDL clips once" % a.critic)
            have = {T.key for T in TG}
            extra = [ebc.Target(a.project, s, out=a.out) for s in EDL_IDS if s not in have]
            rows += [jsonable(measure(T)) for T in extra]; TG.extend(extra); cov = [r[key] for r in rows]
        else:
            rows = merged
        rows = [r for r in rows if r.get(key) in EDL_IDS]; cov = [c for c in cov if c in EDL_IDS]
    return rows, cov


def tl_order(keys):
    """clip ids in TIMELINE order (A track by frame; a B clip right after the A frame it starts on)."""
    try:
        tlc = P.timeline(write=False)["clips"]
        segs = sorted([(r["tl_f"], r["id"]) for r in tlc if r.get("track", "A") == "A"] + [(r["tl_f"] + 0.5, r["id"]) for r in tlc if r.get("track", "A") != "A"])
        order = [i for _, i in segs if i in keys]
        return order + [k for k in keys if k not in order]
    except Exception:
        return list(keys)


def write(checks, checked, rows=None, coverage=None):
    checks = apply_manual(checks)
    for k in checks:
        if k["result"] == "MANUAL": k["result"] = "FAIL"; k["evidence"] = "MANUAL check not recorded yet: " + k["evidence"]
    extra = {"rows": rows} if rows is not None else None
    if a.out:
        for k in checks:
            if k.get("result") == "PASS" and not str(k.get("evidence", "")).strip(): k["result"] = "FAIL"; k["evidence"] = "no evidence given"
        v = "FAIL" if any(k["result"] == "FAIL" for k in checks) else "PASS"
        doc = {"critic": a.critic, "checked": checked, "piece": ebc.ebio.piece_of(PIECE.get(a.critic) or checked), "brain_version": ebc.ebio.brain_version(),
               "at": datetime.datetime.now().isoformat(timespec="seconds"), "verdict": v, "checks": checks}
        if coverage is not None: doc["coverage"] = sorted(coverage)
        doc.update(extra or {})
        ebc.save_json(os.path.join(OUT, ebc.ebio.check_rel(a.critic, PIECE.get(a.critic) or checked)), doc, "check/1", made_by=a.critic)
    else:
        v = P.check(a.critic, checked, checks, piece=PIECE.get(a.critic), extra=extra, coverage=coverage)   # 40_checks/<critic>__<piece>.json
    print(a.critic, v, "coverage %d clips%s" % (len(coverage or []), " (scoped run merged)" if SCOPED else ""))
    for k in checks: print(" ", k["result"], k["id"], k["label"], "|", str(k["evidence"])[:300])
    return v


def L_of(lab_bgr_mean):
    return float(lab_bgr_mean)


def face_light(bgr):
    """(face L*, frame L*) on one frame (k_ref_37 silhouette), or None when no face."""
    bx, _ = face_box(bgr)
    if bx is None: return None
    L = cv2.cvtColor(bgr, cv2.COLOR_BGR2Lab)[..., 0].astype(np.float32) * 100 / 255
    x, y, w, h = bx; x0, y0 = max(0, x + w // 5), max(0, y + h // 5)
    roi = L[y0:y + h - h // 5, x0:x + w - w // 5]
    return (float(roi.mean()), float(L.mean())) if roi.size > 100 else None


def ref_skin():
    rp = os.path.join(OUT if a.out else P.path("30_elements"), "color", "reference.json")
    return json.load(open(rp)) if os.path.exists(rp) else P.load("30_elements/color/reference.json")


# ------------------------------------------------------------------ c_skin
def skin_row(T):
    cam = ebc.camera(P, T.f)
    row = {"key": T.key, "f": T.f, "cam": cam["kind"], "model": cam["model"], "beat": EDLC.get(T.key, {}).get("beat")}
    K, raw, gr = graded_frames(T)
    if not K: row["missing"] = True; return row
    row["mode"] = K["mode"]
    fl = [x for x in (face_light(f) for f in gr) if x]
    if fl: row["face_L"] = round(float(np.median([x[0] for x in fl])), 1); row["frame_L"] = round(float(np.median([x[1] for x in fl])), 1)
    st = [ebc.skin_stats(f) for f in gr]; st = [s for s in st if s]
    if not st: row["noface"] = True; return row
    R = ref_skin()
    de = [ebc.dE00(s["lab"], R["skin"]["lab"]) for s in st]
    row.update({"dE": round(float(np.mean(de)), 2), "dE_max": max(de), "hue": [s["hue"] for s in st], "chroma": round(float(np.mean([s["chroma"] for s in st])), 2),
                "lab": np.mean([s["lab"] for s in st], 0).round(2).tolist(), "n": len(st)})
    return row


def c_skin():
    rows, cov = collect_rows(skin_row)
    R = ref_skin(); rlab = R["skin"]["lab"]; rC = float(np.hypot(rlab[1], rlab[2])); rH = float(np.degrees(np.arctan2(rlab[2], rlab[1])) % 360)
    face = [r for r in rows if "dE" in r]
    miss = [r["key"] for r in rows if r.get("missing")]
    bad0 = [{"atom": r["key"], "problem": "skin dE00 %.2f to reference" % r["dE"], "rule": "r67"} for r in face if r["dE"] > G["skin_dE_max"]]
    warn0 = [r["key"] for r in face if G["skin_dE_ok"] < r["dE"] <= G["skin_dE_max"]]
    ev0 = "; ".join("%s %s dE00 %.2f (max %.2f, %d fr)" % (r["key"], r["mode"], r["dE"], r["dE_max"], r["n"]) for r in face) or "no face clips"
    if warn0: ev0 += " | visible-but-inside-gate (3..6): " + ", ".join(warn0)
    bad1 = [{"atom": r["key"], "problem": "skin hue %s outside %s" % (r["hue"], G["hue"]), "rule": "r26"} for r in face
            if any(not G["hue"][0] <= h <= G["hue"][1] for h in r["hue"])]
    ev1 = "; ".join("%s hue %s" % (r["key"], r["hue"]) for r in face) or "no face clips"
    pair = [(ebc.dE00(face[i]["lab"], face[j]["lab"]), face[i]["key"], face[j]["key"]) for i in range(len(face)) for j in range(i + 1, len(face))]
    pmax = max(pair) if pair else (0, "-", "-")
    bad2 = [{"atom": "%s|%s" % (p[1], p[2]), "problem": "skin differs dE00 %.2f between clips" % p[0], "rule": "r67"} for p in pair if p[0] > G["pair_dE_max"]]
    # k_ref_36 action-cam skin not more orange than the main camera reference
    cams = sorted({"%s %s" % (r.get("model"), r.get("cam")) for r in rows})
    act = [r for r in face if r.get("cam") in ("action", "360", "drone", "fisheye")]
    if not act:
        r36, ev36, it36 = "NA", "no action-cam / GoPro / 360 / drone face clip among %d clips (cameras: %s) - nothing to compare" % (len(rows), cams), []
    else:
        it36 = [{"atom": r["key"], "problem": "%s skin chroma %.1f vs main-camera reference %.1f, hue %.1f vs %.1f" % (r["cam"], r["chroma"], rC, np.mean(r["hue"]), rH), "rule": "rs28"}
                for r in act if r["chroma"] > rC * G["action_skin_dC"] or np.mean(r["hue"]) < rH - 6]
        r36 = "FAIL" if it36 else "PASS"
        ev36 = "action/360/drone face clips %s vs reference skin chroma %.1f hue %.1f (gate chroma x%.2f, hue -6)" % ([(r["key"], r["chroma"]) for r in act], rC, rH, G["action_skin_dC"])
    # k_ref_37 face not a silhouette on the opening and under important phrases
    order = tl_order([r["key"] for r in rows]); first_faces = [k for k in order if any(r["key"] == k and r.get("face_L") is not None for r in rows)][:2]
    it37, ev37 = [], []
    for r in rows:
        if r.get("face_L") is None: continue
        role = ROLE.get(r.get("beat")); important = role in ("teaser", "greeting", "title", "fan_thanks", "final") or r["key"] in first_faces
        sil = r["face_L"] < G["silhouette_L"] and r["face_L"] < G["silhouette_ratio"] * r["frame_L"]
        ev37.append("%s face L %.0f / frame %.0f%s" % (r["key"], r["face_L"], r["frame_L"], " [opening/important]" if important else ""))
        if sil: it37.append({"atom": r["key"], "problem": "face in silhouette: L %.0f vs frame %.0f (role %s)" % (r["face_L"], r["frame_L"], role), "rule": "rs29",
                             "severity": "fail" if important else "warn", "route": "eb-colorist (lift face) / eb-cutter (cover)"})
    r37 = "FAIL" if any(i["severity"] == "fail" for i in it37) else ("NA" if not ev37 else "PASS")
    checks = [chk("k_skin_0", "Тон шкіри як в еталоні", "FAIL" if bad0 or miss else "PASS", ev0 + (" | no K json: %s" % miss if miss else ""), bad0),
              chk("k_skin_1", "Шкіра без чужого відтінку", "FAIL" if bad1 else "PASS", ev1, bad1),
              chk("k_skin_x0", "Модель однакова в усіх сценах", "FAIL" if bad2 else "PASS",
                  "max pairwise skin dE00 %.2f (%s vs %s) over %d face clips; gate %.0f" % (pmax[0], pmax[1], pmax[2], len(face), G["pair_dE_max"]), bad2),
              chk("k_ref_36", "Шкіра в кадрах екшн-камери не помаранчевіша за еталон основної камери.", r36, ev36, it36),
              chk("k_ref_37", "Лице не силуетом у контровому світлі на відкритті й під важливими фразами.", r37,
                  ("face L* vs frame L* on graded frames (silhouette = face L < %.0f AND < %.2f x frame): " % (G["silhouette_L"], G["silhouette_ratio"]) + "; ".join(ev37)) if ev37 else "no face found in any clip", it37)]
    return write(checks, "color", rows, cov)


# ------------------------------------------------------------------ c_even
def edge_luma(T, which):
    K = J(T, "color", "K"); cube = os.path.join(T.outdir, K["params"]["lut"]) if K and K["params"].get("lut") else None
    t = T.s + 0.05 if which == "first" else T.e - 0.08
    f = T.frame(t, width=960); f = ebc.apply_cube(f, cube) if cube else f
    fs = ebc.frame_stats(f); sm = ebc.small(f); lab = ebc.lab(sm); C = np.hypot(lab[..., 1], lab[..., 2])
    return fs["luma"], ebc.skin_stats(f), (K or {}).get("mode"), fs.get("cast_ab"), float(C.mean())


def even_row(T):
    Kp = T.rel("color", T.fid("K") + ".json")
    sha = hashlib.sha1(open(Kp, "rb").read()).hexdigest()[:12] if os.path.exists(Kp) else None
    lf, sf, mode, cf, chf = edge_luma(T, "first"); ll, sl, _, cl, chl = edge_luma(T, "last")
    cam = ebc.camera(P, T.f)
    return {"key": T.key, "f": T.f, "sha": sha, "first": [lf, sf and sf["lab"]], "last": [ll, sl and sl["lab"]], "mode": mode,
            "cast_first": cf, "cast_last": cl, "chroma": round((chf + chl) / 2, 2), "cam": cam["kind"], "model": cam["model"],
            "beat": EDLC.get(T.key, {}).get("beat"), "daypart": T.daypart(),
            "home": "home" in T.src.get("folder", "").lower() or "home" in T.src.get("src", "").lower()}


def c_even():
    state_p = os.path.join(OUT, "40_checks", "c_even_state.json")
    old = json.load(open(state_p)) if os.path.exists(state_p) else None
    rows, cov = collect_rows(even_row)
    meas = {r["key"]: r for r in rows}
    order = tl_order(list(meas))
    # e2e 2026-11-22: neighbours = clips that touch on the TIMELINE; faceless pairs from different raw files = scene change
    ev1, items1, ev35, items35 = [], [], [], []
    for ka, kb in zip(order, order[1:]):
        x, y = meas[ka], meas[kb]
        if x["last"][1] is None and y["first"][1] is None and x["f"] != y["f"]:
            ev1.append("%s->%s scene change, no face (different raw files) - not judged" % (ka, kb))
        else:
            dl = abs(x["last"][0] - y["first"][0]); de = ebc.dE00(x["last"][1], y["first"][1]) if x["last"][1] and y["first"][1] else None
            mood = x["mode"] != y["mode"]
            ev1.append("%s->%s luma %.3f%s%s" % (ka, kb, dl, " skin dE00 %.2f" % de if de is not None else " (no face both sides)", " [day/night mood change: luma free]" if mood else ""))
            if (dl > G["luma_cut"] and not mood) or (de is not None and de > G["pair_dE_max"]):
                items1.append({"atom": "%s|%s" % (ka, kb), "problem": "cut jump luma %.3f skin dE %s" % (dl, de), "rule": "r25"})
        # k_ref_35: white balance (neutral surfaces a*b*) must not jump at a cut inside ONE section (same beat, same daypart)
        if x.get("beat") != y.get("beat"): continue
        if ROLE.get(x.get("beat")) in ("teaser", "title"): continue          # montage of different places by design
        if x["last"][1] is None and y["first"][1] is None and x["f"] != y["f"]: continue
        ca, cb = x.get("cast_last"), y.get("cast_first")
        if not ca or not cb: ev35.append("%s->%s no neutral area on one side" % (ka, kb)); continue
        if (x.get("daypart") and y.get("daypart") and x["daypart"] != y["daypart"]) or x["mode"] != y["mode"]:
            ev35.append("%s->%s daypart/mood change (%s/%s) - WB free" % (ka, kb, x.get("daypart") or x["mode"], y.get("daypart") or y["mode"])); continue
        d = float(np.hypot(ca[0] - cb[0], ca[1] - cb[1]))
        ev35.append("%s->%s neutral a*b* %s -> %s = %.1f" % (ka, kb, ca, cb, d))
        if d > G["wb_jump_ab"]: items35.append({"atom": "%s|%s" % (ka, kb), "problem": "white balance jumps %.1f a*b* units at the cut (section %s)" % (d, x.get("beat")), "rule": "r25"})
    def mean_lab(keys):
        v = [meas[k]["first"][1] for k in keys if meas[k]["first"][1]] + [meas[k]["last"][1] for k in keys if meas[k]["last"][1]]
        return np.mean(v, 0) if v else None
    hk = [k for k in meas if meas[k]["home"]]; sk = [k for k in meas if not meas[k]["home"]]
    mh, ms = mean_lab(hk), mean_lab(sk)
    if mh is not None and ms is not None:
        d0 = ebc.dE00(mh, ms); r0 = "PASS" if d0 <= G["pair_dE_max"] else "FAIL"
        ev0 = "home %s vs street %s: mean skin dE00 %.2f (home %s, street %s)" % (hk, sk[:8], d0, mh.round(1).tolist(), ms.round(1).tolist())
    else: r0, ev0 = "NA", "no home+street face clips in this set (home folder clips %s, others %s)" % (hk, sk[:8])
    if old:
        moved = []
        for k, m in meas.items():
            o = old["clips"].get(k)
            if o and o["sha"] == m["sha"] and m["first"][1] and o["first"][1] and ebc.dE00(m["first"][1], o["first"][1]) > 0.5: moved.append(k)
        changed = [k for k, m in meas.items() if k in old["clips"] and old["clips"][k]["sha"] != m["sha"]]
        r2 = "FAIL" if moved else "PASS"
        ev2 = "vs state %s: changed K %s; untouched clips that moved: %s; neighbours of changed re-checked in k_even_1" % (old["at"], changed or "none", moved or "none")
    else:
        r2, ev2 = "PASS", "first run: baseline state written (%d clips, K sha + skin per clip) to %s" % (len(meas), os.path.relpath(state_p, OUT))
    ebc.save_json(state_p, {"at": datetime.datetime.now().isoformat(timespec="seconds"), "clips": meas}, "c_even_state/2", made_by="c_even")
    # k_ref_34: action cam / GoPro / 360 / drone not more saturated or colder than the main camera in the same section
    act = [r for r in rows if r.get("cam") in ("action", "360", "drone", "fisheye")]
    cams = sorted({"%s %s" % (r.get("model"), r.get("cam")) for r in rows})
    if not act:
        r34, ev34, it34 = "NA", "no action-cam / GoPro / 360 / drone clip among %d clips (cameras: %s)" % (len(rows), cams), []
    else:
        it34, e34 = [], []
        for r in act:
            mains = [m for m in rows if m.get("cam") == "main" and m.get("beat") == r.get("beat")]
            if not mains: e34.append("%s: no main-camera clip in section %s" % (r["key"], r.get("beat"))); continue
            mc = float(np.mean([m["chroma"] for m in mains])); mb = [m.get("cast_first")[1] for m in mains if m.get("cast_first")]
            ratio = r["chroma"] / max(mc, 1e-3); cold = (np.mean(mb) - r["cast_first"][1]) if (mb and r.get("cast_first")) else None
            e34.append("%s %s chroma %.1f vs main %.1f (x%.2f), b* colder by %s" % (r["key"], r["cam"], r["chroma"], mc, ratio, None if cold is None else round(float(cold), 1)))
            if ratio > G["action_sat_ratio"] or (cold is not None and cold > G["action_cold_db"]):
                it34.append({"atom": r["key"], "problem": "%s clip more saturated x%.2f / colder %s than the main camera" % (r["cam"], ratio, cold), "rule": "rs28"})
        r34, ev34 = ("FAIL" if it34 else "PASS"), "; ".join(e34) + " | gates: chroma x%.2f, b* colder <= %.0f" % (G["action_sat_ratio"], G["action_cold_db"])
    checks = [chk("k_even_0", "Дім = вулиця", r0, ev0),
              chk("k_even_1", "Сусідні кадри однакові", "FAIL" if items1 else "PASS", "; ".join(ev1) or "single clip", items1),
              chk("k_even_2", "Правка одного не зламала інший", r2, ev2),
              chk("k_ref_34", "Кадри екшн-камери, GoPro, 360 і дрона не насиченіші й не холодніші за основну камеру в тій самій сцені.", r34, ev34, it34),
              chk("k_ref_35", "Баланс білого не стрибає між кімнатами чи всередині і надворі в одному розділі.", "FAIL" if items35 else ("PASS" if ev35 else "NA"),
                  ("neutral-surface a*b* at cuts inside one section (gate %.0f; teaser/title montages and day/night changes excluded): " % G["wb_jump_ab"] + "; ".join(ev35)) if ev35
                  else "no cut inside one section with a face or the same raw file on both sides (only montage/scene changes)", items35)]
    return write(checks, "color", rows, cov)


# ------------------------------------------------------------------ c_flicker
def c_flicker():
    v = os.path.abspath(a.video) if os.path.exists(a.video) else P.path(a.video)
    pr = ebc.probe(v); h = int(round(320 * pr["h"] / pr["w"] / 2) * 2); fps = pr["fps"]
    # streamed: only per-frame means are kept (a 12 min 1080p final = 22k frames; full frames would need GBs)
    proc = subprocess.Popen(ebc.FF + ["-i", v, "-vf", "scale=320:%d,format=gray" % h, "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    gh, gw = 4, 4; Yl, Tl, Dl = [], [], []; prev = None; fsz = 320 * h
    while True:
        b = proc.stdout.read(fsz)
        if len(b) < fsz: break
        f = np.frombuffer(b, np.uint8).reshape(h, 320).astype(np.float32) / 255
        Yl.append(f.mean()); Tl.append(f[:h - h % gh, :].reshape(gh, h // gh, gw, 320 // gw).mean((1, 3)).ravel())
        if prev is not None: Dl.append(float(np.abs(f - prev).mean()))
        prev = f
    proc.wait(); Y = np.array(Yl); tiles = np.array(Tl); dsc = np.array(Dl)
    cuts = []
    if a.cuts in ("auto", "timeline") and P.exists("50_build/timeline.json") and "FINAL" in v: cuts = P.load("50_build/timeline.json")["cuts"]
    else:
        thr = max(0.08, np.percentile(dsc, 99.5)) if len(dsc) else 1
        cuts = [(i + 1) / fps for i in np.where(dsc > thr)[0]]
    near_cut = lambda i: any(abs(i / fps - c) < 2.5 / fps for c in cuts)

    def spikes(s, thr, maxlen=3):
        ev = []
        for i in range(3, len(s) - 4):
            if near_cut(i): continue
            base = np.median(np.r_[s[i - 3:i], s[i + maxlen + 1:i + maxlen + 4]])
            seg = s[i:i + maxlen]
            if abs(s[i] - base) > thr and abs(s[i - 1] - base) < thr / 2:
                # comes back within maxlen frames -> a blink, not a lighting change
                back = [k for k in range(1, maxlen + 1) if abs(s[i + k] - base) < thr / 2]
                if back: ev.append((round(i / fps, 3), round(float(s[i] - base), 3), back[0]))
        return ev
    e0 = spikes(Y, 0.03)
    et = []
    for k in range(tiles.shape[1]):
        for e in spikes(tiles[:, k], 0.08): et.append((e[0], k, e[1], e[2]))
    et.sort()
    # sustained in-clip luma steps (auto-exposure pumping): 0.5 s windows, change > 0.06 not at a cut
    w = max(1, int(fps / 2)); steps = []
    for i in range(w, len(Y) - w, w):
        if any(i / fps - 0.6 < c < i / fps + 0.6 for c in cuts): continue
        dlt = Y[i:i + w].mean() - Y[i - w:i].mean()
        if abs(dlt) > 0.06: steps.append((round(i / fps, 2), round(float(dlt), 3)))
    # verification pass (Sakura v28 test: unverified tile blinks were all hands entering frame or dissolves): a real blink
    # RETURNS to the same picture -> frame before and frame after are near-identical while the blink frame differs
    def verified(t, n, tile=None):
        p = subprocess.run(ebc.FF + ["-ss", "%.3f" % max(0, t - 2.0 / fps), "-i", v, "-frames:v", str(n + 3), "-vf", "scale=320:%d,format=gray" % h,
                            "-f", "rawvideo", "-"], capture_output=True).stdout
        fr_ = np.frombuffer(p[:len(p) // (320 * h) * 320 * h], np.uint8).reshape(-1, h, 320).astype(np.float32) / 255
        if len(fr_) < n + 3: return False
        if tile is not None:
            r_, c_ = divmod(tile, gw); fr_ = fr_[:, r_ * (h // gh):(r_ + 1) * (h // gh), c_ * (320 // gw):(c_ + 1) * (320 // gw)]
        pre, blink, post = fr_[1], fr_[2], fr_[2 + n]
        dpp, db = float(np.abs(pre - post).mean()), float(np.abs(blink - pre).mean())
        return dpp < 0.02 and db > 3 * dpp
    e0 = [e for e in e0 if verified(e[0], e[2])]
    et = [e for e in et if verified(e[0], e[3], e[1])]
    it0 = [{"atom": "t=%.2f" % t, "problem": "frame luma blink %+.3f for %d fr" % (d, n)} for t, d, n in e0] + \
          []
    step_note = "; unverified 0.5 s luma steps (dissolves / real light changes / AE pumping - agent looks if in one clip): %s" % steps[:20]
    blinks_long = [e for e in et if e[3] >= 2]; blinks_1 = [e for e in et if e[3] == 1]
    it1 = [{"atom": "t=%.2f" % t, "problem": "tile %d blinks %+.3f for %d frames" % (k, d, n)} for t, k, d, n in blinks_long]
    it2 = [{"atom": "t=%.2f" % t, "problem": "tile %d 1-frame flash %+.3f (leftover / bad splice?)" % (k, d)} for t, k, d, n in blinks_1]
    checks = [chk("k_flicker_0", "Стрибок яскравості в кадрі", "FAIL" if it0 else "PASS",
                  "%s: %d frames, %d cuts excluded; verified whole-frame blinks %d (>0.03, returns to the same picture within 3 fr)" % (os.path.basename(v), len(Y), len(cuts), len(e0)) + step_note, it0[:30]),
              chk("k_flicker_1", "Мерехтіння графіки", "FAIL" if it1 else "PASS",
                  "verified 4x4 tile blinks of 2-3 frames (>0.08, same picture before/after) outside cuts: %d. Graphics alpha flicker inside a tile smaller than 1/16 frame is NOT seen by this metric - motion critic checks gfx renders" % len(it1), it1[:30]),
              chk("k_flicker_2", "Блимання залишків старого", "FAIL" if it2 else "PASS",
                  "verified 1-frame tile flashes outside cuts: %d (leftover frames of old inserts / bad splices show as 1-frame flashes)" % len(it2), it2[:30])]
    return write(checks, os.path.relpath(v, P.root) if v.startswith(P.root) else v)


# ------------------------------------------------------------------ c_look
def read_frames(path, n=None, width=1920, start=0.0, count=None):
    pr = ebc.probe(path); h = int(round(width * pr["h"] / pr["w"] / 2) * 2)
    # frames picked by INDEX, not -ss: -ss on the grainy look renders landed on other frames than on the graded ones
    n0 = int(round(start * pr["fps"])); args = ebc.FF + ["-i", path]
    if count: args += ["-frames:v", str(count)]
    raw = subprocess.run(args + ["-vf", "select='gte(n\\,%d)',scale=%d:%d,format=bgr24" % (n0, width, h), "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, width, 3)


def face_box(bgr):
    s = ebc.small(bgr); h0, w0 = s.shape[:2]
    d = cv2.FaceDetectorYN.create(ebc.face_region.__globals__["_YN"], "", (w0, h0), 0.8); _, fc = d.detect(s)
    if fc is None or not len(fc): return None, None
    f = fc[np.argmax(fc[:, 2] * fc[:, 3])]; sc = bgr.shape[1] / w0
    return (f[:4] * sc).astype(int), f


_REC = None


def identity(bgr, raw_face):
    global _REC
    if _REC is None: _REC = cv2.FaceRecognizerSF.create("/Volumes/CLAUDE/2_Apps/_resources/models/face/face_recognition_sface_2021dec.onnx", "")
    s = ebc.small(bgr); al = _REC.alignCrop(s, raw_face); return _REC.feature(al)


def hf_energy(g, m, presmooth=0.0):
    g = g.astype(np.float32)
    if presmooth: g = cv2.GaussianBlur(g, (0, 0), presmooth)   # sigma 1: removes the deliberate 1-px grain, keeps pores
    lap = cv2.Laplacian(g, cv2.CV_32F, ksize=3); return float(lap[m].var()) if m.sum() > 200 else None




def look_row(T):
    L = J(T, "look", "L"); key = T.clip or T.key
    rd = os.path.dirname(T.rel("renders", "x"))
    gp, lp = os.path.join(rd, key + "_graded.mp4"), os.path.join(rd, key + "_look.mp4")
    if not L or not (os.path.exists(gp) and os.path.exists(lp)): return {"key": key, "missing": True}
    if os.path.getmtime(lp) + 1 < os.path.getmtime(T.rel("look", T.fid("L") + ".json")):
        return {"key": key, "missing": True, "why": "look render older than L json (re-run render.py --variants look)"}
    # e2e 2026-11-22: a 1.0 s clip (teaser C013) has no frames after t=1.0 -> start at <= 1/3 of the render
    _st = min(1.0, float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", gp], capture_output=True, text=True).stdout.strip() or 3.0) / 3)
    G_ = read_frames(gp, count=12, start=_st); Lf = read_frames(lp, count=12, start=_st)
    if not len(G_) or not len(Lf): return {"key": key, "missing": True}
    n = min(len(G_), len(Lf)); G_, Lf = G_[:n], Lf[:n]
    g0, l0 = G_[n // 2], Lf[n // 2]
    bx, raw_face = face_box(g0)
    r = {"key": key, "preset_hash": L["preset_hash"], "grade": L.get("grade_family"), "bg_blur": L["bg_blur"], "retouch_on": bool(L.get("retouch"))}
    gg, lg = cv2.cvtColor(g0, cv2.COLOR_BGR2GRAY), cv2.cvtColor(l0, cv2.COLOR_BGR2GRAY)
    if bx is not None:
        x, y, w, h = bx; fm = np.zeros(gg.shape, bool); fm[max(0, y):y + h, max(0, x):x + w] = True
        sm = ebc.skin_mask(g0) & fm
        eg, el = hf_energy(gg, sm, 1.0), hf_energy(lg, sm, 1.0)
        r["texture_ratio"] = round(el / eg, 3) if eg and el else None
        try:
            fl = face_box(l0)[1]
            if fl is not None:
                identity(g0, raw_face)
                r["id_cos"] = round(float(_REC.match(identity(g0, raw_face), identity(l0, fl), cv2.FaceRecognizerSF_FR_COSINE)), 3)
        except Exception as e:
            r["id_err"] = str(e)[:80]
        D = [cv2.GaussianBlur(cv2.absdiff(cv2.cvtColor(Lf[i], cv2.COLOR_BGR2GRAY), cv2.cvtColor(G_[i], cv2.COLOR_BGR2GRAY)).astype(np.float32), (0, 0), 4)[fm] for i in range(n)]
        dd = [float(np.abs(D[i] - D[i - 1]).mean()) for i in range(1, n)]; dm = float(np.mean([d.mean() for d in D]))
        r["delta_mean"] = round(dm, 2); r["delta_jitter"] = round(float(np.mean(dd)), 3)
        crop = lambda im: cv2.resize(im[max(0, y):y + h, max(0, x):x + w], (2 * w, 2 * h), interpolation=cv2.INTER_NEAREST)
        man = os.path.join(rd, key + "_look_200pct.jpg")
        cv2.imwrite(man, np.hstack([crop(g0), crop(l0)]), [cv2.IMWRITE_JPEG_QUALITY, 92]); r["frame_200"] = os.path.basename(man)
    def noise(im):
        yc = cv2.cvtColor(im, cv2.COLOR_BGR2YCrCb).astype(np.float32); g = yc[..., 0]
        grad = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
        m = (g < 70) & (grad < np.percentile(grad, 40))
        if m.sum() < 3000: return None
        hf = lambda p: float(1.4826 * np.median(np.abs((p - cv2.GaussianBlur(p, (0, 0), 1.5))[m])))
        return hf(g), (hf(yc[..., 1]) + hf(yc[..., 2])) / 2
    # shadow noise over 3 frames (one frame was noisy as a measure: grain is temporal)
    ns = [(noise(G_[i]), noise(Lf[i])) for i in (0, n // 2, n - 1)]; ns = [x for x in ns if x[0] and x[1]]
    if ns:
        r["noise_luma"] = [round(float(np.median([x[0][0] for x in ns])), 2), round(float(np.median([x[1][0] for x in ns])), 2)]
        r["noise_chroma"] = [round(float(np.median([x[0][1] for x in ns])), 2), round(float(np.median([x[1][1] for x in ns])), 2)]
    e = cv2.Canny(gg, 80, 160) > 0; e = cv2.dilate(e.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    hg, hl = hf_energy(gg, e), hf_energy(lg, e); r["edge_hf_ratio"] = round(hl / hg, 3) if hg and hl else None
    import colour
    sg, sl_ = ebc.small(g0), ebc.small(l0)
    r["look_dE"] = round(float(colour.delta_E(ebc.lab(sg).reshape(-1, 3)[::7], ebc.lab(sl_).reshape(-1, 3)[::7], method="CIE 2000").mean()), 2)
    # k_look_vis: how visible the GRADE is - low-pass (64 px wide, grain and retouch gone) mean dE00 graded -> look
    lp_g = cv2.resize(g0, (64, int(64 * g0.shape[0] / g0.shape[1])), interpolation=cv2.INTER_AREA)
    lp_l = cv2.resize(l0, lp_g.shape[1::-1], interpolation=cv2.INTER_AREA)
    r["vis_dE"] = round(float(colour.delta_E(ebc.lab(lp_g).reshape(-1, 3), ebc.lab(lp_l).reshape(-1, 3), method="CIE 2000").mean()), 2)
    fs_g, fs_l = ebc.frame_stats(g0), ebc.frame_stats(l0)
    r["clip_hi"] = [fs_g["clip_hi_pct"], fs_l["clip_hi_pct"]]
    labl = ebc.lab(sl_); Cl = np.hypot(labl[..., 1], labl[..., 2]); r["chroma_mean"] = round(float(Cl.mean()), 2)
    # overcast white sky: top third mostly near-white and flat (k_ref_38 "затягнуте біле небо оброблене")
    top = labl[: labl.shape[0] // 3]; r["white_sky_pct"] = round(float(((top[..., 0] > 92) & (np.hypot(top[..., 1], top[..., 2]) < 6)).mean() * 100), 1)
    stg, stl = ebc.skin_stats(g0), ebc.skin_stats(l0)
    r["skin_lab"] = stl and stl["lab"]
    if stg and stl:
        r["skin_dE_look"] = ebc.dE00(stg["lab"], stl["lab"]); r["skin_hue_look"] = stl["hue"]
        sm2 = ebc.skin_mask(l0); r["skin_clip_pct"] = round(float((l0[sm2.astype(bool)].max(1) >= 250).mean() * 100), 2) if sm2.sum() > 200 else None
    if L["bg_blur"]:
        mj = os.path.join(T.outdir, "look", T.fid("L") + "_matte.json"); r["matte"] = json.load(open(mj)) if os.path.exists(mj) else None
    return r


def c_look():
    rows, cov = collect_rows(look_row)
    items = {k: [] for k in ["0", "1", "2", "3", "4", "6", "y0", "y1", "vis", "38", "39"]}
    ok = [r for r in rows if not r.get("missing")]
    miss = ["%s%s" % (r["key"], " (%s)" % r["why"] if r.get("why") else "") for r in rows if r.get("missing")]
    hashes = {r["preset_hash"] for r in ok}
    man_frames = [r["frame_200"] for r in ok if r.get("frame_200")]
    def flag(k, cond, msg, **kw):
        for r in ok:
            if cond(r): items[k].append(dict({"atom": r["key"], "problem": msg(r)}, **kw))
    flag("1", lambda r: r.get("texture_ratio") is not None and r["texture_ratio"] < G["texture_min"], lambda r: "skin texture ratio %.2f < %.2f (plastic)" % (r["texture_ratio"], G["texture_min"]))
    # round 2: k_look_2 needs relative AND absolute floor (C030 0.04->0.13 on very clean shadows is invisible)
    flag("2", lambda r: r.get("noise_chroma") and r["noise_chroma"][1] > r["noise_chroma"][0] * G["chroma_noise_max_ratio"] + 0.05
         and r["noise_chroma"][1] > G.get("chroma_noise_abs_floor", 0.5),
         lambda r: "shadow chroma noise up %s" % r["noise_chroma"], route="eb-colorist look.py")
    flag("3", lambda r: r.get("edge_hf_ratio") and r["edge_hf_ratio"] > G["sharp_max"], lambda r: "edge HF ratio %.2f > %.1f (oversharpened)" % (r["edge_hf_ratio"], G["sharp_max"]))
    flag("4", lambda r: r["look_dE"] > G["look_dE_max"], lambda r: "look changes the frame by mean dE00 %.2f > %.1f" % (r["look_dE"], G["look_dE_max"]))
    flag("y0", lambda r: (r.get("texture_ratio") is not None and r["texture_ratio"] < G["texture_min"]) or (r.get("retouch_on", True) and r.get("delta_jitter") is not None and r.get("delta_mean") and r["delta_jitter"] > max(0.6, 0.35 * r["delta_mean"])),   # round 2: no retouch on the clip -> the delta jitter is grain, not a floating mask
         lambda r: "retouch visible/floating: texture %s, delta jitter %s vs mean %s" % (r.get("texture_ratio"), r.get("delta_jitter"), r.get("delta_mean")))
    flag("y1", lambda r: r.get("id_cos") is not None and r["id_cos"] < G["id_cos_min"], lambda r: "SFace cos graded->look %.3f < %.2f" % (r["id_cos"], G["id_cos_min"]))
    lo, hi = G["look_vis"]
    flag("vis", lambda r: r.get("vis_dE") is not None and not lo <= r["vis_dE"] <= hi, lambda r: "grade %s: low-pass dE00 graded->look %.2f outside %.1f..%.1f" % ("invisible" if r["vis_dE"] < lo else "too heavy", r["vis_dE"], lo, hi),
         route="eb-colorist look_style.py --force --strength")
    flag("vis", lambda r: r.get("skin_dE_look") is not None and (r["skin_dE_look"] > G["look_skin_dE_max"] or not G["hue"][0] <= r["skin_hue_look"] <= G["hue"][1]),
         lambda r: "look moves her skin dE00 %.2f (gate %.1f) hue %.1f" % (r["skin_dE_look"], G["look_skin_dE_max"], r["skin_hue_look"]), rule="r67")
    vis = [r["vis_dE"] for r in ok if r.get("vis_dE") is not None]; vmed = float(np.median(vis)) if vis else 0.0
    if vis and vmed < G["look_vis_median_min"]:
        items["vis"].append({"atom": "video", "problem": "median grade visibility %.2f < %.1f: the look is subtle to invisible" % (vmed, G["look_vis_median_min"]), "route": "eb-colorist look_style.py --force --strength 1.3"})
    flag("38", lambda r: r["clip_hi"][1] > G["clip_hi_max"] and r["clip_hi"][1] > r["clip_hi"][0] + G["hi_clip_add"], lambda r: "look clips whites %.2f%% (graded %.2f%%)" % (r["clip_hi"][1], r["clip_hi"][0]))
    flag("38", lambda r: (r.get("skin_clip_pct") or 0) > G["skin_clip_max"], lambda r: "skin clipped %.2f%% of skin pixels" % r["skin_clip_pct"])
    flag("38", lambda r: r.get("white_sky_pct", 0) > 25 and r["clip_hi"][1] > 1.0, lambda r: "overcast white sky %.0f%% of the top third, clipped %.2f%% - not treated" % (r["white_sky_pct"], r["clip_hi"][1]), severity="doubt")
    mono = [r for r in ok if r.get("chroma_mean", 99) < 3.0]
    for r in mono: items["39"].append({"atom": r["key"], "problem": "B&W/colour-effect clip (mean chroma %.1f): needs ONE meaning for the whole video and 1-3 s" % r["chroma_mean"], "severity": "doubt"})
    bl = [r for r in ok if r["bg_blur"]]
    r0 = "NA" if not bl else ("FAIL" if any(not (r.get("matte") or {}).get("edge_ok") for r in bl) else "MANUAL")
    ev0 = "no clip uses background blur" if not bl else "; ".join("%s edge_flicker %s band %s%%" % (r["key"], (r.get("matte") or {}).get("edge_flicker"), (r.get("matte") or {}).get("edge_band_pct")) for r in bl) + \
        " + agent must look at look/L*_matte_check.jpg at 200%"
    fmt = lambda f: "; ".join("%s %s" % (r["key"], f(r)) for r in ok) or "no rendered clips"
    sk = [r["skin_lab"] for r in ok if r.get("skin_lab")]
    pmax = max([ebc.dE00(x, y) for i, x in enumerate(sk) for y in sk[i + 1:]] or [0])
    fx = [c["id"] for c in EDLC.values() if c.get("fx") and str((c.get("fx") or {}).get("type", "")).lower() in ("bw", "mono", "b&w", "colour_flash", "color_flash", "glitch")]
    r39 = "NA" if not mono and not fx else ("FAIL" if any(i.get("severity") != "doubt" for i in items["39"]) else "MANUAL")
    checks = [
        chk("k_look_0", "Контур волосся чистий при розмитому фоні", r0, ev0),
        chk("k_look_1", "Шкіра не як пластик", "FAIL" if items["1"] else "PASS", "texture ratio (skin Laplacian var look/graded, gate >= %.2f): " % G["texture_min"] + fmt(lambda r: r.get("texture_ratio")), items["1"]),
        chk("k_look_2", "Нема шуму в тінях", "FAIL" if items["2"] else "PASS", "shadow noise graded->look luma / chroma, median of 3 frames (8-bit units; luma includes the deliberate grain): " + fmt(lambda r: "%s / %s" % (r.get("noise_luma"), r.get("noise_chroma"))), items["2"]),
        chk("k_look_3", "Не перегострено", "FAIL" if items["3"] else "PASS", "edge HF ratio look/graded (gate <= %.1f): " % G["sharp_max"] + fmt(lambda r: r.get("edge_hf_ratio")), items["3"]),
        chk("k_look_4", "Ефекти ледь помітні", "FAIL" if items["4"] else "PASS", "mean dE00 look vs graded, full detail incl. grain (gate <= %.1f): " % G["look_dE_max"] + fmt(lambda r: r["look_dE"]), items["4"]),
        chk("k_look_5", "Виглядає як камера, не телефон", "MANUAL",
            "agent opens renders/<key>_board.jpg (before|graded|look) and <key>_look_200pct.jpg for every clip and answers: cleaner shadows? "
            "face lit and separated from background? no crunchy phone sharpening / HDR halos? still natural colour? the grade visible and tasteful? Files: " + ", ".join(man_frames)),
        chk("k_look_6", "Вигляд однаковий у всіх кадрах", "PASS" if len(hashes) == 1 and pmax <= G["pair_dE_max"] else "FAIL",
            "look preset hashes %s (must be one); max skin dE00 between clips after look %.2f (gate %.0f)" % (sorted(hashes), pmax, G["pair_dE_max"])),
        chk("k_look_y0", "Ретуш не видно: нема пластику, маска не пливе в русі", "FAIL" if items["y0"] else "MANUAL",
            "texture + retouch-delta jitter over 12 frames: " + fmt(lambda r: "tex %s jit %s/mean %s" % (r.get("texture_ratio"), r.get("delta_jitter"), r.get("delta_mean"))) +
            " ; then agent looks at *_look_200pct.jpg (left graded, right look): pores kept, no smeared patch edge, eyes/lips/brows sharp", items["y0"]),
        chk("k_look_y1", "Вона схожа на себе в усіх кадрах", "FAIL" if items["y1"] else "PASS", "SFace cosine graded->look per clip (gate >= %.2f): " % G["id_cos_min"] + fmt(lambda r: r.get("id_cos")), items["y1"]),
        chk("k_look_vis", "Грейд видно, але не важкий; шкіра лишається природною", "FAIL" if items["vis"] else "PASS",
            "grade visibility = low-pass (64 px) mean dE00 graded->look, corridor %.1f..%.1f per clip, median >= %.1f (median %.2f): " % (lo, hi, G["look_vis_median_min"], vmed) +
            fmt(lambda r: "%s%s" % (r.get("vis_dE"), (" skin dE %.2f hue %.1f" % (r["skin_dE_look"], r["skin_hue_look"])) if r.get("skin_dE_look") is not None else "")) +
            " | grade family %s" % sorted({str(r.get("grade")) for r in ok}), items["vis"]),
        chk("k_ref_38", "Білі (небо, одяг) і шкіра не вигоряють; затягнуте біле небо оброблене.", "FAIL" if any(i.get("severity") != "doubt" for i in items["38"]) else "PASS",
            "whites clipped (Y>=250) graded->look %% (gate <= %.1f%% or not raised > %.1f pp); skin clipped %% (gate %.1f); white overcast sky %% of top third: " % (G["clip_hi_max"], G["hi_clip_add"], G["skin_clip_max"]) +
            fmt(lambda r: "%s skin %s sky %s" % (r["clip_hi"], r.get("skin_clip_pct"), r.get("white_sky_pct"))), items["38"]),
        chk("k_ref_39", "Ч/Б чи кольоровий ефект має одне значення на все відео і триває 1-3 с.", r39,
            ("no B&W / colour-flash / glitch effect: every look frame has mean chroma >= 3 (%s) and no edl fx of that type" % fmt(lambda r: r.get("chroma_mean"))) if r39 == "NA"
            else "effect clips %s, edl fx %s: agent confirms ONE meaning for the whole video and 1-3 s each" % ([r["key"] for r in mono], fx), items["39"])]
    if miss: checks.append(chk("k_look_missing", "renders/L json present", "FAIL", "missing or stale render / L json: %s" % miss))
    return write(checks, "look", rows, cov)


# ------------------------------------------------------------------ c_quality
def clip_frames_small(T, fps=4, width=160):
    """all frames of the clip range at `fps`, small (k_ref_60 artefact scan) - one ffmpeg call, normalised like the grade."""
    ia, nf = T.norm(True); h = int(round(width * (T.info["h"] if T.src.get("rotation", 0) in (0, 180, -180) else T.info["w"]) /
                                          (T.info["w"] if T.src.get("rotation", 0) in (0, 180, -180) else T.info["h"]) / 2) * 2)
    chain = ",".join(x for x in [nf, "fps=%g" % fps, "scale=%d:%d" % (width, h), "format=bgr24"] if x)
    raw = subprocess.run(ebc.FF + ia + ["-ss", "%.3f" % T.s, "-t", "%.3f" % (T.e - T.s), "-i", T.path, "-vf", chain, "-f", "rawvideo", "-"], capture_output=True).stdout
    if not raw and ia:
        chain = ",".join(x for x in [ebc.SW_NORM if T.hdr else "", "fps=%g" % fps, "scale=%d:%d" % (width, h), "format=bgr24"] if x)
        raw = subprocess.run(ebc.FF + ["-ss", "%.3f" % T.s, "-t", "%.3f" % (T.e - T.s), "-i", T.path, "-vf", chain, "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw[:len(raw) // (width * h * 3) * width * h * 3], np.uint8).reshape(-1, h, width, 3)


def artefacts(frames):
    """[(index, kind)] black / flat test-like frames and colour bars."""
    out = []
    for i, f in enumerate(frames):
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
        if g.mean() < 0.03 and g.std() < 0.02: out.append((i, "black frame")); continue
        if g.std() < 0.008: out.append((i, "flat single-colour frame")); continue
        hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV).astype(np.float32)
        col_std = hsv[: int(f.shape[0] * 0.66)].std(0).mean()                 # bars: columns uniform top->bottom ...
        col_sat = hsv[: int(f.shape[0] * 0.66), :, 1].mean()
        hue_steps = np.abs(np.diff(hsv[: int(f.shape[0] * 0.66), :, 0].mean(0))) > 12   # ... and hue jumps between bands
        if col_std < 6 and col_sat > 120 and 5 <= hue_steps.sum() <= 20: out.append((i, "colour bars / test pattern"))
    return out


def quality_row(T):
    key = T.clip or T.key; S = J(T, "stab", "T"); cam = ebc.camera(P, T.f)
    r = {"key": key, "f": T.f, "cam": cam["kind"], "model": cam["model"], "lens": cam["lens"], "items": {}, "ev": {}}
    def add(k, ev=None, item=None):
        if ev: r["ev"].setdefault(k, []).append(ev)
        if item: r["items"].setdefault(k, []).append(dict({"atom": key}, **item))
    if S:
        b, af = S["before"], S.get("after") or S["before"]
        add("0", "%s %s shake %.3f->%.3f%% jitter %.3f->%.3f crop %.1f%%" % (key, S["decision"], b.get("shake_pct", 0), af.get("shake_pct", 0), b.get("jitter_pct", 0), af.get("jitter_pct", 0), S["crop_pct"]))
        if S["decision"] == "replace" or af.get("shake_pct", 0) > G["shake_res_max"] or af.get("jitter_pct", 0) > G["jitter_res_max"]:
            add("0", None, {"problem": "shake after %s / jitter %s (%s)" % (af.get("shake_pct"), af.get("jitter_pct"), S["decision"]), "rule": "r9" if S["decision"] == "replace" else "r8"})
    else:
        add("0", "%s no stab json (run stab.py)" % key, {"problem": "shake not measured"})
    fr = [T.frame(t, width=1280) for t in critic_times(T, 4)]
    sharp, fb, faceh = [], [], []
    for f in fr:
        bx, _ = face_box(f); g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        if bx is not None:
            x, y, w, h = bx; roi = g[max(0, y):y + h, max(0, x):x + w]; faceh.append(h / f.shape[0])
            if roi.size > 400: sharp.append(float(cv2.Laplacian(roi, cv2.CV_32F).var()) / max(1.0, float(roi.std()) ** 2) * 100)
        fb.append(ebc.frame_stats(f))
    if sharp:
        add("1", "%s face sharpness %s" % (key, [round(s, 1) for s in sharp]))
        if min(sharp) < 0.35 * max(sharp): add("1", None, {"problem": "face sharpness drops to %.0f%% of best frame" % (100 * min(sharp) / max(sharp))})
    hi = np.mean([s["clip_hi_pct"] for s in fb]); lo = np.mean([s["clip_lo_pct"] for s in fb])
    add("2", "%s clip hi %.2f%% lo %.2f%%" % (key, hi, lo))
    if hi > G["clip_hi_max"]: add("2", None, {"problem": "highlight clip %.2f%%" % hi})
    if lo > 25: add("2", None, {"problem": "crushed blacks %.1f%%" % lo})
    hits = 0
    for f in fr:
        g = cv2.cvtColor(cv2.resize(f, (320, int(320 * f.shape[0] / f.shape[1]))), cv2.COLOR_BGR2GRAY).astype(np.float32)
        tex = cv2.GaussianBlur(np.abs(cv2.Laplacian(g, cv2.CV_32F)), (0, 0), 6); thr = np.percentile(tex, 50) * 0.15
        for strip in (tex[:, :32], tex[:, -32:], tex[-24:, :]):
            if (strip < thr).mean() > 0.6: hits += 1; break
    add("3", "%s edge-blob frames %d/4" % (key, hits))
    if hits >= 2: add("3", None, {"problem": "textureless blob at frame edge in %d/4 frames - finger? agent must look" % hits})
    fl = []
    for f in fr:
        hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV); fl.append(round(float(((hsv[..., 2] > 235) & (hsv[..., 1] < 40)).mean()) * 100, 1))
    add("4", "%s bright-veil %%: %s" % (key, fl))
    if max(fl) > 15: add("4", None, {"problem": "large bright veil %s%% - flare or sky? agent must look" % max(fl)})
    add("5", "%s pan %.1f%%/s" % (key, (S or {}).get("before", {}).get("pan_pct_per_s", -1)))
    if S and S["before"].get("pan_pct_per_s", 0) > 25: add("5", None, {"problem": "very fast camera move %.0f%%/s - adjusting camera?" % S["before"]["pan_pct_per_s"]})
    board = os.path.join(OUT, "40_checks", "quality", "quality_%s.jpg" % key); os.makedirs(os.path.dirname(board), exist_ok=True)
    cv2.imwrite(board, np.hstack([cv2.resize(f, (480, int(480 * f.shape[0] / f.shape[1]))) for f in fr]), [cv2.IMWRITE_JPEG_QUALITY, 85]); r["board"] = os.path.relpath(board, OUT)
    # k_ref_60 technical artefacts over the WHOLE clip range at 4 fps
    small = clip_frames_small(T); art = artefacts(small)
    add("60", "%s %d frames @4fps: %s" % (key, len(small), ("%d artefact frames" % len(art)) if art else "clean"))
    if not len(small): add("60", None, {"problem": "could not decode the clip range for the artefact scan", "severity": "doubt"})
    for i, kind in art[:5]: add("60", None, {"problem": "%s at raw %.2f s" % (kind, T.s + i / 4.0), "raw_t": round(T.s + i / 4.0, 2)})
    # k_ref_63 360 / fisheye face in close-up; k_ref_64 lav mic / phone in hand in close-ups (framing incl. the edl punch)
    punch = (EDLC.get(key, {}).get("punch") or {}).get("scale", 1.0) or 1.0
    fh = round(float(max(faceh) * punch), 3) if faceh else None
    r["face_h"] = fh; r["punch"] = punch
    if fh is not None and fh >= G["closeup_face_h"] and cam["kind"] in ("360", "fisheye", "action"):
        add("63", None, {"problem": "%s camera face close-up (face %.0f%% of height) - distortion" % (cam["kind"], fh * 100), "rule": "rs28"})
    if fh is not None and fh >= G["closeup_face_h"] and cam["kind"] == "ultrawide":
        add("63", None, {"problem": "ultra-wide lens face close-up (face %.0f%%): check distortion" % (fh * 100), "severity": "doubt"})
    shot = next((s for s in P.load("10_analysis/shots.json", default={"shots": []})["shots"] if s.get("id") == T.shot), None) if T.shot else None
    desc = ((shot or {}).get("desc") or "").lower()
    if fh is not None and fh >= G["closeup_face_h"]:
        mention = re.search(r"\bmic|microphone|lav|lapel|phone in (her )?hand|selfie stick|holding (a |her )?phone", desc)
        add("64", "%s close-up (face %.0f%% of height incl. punch x%.2f)%s" % (key, fh * 100, punch, " - shot desc mentions '%s'" % mention.group(0) if mention else ""),
            {"problem": "close-up: lav mic / phone in hand may sit at the crop edge - agent looks at %s" % os.path.relpath(board, OUT), "severity": "doubt" if not mention else "fail",
             "route": "eb-cutter (reframe/punch) or eb-vfx (paint out)"} )
    elif fh is not None:
        add("64", "%s not a close-up (face %.0f%% of height incl. punch x%.2f)" % (key, fh * 100, punch))
    # punch sharpness on 4K output (fork A need, 2026-11-22): a static punch-cut of scale s keeps 1/s of the source lines
    if punch > 1.0:
        out_h = (P.load("20_plan/edl.json").get("size") or [3840, 2160])[1]; src_h = min(T.info["w"], T.info["h"])
        eff = src_h / punch / out_h
        r["punch_res"] = round(eff, 3)
        add("punch", "%s punch x%.2f keeps %.0f%% of output lines" % (key, punch, eff * 100))
        if eff < 1 / G["punch_max_4k"]: add("punch", None, {"problem": "punch x%.2f leaves %.0f%% of the output resolution (soft)" % (punch, eff * 100), "route": "eb-cutter"})
        elif eff < 1 / G["punch_warn_4k"] + 1e-6 and punch > G["punch_warn_4k"] + 1e-6: add("punch", None, {"problem": "punch x%.2f at the softness limit" % punch, "severity": "warn"})
    return r


def c_quality():
    rows, cov = collect_rows(quality_row)
    it = lambda k: [i for r in rows for i in r["items"].get(k, [])]
    ev = lambda k: "; ".join(e for r in rows for e in r["ev"].get(k, []))
    hard = lambda k: [i for i in it(k) if i.get("severity", "fail") == "fail"]
    R = lambda k: "FAIL" if hard(k) else "PASS"
    man = [r["board"] for r in rows if r.get("board")]
    cams = sorted({"%s (%s)" % (r.get("lens"), r.get("cam")) for r in rows})
    wide = [r for r in rows if r.get("cam") in ("360", "fisheye", "action", "ultrawide")]
    closeups = [r["key"] for r in rows if (r.get("face_h") or 0) >= G["closeup_face_h"]]
    r64 = ("MANUAL" if it("64") and not hard("64") else R("64")) if closeups else ("PASS" if any(r.get("face_h") for r in rows) else "NA")
    checks = [chk("k_quality_0", "Тряска", R("0"), ev("0") + " | gates: residual shake <= %.1f%%, jitter <= %.2f%%" % (G["shake_res_max"], G["jitter_res_max"]), it("0")),
              chk("k_quality_1", "Розфокус", R("1"), ev("1") or "no face frames (sharpness not measured: agent looks)", it("1")),
              chk("k_quality_2", "Пересвіт або темрява", R("2"), ev("2"), it("2")),
              chk("k_quality_3", "Палець на об'єктиві", "MANUAL" if it("3") else "PASS", ev("3") + (" | flagged -> agent looks at the quality boards" if it("3") else ""), it("3")),
              chk("k_quality_4", "Блік", "MANUAL" if it("4") else "PASS", ev("4") + (" | flagged -> agent looks" if it("4") else ""), it("4")),
              chk("k_quality_5", "Вона поправляє камеру", "MANUAL" if it("5") else "PASS", ev("5") + " (fast-move heuristic; a slow hand reach is not caught: agent watches the clip ends)", it("5")),
              chk("k_quality_6", "Модель виглядає невдало", "MANUAL", "agent looks at " + ", ".join(man) + ": unflattering angle/expression/light that retouch cannot fix -> r43 (save, keep if content matters, else cut)"),
              chk("k_quality_y0", "Кадр поза дублем: вона виглядає гарно", "NA", "cutter's check (out-of-take frames are chosen by the cutter); colorist does not choose takes"),
              chk("k_quality_y1", "Нема чорних смуг і розмитих боків у вертикальних кадрів", "NA" if not any(T.src.get("vertical") for T in TG) else "MANUAL",
                  "vertical sources in set: %s (vt_* handling is the cutter's/assembler's; agent checks the assembled frame)" % [T.key for T in TG if T.src.get("vertical")]),
              chk("k_quality_y2", "Домальовані краї не видають себе й не пливуть", "NA", "no vt_outpaint clips handled by the colorist"),
              chk("k_ref_60", "Нема технічних артефактів: кольорові смуги, тестові кадри, випадкові чорні кадри.", R("60"),
                  "whole clip range decoded at 4 fps, 160 px: black (mean<0.03, std<0.02), flat single-colour (std<0.008), colour bars (uniform saturated columns + 5-20 hue steps): " + ev("60"), it("60")),
              chk("k_ref_63", "Обличчя з 360-камери чи риб'ячого ока не стоїть у крупному плані з викривленням.", (R("63") if not it("63") or hard("63") else "MANUAL") if wide else "NA",
                  ("wide/360/action clips %s: face close-up >= %.0f%% of height flagged" % ([(r["key"], r["cam"], r.get("face_h")) for r in wide], G["closeup_face_h"] * 100)) if wide
                  else "no 360 / fisheye / action / ultra-wide source among %d clips (lenses: %s)" % (len(rows), cams), it("63")),
              chk("k_ref_64", "Петлички й телефон у руці не лізуть у крупні плани, де їх можна обрізати.", r64,
                  ("close-ups (face >= %.0f%% of height incl. punch): %s; " % (G["closeup_face_h"] * 100, closeups or "none") + ev("64")) if any(r.get("face_h") for r in rows) else "no face in any clip - no close-up", it("64")),
              chk("k_quality_punch", "Пунч не м'якне на 4K", "FAIL" if hard("punch") else "PASS",
                  ev("punch") or "no punched clip", it("punch"))]
    return write(checks, "stab", rows, cov)


{"c_skin": c_skin, "c_even": c_even, "c_flicker": c_flicker, "c_look": c_look, "c_quality": c_quality}[a.critic]()
