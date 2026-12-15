#!/usr/bin/env python3
"""c_vfx.py - critic "Критик оживлень" (maker != critic: run by a different agent than the one that composited).

  c_vfx.py <project> [--crops]        measure every 30_elements/vfx/V##/spec.json, extract frames + 200 % crops for the
                                      agent look into 40_checks/c_vfx/V##/, merge 40_checks/c_vfx_look.json, write 40_checks/c_vfx__vfx.json (CONTRACTS v2)
  c_vfx.py <project> --look-template  write an empty 40_checks/c_vfx_look.json for the looking agent to fill

Thresholds (where they come from):
  matte jitter (mean abs alpha change in the edge band after flow compensation): <= 0.05 for talking shots - measured on
     Sakura F87 home talk 0.028-0.037 (looked clean at 200 %), walking F48 0.08-0.11 (visible edge boil). PROVISIONAL.
  halo_out (fat matte: her edge pixels that look like the wall) / halo_in (thin: background-labelled pixels that look like her
     hair), fractions 0..1: <= 0.4. Calibrated on F87 frame 45: real Vision matte 0.22 / 0.04, same matte dilated 6 px 0.92 /
     0.05, eroded 6 px 0.03 / 0.81; render means F87 0.08 / 0.04, F48 0.05 / 0.05. A blurred (soft) matte is NOT caught (0.16).
  track: step error p95 <= 0.5 px (measured 0.12-0.19 on F45/F87/F48/F12); drift (independent SIFT re-match, noisy) <= 0.6 %
     of width - F87 9.3 px and F45 3.1 px both looked stuck in frame sequences; one-frame jump <= 2 px (a 3.9 px re-anchor pop
     was seen on F87 before gradual correction). PROVISIONAL.
  spot intrusion: composite.py flags frames where the plate around the object changes > max(30, 2.5 x baseline) luma
     (F45 nothing enters: max 19; F12 bowl put on the spot: up to 62).
  anchor: the VFX starts within 1.0 s of its anchor word (r88 "graphic in the same second").
  count: 3-6 per video (DUCK 2026-11-21, spec field count_limit); d_vfx per genre in references/synthesis/dials.json is 2-4.
  hidden by her: <= 0.25 of the overlay for text (k_spatial_5) - measured: SHALOM on F87 hidden 0.28 mean = middle letters gone, unreadable.
  letters: first or last glyph > 50 % hidden, or > 3 glyphs hidden = unreadable (RECIPES 1: body hides 2-3 letters;
     measured F87: 'S' fully hidden read as 'HALOM').
  clustering: not more than half (and not 2+) of the VFX in the first 50 s of the timeline (k_ref_61).
"""
import argparse, glob, json, os, subprocess, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C
sys.path.insert(0, C.EDITOR_TOOLS)
import ebio

TH = {"jitter": 0.05, "halo": 0.4, "step_p95": 0.5, "drift_frac": 0.006, "pop_px": 2.0, "anchor_s": 1.0, "count": (3, 6), "hidden_text": 0.25, "first_s": 50.0}
LOOK_KEYS = ["real_at_normal_speed", "edge_clean_200pct", "light_and_perspective_ok", "sticks_no_float", "not_cheap",
             "no_copyright_character", "object_matches_words", "not_on_her_face_or_body"]


def frames_and_crops(P, vid, spec, outdir):
    """Start/mid/end frames + 200 % crops around the overlay (and her edge for behind-layer) for the looking agent."""
    os.makedirs(outdir, exist_ok=True)
    r = P.path(spec["files"]["render"])
    st = json.load(open(P.path(spec["files"]["stats"])))
    on = [f for f in st["frames"] if f.get("on")]
    if not on: return []
    info = C.probe(r); out = []
    for tag, f in (("start", on[len(on) // 4]), ("mid", on[len(on) // 2]), ("end", on[int(len(on) * 0.85)])):   # after fade-in
        t = f["i"] / info["fps"]
        full = os.path.join(outdir, "%s_full.jpg" % tag)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", r, "-frames:v", "1", "-q:v", "2", full])
        x, y = f["pos"]; W, H = info["w"], info["h"]; cw, ch = W // 5, H // 5
        x0 = int(max(0, min(W - cw, x - cw / 2))); y0 = int(max(0, min(H - ch, y - ch * 0.75)))
        crop = os.path.join(outdir, "%s_crop200.png" % tag)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", r, "-frames:v", "1",
                        "-vf", "crop=%d:%d:%d:%d,scale=%d:%d:flags=neighbor" % (cw, ch, x0, y0, cw * 2, ch * 2), crop])
        out += [full, crop]
    return out


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--crops", action="store_true")
    ap.add_argument("--look-template", action="store_true")
    a = ap.parse_args()
    P = ebio.Project(a.project)
    specs = sorted(glob.glob(P.path("30_elements/vfx/V*/spec.json")))
    if a.look_template:
        tpl = {os.path.basename(os.path.dirname(s)): {**{k: None for k in LOOK_KEYS}, "looked_at": [], "notes": ""} for s in specs}
        P.save("40_checks/c_vfx_look.json", {"looker": "<agent that did NOT make the vfx>", "items": tpl}, schema="c_vfx_look/1", made_by="c_vfx")
        print("template ->", P.path("40_checks/c_vfx_look.json")); return
    look = P.load("40_checks/c_vfx_look.json", default={"items": {}}).get("items", {})
    W = P.words() if P.exists("10_analysis/words.json") else {}
    tl = P.timeline(write=False) if P.exists("20_plan/edl.json") else None
    sfx = P.load("30_elements/sfx/sfx.json", default={"events": []}).get("events", [])
    K = {k: [] for k in ["k_vfx_0", "k_vfx_1", "k_vfx_2", "k_vfx_3", "k_vfx_4", "k_vfx_5", "k_ref_52", "k_ref_61", "k_vfx_count", "k_vfx_copyright"]}
    ev = {k: [] for k in K}
    tl_starts = []
    for sp in specs:
        vid = os.path.basename(os.path.dirname(sp)); s = json.load(open(sp)); m = s.get("measured", {})
        lk = look.get(vid, {})
        crops = frames_and_crops(P, vid, s, P.path("40_checks/c_vfx/%s" % vid)) if a.crops else []
        if crops: ev["k_vfx_4"].append("%s crops: %s" % (vid, os.path.relpath(os.path.dirname(crops[0]), P.root)))
        size = (C.probe(P.path(s["files"]["render"]))["w"]) if os.path.exists(P.path(s["files"]["render"])) else 1920
        def bad(k, why, rule=None): K[k].append({"atom": vid, "problem": why, "rule": rule})
        def look_ok(key):
            v = lk.get(key)
            if v is None: return None
            return bool(v)
        # k_vfx_0 perspective + light: colour match applied + agent look
        if not m.get("match"): bad("k_vfx_0", "colour/grain/blur match was switched off")
        lv = look_ok("light_and_perspective_ok")
        if lv is False: bad("k_vfx_0", "agent: light or perspective wrong - " + lk.get("notes", ""))
        if lv is None: bad("k_vfx_0", "agent look missing (light_and_perspective_ok)")
        ev["k_vfx_0"].append("%s cast_ab=%s blur_sigma=%s grain=%s look=%s" % (vid, m.get("cast_ab"), m.get("blur_sigma"), m.get("grain_plate"), lv))
        # k_vfx_1 shadow + contact
        if s.get("contact") not in (None, "none", "wall") and s.get("layer") != "behind_model":
            if not m.get("shadow"): bad("k_vfx_1", "object on %s without contact shadow" % s.get("contact"))
            ev["k_vfx_1"].append("%s contact=%s shadow=%s" % (vid, s.get("contact"), m.get("shadow")))
        else:
            ev["k_vfx_1"].append("%s NA (layer %s, contact %s)" % (vid, s.get("layer"), s.get("contact")))
        # k_vfx_2 not covering her
        ov = m.get("hidden_by_her_max", 0)
        if s.get("layer") == "over" and ov > 0.05: bad("k_vfx_2", "front layer covers her body/face in %.0f %% of its area" % (ov * 100))
        if s.get("text", {}).get("title") and s.get("layer") == "behind_model" and m.get("hidden_by_her_mean", 0) > TH["hidden_text"]:
            bad("k_vfx_2", "word hidden by her %.0f %% on average - unreadable (k_spatial_5)" % (m["hidden_by_her_mean"] * 100))
        lhm = m.get("letters_hidden_max")
        if lhm:
            gone = [i for i, x in enumerate(lhm) if x > 0.5]
            if gone and (0 in gone or len(lhm) - 1 in gone):
                bad("k_vfx_2", "first/last letter hidden by her (letters %s of %d) - word reads wrong (recipe 1 'cheap if')" % (gone, len(lhm)))
            elif len(gone) > 3:
                bad("k_vfx_2", "%d letters hidden (recipe: her body hides 2-3)" % len(gone))
        if look_ok("not_on_her_face_or_body") is False: bad("k_vfx_2", "agent: overlay sits on her face/body")
        ev["k_vfx_2"].append("%s layer=%s overlap_with_her mean=%s max=%s" % (vid, s.get("layer"), m.get("hidden_by_her_mean"), ov))
        # k_vfx_3 tied to her words at that moment
        wid = (s.get("anchor") or {}).get("word")
        if not wid or wid not in W: bad("k_vfx_3", "no anchor word (or not in words.json)", "r55")
        else:
            w = W[wid]; src = s.get("src", {})
            if src.get("f") and w["f"] != src["f"]: bad("k_vfx_3", "anchor word %s is in %s, vfx is on %s" % (wid, w["f"], src["f"]))
            elif src.get("s") is not None:
                d = (src["s"] + (s["anchor"].get("offset") or 0)) - w["s"]
                if abs(d) > TH["anchor_s"]: bad("k_vfx_3", "starts %.2f s from its word '%s'" % (d, w.get("fix") or w["t"]), "r88")
                ev["k_vfx_3"].append("%s word %s '%s' delta %.2f s" % (vid, wid, w.get("fix") or w["t"], d))
            if tl and wid in tl["words"]: tl_starts.append((tl["words"][wid][0], vid))
        if look_ok("object_matches_words") is False: bad("k_vfx_3", "agent: object does not match what she says")
        # k_vfx_4 not cheap: matte + halo numbers + agent
        mq = m.get("matte_quality") or {}
        if mq and mq.get("jitter_mean", 0) > TH["jitter"]: bad("k_vfx_4", "matte edge boils: jitter %.3f > %.2f" % (mq["jitter_mean"], TH["jitter"]), "r53")
        for hk in ("halo_out_mean", "halo_in_mean"):
            if m.get(hk) is not None and m[hk] > TH["halo"]: bad("k_vfx_4", "%s %.2f > %.2f (edge halo: fat = wall rim, in = cut hair)" % (hk, m[hk], TH["halo"]))
        for key in ("real_at_normal_speed", "edge_clean_200pct", "not_cheap"):
            v = look_ok(key)
            if v is None: bad("k_vfx_4", "agent look missing (%s)" % key)
            elif v is False: bad("k_vfx_4", "agent: %s = no - %s" % (key, lk.get("notes", "")), "r56")
        ev["k_vfx_4"].append("%s jitter=%s halo_out=%s halo_in=%s looked_at=%s" % (vid, mq.get("jitter_mean"), m.get("halo_out_mean"), m.get("halo_in_mean"), len(lk.get("looked_at", []))))
        # k_vfx_5 own sound
        has = any((e.get("anchor") or {}).get("vfx") == vid or (s.get("sfx") and e.get("id") == s.get("sfx")) for e in sfx)
        if not has: bad("k_vfx_5", "no sfx event anchored to this vfx in sfx.json", "r62")
        ev["k_vfx_5"].append("%s sfx=%s found=%s" % (vid, s.get("sfx"), has))
        # k_ref_52 sticks
        tq = m.get("track_quality")
        if s.get("needs", {}).get("track") and tq:
            if tq.get("step_err_p95_px") is not None and tq["step_err_p95_px"] > TH["step_p95"]: bad("k_ref_52", "track step error p95 %.2f px" % tq["step_err_p95_px"])
            if tq.get("drift_max_px") is not None and tq["drift_max_px"] > TH["drift_frac"] * size: bad("k_ref_52", "drift %.1f px (> %.1f)" % (tq["drift_max_px"], TH["drift_frac"] * size))
            if (tq.get("max_frame_step_px") or 0) > TH["pop_px"] and tq.get("camera_motion_px_per_frame", 0) < TH["pop_px"]:
                bad("k_ref_52", "overlay jumps %.1f px in one frame (camera moves %.1f px/frame)" % (tq["max_frame_step_px"], tq["camera_motion_px_per_frame"]))
            if tq.get("lost_frames"): bad("k_ref_52", "%d frames lost" % tq["lost_frames"])
            if tq.get("detected_ratio") is not None and tq["detected_ratio"] < 0.9: bad("k_ref_52", "hand found in only %.0f %% of frames" % (tq["detected_ratio"] * 100))
            ev["k_ref_52"].append("%s %s" % (vid, json.dumps(tq)))
        elif s.get("layer") != "over" or s.get("contact") not in (None, "none"):
            if not s.get("needs", {}).get("track"):
                if look_ok("sticks_no_float") is not True: bad("k_ref_52", "no tracking and no agent confirmation that the camera is locked")
            ev["k_ref_52"].append("%s untracked, agent sticks_no_float=%s" % (vid, look_ok("sticks_no_float")))
        if look_ok("sticks_no_float") is False: bad("k_ref_52", "agent: object floats / slides")
        # recompute from per-frame values with the adaptive rule (older stats stored a fixed-threshold list)
        try:
            fr = json.load(open(P.path(s["files"]["stats"])))["frames"]
            sc = [f["spot_change"] for f in fr if f.get("spot_change") is not None]
            base = sorted(sc[:15])[len(sc[:15]) // 2] if sc else 0.0
            th = max(30.0, 2.5 * base)
            m["spot_intruded_frames"] = [f["i"] for f in fr if (f.get("spot_change") or 0) > th]
        except Exception:
            pass
        if m.get("spot_intruded_frames"):
            bad("k_ref_52", "something real moves into the object's spot (frames %s...) - the object would be drawn over it"
                % m["spot_intruded_frames"][:3])
        # copyright / her never synthetic
        asset = s.get("asset", {})
        if asset.get("depicts_model"): bad("k_vfx_copyright", "asset depicts the model - forbidden (r118)", "r118")
        if not asset.get("licence"): bad("k_vfx_copyright", "asset licence not recorded")
        if look_ok("no_copyright_character") is not True: bad("k_vfx_copyright", "agent has not confirmed: no famous character/logo copy (r76)", "r76")
        ev["k_vfx_copyright"].append("%s kind=%s licence=%s" % (vid, asset.get("kind"), asset.get("licence")))
    n = len(specs)
    lo, hi = TH["count"]
    if not (lo <= n <= hi): K["k_vfx_count"].append({"atom": "video", "problem": "%d vfx (target %d-%d)" % (n, lo, hi), "rule": "d_vfx"})
    ev["k_vfx_count"].append("%d vfx specs" % n)
    if tl_starts:
        early = [v for t, v in tl_starts if t < TH["first_s"]]
        if len(early) >= 2 and len(early) > len(tl_starts) / 2:
            K["k_ref_61"].append({"atom": ",".join(early), "problem": "%d of %d vfx in the first 50 s" % (len(early), len(tl_starts)), "rule": "k_ref_61"})
        ev["k_ref_61"].append("timeline starts: " + ", ".join("%s@%.1f" % (v, t) for t, v in tl_starts))
    else:
        ev["k_ref_61"].append("no timeline yet - clustering not checkable")
    labels = {"k_vfx_0": "Вписано в перспективу й світло", "k_vfx_1": "Є тінь і контакт з поверхнею", "k_vfx_2": "Не перекриває модель недоречно",
              "k_vfx_3": "У тему її слів", "k_vfx_4": "Не виглядає дешево", "k_vfx_5": "Має свій звук",
              "k_ref_52": "Кожен композит прив'язаний до руки, предмета або стіни і рухається з ними, не плаває.",
              "k_ref_61": "Кожен ефект прив'язаний до її слова чи дії; не скупчені в перших 50 с.",
              "k_vfx_count": "3-6 оживлень на відео (DUCK)", "k_vfx_copyright": "Своє, не копія відомого персонажа; ліцензія записана; модель не синтетична"}
    checks = []
    for k, items in K.items():
        if n == 0: res = "NA"
        elif k == "k_ref_61" and not tl_starts: res = "NA"
        else: res = "FAIL" if items else "PASS"
        checks.append({"id": k, "label": labels[k], "result": res, "evidence": "; ".join(ev[k]) or ("no vfx" if n == 0 else ""), "items": items})
    v = P.check("c_vfx", "vfx", checks)
    print("c_vfx:", v)
    for c in checks:
        print(" %-4s %-16s %s" % (c["result"], c["id"], "; ".join(i["atom"] + ": " + i["problem"] for i in c["items"])[:300]))


if __name__ == "__main__":
    main()
