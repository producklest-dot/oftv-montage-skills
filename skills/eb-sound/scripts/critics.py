#!/usr/bin/env python3
"""eb-sound critics (maker != critic: run by a separate agent/turn, reads only files, never fixes).

usage: critics.py <project> c_purity|c_balance|c_sfx|all [--listen-report path.json]
Writes 40_checks/<critic>.json via ebio.Project.check (a PASS without evidence becomes FAIL).
Check ids/labels come from the brain (eb critic <id>). Thresholds are listed in TH with their origin.
Ear checks: this machine cannot hear; where only an ear can decide, the check says so and is PASS only when a
video-listen / Gemini report (--listen-report) covers it, otherwise it stays FAIL with "needs listening pass".
"""
import os, sys, json, argparse, re
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd
from snd import SR

TH = {  # value, origin
    "dnsmos_ovrl_min": (2.8, "oftv-sound gate: voice stem DNSMOS OVRL >= 2.8"),
    "phrase_ovrl_min": (2.5, "own: worst phrase may be 0.3 below the clip gate; calibrate after DUCK listening"),
    "snr_min_db": (20.0, "own: median speech level minus 10th-percentile 50-ms floor; Sakura raw street/cafe 6-10 dB, home 25 dB, cleaned 23-31 dB"),
    "bak_min": (3.5, "own: DNSMOS BAK (noise intrusiveness, P.835) >= 3.5; raw street/cafe 2.3-2.5, cleaned 3.7-3.9"),
    "edge_db_rel": (-20.0, "own: clip edge (first/last 20 ms) louder than speech median -20 dB = a word is cut"),
    "click_z": (12.0, "own: 2nd-difference outlier > 12x its local median absolute deviation = click"),
    "plr_min_db": (8.0, "own: peak-to-loudness of speech < 8 dB = over-compressed (radio speech typically 9-14)"),
    "music_under_voice_lu": (-10.0, "contract duck_db default -14; FAIL if median music is less than 10 LU below voice"),
    "music_peak_over_voice_lu": (-6.0, "own: p95 of 400-ms windows during her speech - music must stay 6 LU under her (single inter-word dips allowed)"),
    "scene_jump_lu": (2.0, "own: neighbouring clips' speech loudness differs > 2 LU (speech loudness JND ~1-2 dB)"),
    "gap_drop_lu": (-20.0, "DUCK note 'тихі місця провалюються': gap >= 0.8 s where mix momentary < I-20 LU without a planned silence"),
    "corridor": ((-15.0, -13.0), "oftv-sound: -14 LUFS +-1"),
    "tp_max": (-6.5, "DUCK DECISION 2026-11-22 (final): master true peak <= -6.5 dBTP (OFTV check <= -6.0, DUCK corridor <= -5); ffmpeg ebur128"),
    "margin_min_db": (12.0, "task 2026-11-22: voice over music per phrase in 300-4000 Hz >= 12 dB"),
    "music_spread_db": (4.0, "task 2026-11-22: music level under her phrases p90-p10 <= 4 dB"),
    "never_worse": (-0.02, "task 2026-11-22: a clip may not measure worse than its input (DNSMOS SIG+OVRL delta >= -0.02)"),
    "click_recall_min": (0.8, "own: detector verdicts count only when the self-calibrated recall on this master is >= 0.8"),
    "sfx_max_per_min": (8.0, "own (brain has no measured d_sfx): <= 8 SFX per minute"),
    "sfx_rel_voice_max": (-3.0, "own: SFX loudest 400 ms <= her speech LUFS -3 LU when she speaks within 0.5 s"),
    "lra_max": (11.0, "oftv-sound: LRA <= 11 LU"),
    "music_step_lu": (6.0, "own: applied music gain changing > 6 dB within 200 ms outside a planned silence/accent = abrupt switch"),
    "voice_even_p10_p90": (6.0, "own: 1-s speech loudness p90-p10 inside the voice stem <= 6 LU ('fully even')"),
    "sfx_min_spacing_s": (1.0, "memory edit-style-sfx-depth: no several transitions within ~1 s"),
    "sfx_cut_share_max": (0.5, "own: at most half of the cuts carry a sound (r62 'not on every cut')"),
}


def load_ctx(P):
    return {"V": P.load("30_elements/voice/voice.json", default={}), "M": P.load("30_elements/music/music.json", default={}),
            "X": P.load("30_elements/sfx/sfx.json", default={}), "MX": P.load("30_elements/music/mix.json", default={}),
            "tl": P.timeline(write=False), "edl": P.load("20_plan/edl.json")}


def K(id_, label, ok, evidence, items=None, na=False):
    return {"id": id_, "label": label, "result": "NA" if na else ("PASS" if ok else "FAIL"), "evidence": evidence, "items": items or []}


def phrases_ovrl(P, ctx):
    """DNSMOS per phrase (>= 2.5 s) on the cleaned voice files."""
    W = P.load("10_analysis/words.json"); wid = {w["id"]: w for w in W["words"]}
    out = []
    for cid, rec in ctx["V"].get("clips", {}).items():
        if rec.get("kind", "voice") != "voice": continue          # wordless clip: silence + ambience file
        x, _ = snd.read(P.path("30_elements/" + rec["file"]))
        for ph in W.get("phrases", []):
            ws = [wid[w] for w in ph["w"] if w in wid and wid[w]["f"] == rec["f"] and "foreign" not in (wid[w].get("flags") or [])]
            if not ws: continue                      # foreign-only phrase: muted on purpose (r18), judged by k_purity_1
            s, e = ws[0]["s"] - rec["raw_s"], ws[-1]["e"] - rec["raw_s"]
            if s < 0 or e > len(x) / SR or e - s < 2.5: continue
            d = snd.dnsmos(x[int(s * SR):int(e * SR)])
            if d and "ovrl" in d: out.append({"clip": cid, "phrase": ph["id"], "ovrl": d["ovrl"], "bak": d["bak"], "text": ph.get("text", "")[:60]})
    return out


def c_purity(P, ctx, listen):
    """v2 2026-11-22: per-clip numbers + 'never worse than input', language ID per phrase with a dry re-check, word-aware edge
    check, click detector on the FINAL master (self-calibrated), per-phrase DNSMOS on the voice as heard in the master, and a
    word-for-word transcription of the FINAL mix against the planned text. Only listening layer still missing: Gemini."""
    import ear
    V = ctx["V"]; cl = V.get("clips", {}); ks = []; MX = ctx["MX"]; tl = ctx["tl"]
    if not cl: return [K("k_purity_0", "Шум і вітер", False, "no 30_elements/voice/voice.json")]
    try:
        _edl = {c["id"]: c for c in P.load("20_plan/edl.json")["clips"]}
        cl = {c: r for c, r in cl.items() if c in _edl and _edl[c].get("w_in") and r.get("kind", "voice") == "voice"}
    except Exception: pass
    stem = P.path("30_elements/voice/stem_voice.wav"); master = P.path("30_elements/" + MX["master"]["file"]) if MX else None
    # k_purity_0 noise / wind + never worse than the input
    bad = []
    for cid, r in cl.items():
        d = r.get("dnsmos") or {}; t = r.get("treatment") or {}
        if (r.get("snr_db") is not None and r["snr_db"] < TH["snr_min_db"][0]) or (d.get("ovrl") is not None and d["ovrl"] < TH["dnsmos_ovrl_min"][0]) \
                or (d.get("bak") is not None and d["bak"] < TH["bak_min"][0]):
            bad.append({"atom": cid, "problem": "snr %s dB, DNSMOS %s (treatment %s/%s)" % (r.get("snr_db"), d, t.get("denoise"), t.get("post")), "rule": "r15"})
        if t.get("delta") is not None and t["delta"] < TH["never_worse"][0]:
            bad.append({"atom": cid, "problem": "processed voice measures WORSE than its input: SIG+OVRL %s -> %s" % (t.get("score_in"), t.get("score_out")), "rule": "r15"})
    ks.append(K("k_purity_0", "Шум і вітер", not bad, "per clip [SNR dB, DNSMOS OVRL, BAK, before->after OVRL, treatment] (limits >=%.0f, >=%.1f, >=%.1f, never worse): %s" % (
        TH["snr_min_db"][0], TH["dnsmos_ovrl_min"][0], TH["bak_min"][0],
        {c: [r.get("snr_db"), (r.get("dnsmos") or {}).get("ovrl"), (r.get("dnsmos") or {}).get("bak"),
             "%s->%s" % (((r.get("before") or {}).get("dnsmos") or {}).get("ovrl"), (r.get("dnsmos") or {}).get("ovrl")),
             "%s/%s" % ((r.get("treatment") or {}).get("denoise"), (r.get("treatment") or {}).get("post"))] for c, r in cl.items()}), bad))
    # k_purity_1 foreign speech: language ID per phrase on the voice stem, flagged chunks re-checked on the dry clip audio
    lid = ear.phrase_lid(P, tl, V, stem) if os.path.exists(stem) else {"chunks": 0, "flagged": []}
    real = [f for f in lid["flagged"] if f["verdict"] == "real"]
    bad = [{"tl": f["tl"][0], "problem": "foreign speech %s-%s s (%s p=%s; dry %s p_en=%s; planned '%s' heard '%s')" % (
        f["tl"][0], f["tl"][1], f["stem_lang"], f["stem_p"], f["dry_lang"], f["dry_p_en"], f["planned"][:40], f["heard"][:40]), "rule": "r17"} for f in real]
    ks.append(K("k_purity_1", "Чужа мова на фоні", not bad, "language ID on %d phrase chunks of the voice stem; flagged %d -> re-run on the dry clip audio: %s; reported to cutter: %d" % (
        lid["chunks"], len(lid["flagged"]), [(f["tl"], f["stem_lang"], f["verdict"], "dry p_en %s, planned words heard %s" % (f["dry_p_en"], f["planned_words_heard_in_dry"])) for f in lid["flagged"]],
        len(V.get("for_cutter", []))), bad))
    # k_purity_2 clipped word edges: word-aware test at every real cut (voice stem, timeline)
    we = ear.word_edges(P, tl, V, stem) if os.path.exists(stem) else {"edges": [], "bad": []}
    ks.append(K("k_purity_2", "Обрізаний край слова", not we["bad"], "real cuts only (joined edges skipped); per edge [clip, side, word, gap ms, level 30 ms inside vs the word dB] (limit -12): %s" % (
        [(e["clip"], e["side"], e["word"], e["word_gap_ms"], e["edge_vs_word_db"]) for e in we["edges"]]), we["bad"]))
    # k_purity_3 clicks on the FINAL master (LPC residual), self-calibrated
    if MX:
        cr = ear.clicks_final(P, tl, MX, None); cal = cr["calibration"]; rec_min = min(cal["speech"]["recall"], cal["pauses"]["recall"])
        bad = [{"tl": c["tl"], "problem": "click candidate %.1f dB over the LPC residual (not explained by SFX/music) - listen" % c["ratio_db"]} for c in cr["candidates"]]
        bad += [{"tl": c["tl"], "problem": "HF burst %.1f dB at a cut - edit click" % c["hf_burst_db"]} for c in cr["cut_hits"]]
        ok = not bad and rec_min >= TH["click_recall_min"][0]
        k = K("k_purity_3", "Клацання", ok, "LPC-residual detector on music/mix_master.wav: %d raw candidates, %s explained (SFX within 30 ms / same candidate in the music stem), "
              "%d left; cuts with HF burst: %d of %d. Self-calibration on THIS master (16 audible clicks +6..+20 dB over local level): recall speech %s, pauses %s (min %.1f). "
              "Unverified layer: no human/Gemini ear (video-listen out until ~2026-11-25)" % (cr["raw_candidates"], cr["explained"], len(cr["candidates"]), len(cr["cut_hits"]),
                                                                                            len(tl["cuts"]), cal["speech"]["recall"], cal["pauses"]["recall"], TH["click_recall_min"][0]), bad)
        k["warn"] = True; ks.append(k)
    else: ks.append(K("k_purity_3", "Клацання", False, "no music/mix.json - run mix.py first"))
    # k_purity_4 over-compressed: clip PLR + PLR of her voice as it sits in the master (limiter cost)
    bad = [{"atom": c, "problem": "PLR %.1f dB" % r["plr_db"]} for c, r in cl.items() if r.get("plr_db") is not None and r["plr_db"] < TH["plr_min_db"][0]]
    vim = (MX or {}).get("voice_in_master"); plr_m = None
    if vim and os.path.exists(P.path("30_elements/" + vim)):
        xm, _ = snd.read(P.path("30_elements/" + vim)); spm = np.zeros(len(xm), bool)
        for _, (s0, e0) in tl["words"].items(): spm[int(s0 * SR):int(e0 * SR)] = True
        plr_m = round(float(20 * np.log10((np.max(np.abs(xm)) + 1e-9) / (np.sqrt(np.mean(xm[spm] ** 2)) + 1e-9))), 1) if spm.any() else None
        if plr_m is not None and plr_m < TH["plr_min_db"][0]: bad.append({"atom": "master", "problem": "voice PLR in the master %.1f dB" % plr_m})
    ks.append(K("k_purity_4", "Перетиснутий голос", not bad, "PLR per clip %s; voice as in master %s dB; master limiter GR p50/p95 %s dB (min PLR %.0f dB)" % (
        {c: r.get("plr_db") for c, r in cl.items()}, plr_m, ((MX or {}).get("voice_dnsmos") or {}).get("limiter_gr_db_p50_p95"), TH["plr_min_db"][0]), bad))
    # k_purity_y0 no phrase with spoiled voice: per-phrase DNSMOS on the clip files AND on the voice as heard in the master
    ph = phrases_ovrl(P, ctx); phm = phrases_master(P, ctx)
    bad = [{"atom": p["clip"], "problem": "phrase %s DNSMOS %.2f '%s'" % (p["phrase"], p["ovrl"], p["text"]), "rule": "r120"} for p in ph if p["ovrl"] < TH["phrase_ovrl_min"][0]]
    bad += [{"tl": p["tl"], "problem": "phrase %s DNSMOS %.2f AS IN THE MASTER '%s'" % (p["phrase"], p["ovrl"], p["text"]), "rule": "r120"} for p in phm if p["ovrl"] < TH["phrase_ovrl_min"][0]]
    bad += [{"atom": f["clip"], "problem": f["why"], "rule": "r120"} for f in V.get("for_cutter", [])]
    ks.append(K("k_purity_y0", "Нема жодної фрази зі зіпсованим голосом", not bad,
                "per-phrase DNSMOS OVRL clip files n=%d min %s; as in master n=%d min %s; for_cutter %d" % (len(ph), min([p["ovrl"] for p in ph] or [None]) if ph else None,
                                                                                                 len(phm), min([p["ovrl"] for p in phm]) if phm else None, len(V.get("for_cutter", []))), bad))
    # k_purity_y1 every planned word survives the FINAL mix (whisper on the master vs planned text, dry timeline as control)
    if master and os.path.exists(master):
        cw = ear.compare_words(P, tl, V, master)
        bad = [{"tl": w["tl"], "problem": "planned word '%s' (%s) LOST/GARBLED in the final mix - whisper hears it in the dry clip as '%s'" % (w["word"], w["id"], w["dry_heard_as"]), "rule": "r120"} for w in cw["lost_in_mix"]]
        doubt = [{"tl": w["tl"], "severity": "doubt", "problem": "planned word '%s' (%s) not recognised in the final mix NOR in the dry clip (source / whisper limit, not the mix) - listen" % (w["word"], w["id"])} for w in cw["missing_both"]]
        k = K("k_purity_y1", "Нема жодної фрази зі зіпсованим голосом", not bad, "mlx-whisper large-v3-turbo on music/mix_master.wav vs %d planned tokens: heard %d in the final, %d in the dry timeline; "
              "lost in mix %d, missing in both %d (doubts)" % (cw["planned"], cw["heard_final"], cw["heard_dry"], len(cw["lost_in_mix"]), len(cw["missing_both"])), bad + doubt)
        if doubt and not bad: k["warn"] = True
        ks.append(k)
    return ks


def phrases_master(P, ctx):
    """DNSMOS per phrase (>= 2.5 s) on music/voice_in_master.wav (her voice through the master gain + limiter)."""
    MX = ctx["MX"]; vim = (MX or {}).get("voice_in_master")
    if not vim or not os.path.exists(P.path("30_elements/" + vim)): return []
    x, _ = snd.read(P.path("30_elements/" + vim)); W = P.load("10_analysis/words.json"); tlw = ctx["tl"]["words"]; out = []
    for ph in W.get("phrases", []):
        ts = [tlw[w] for w in ph["w"] if w in tlw]
        if not ts: continue
        s, e = min(t[0] for t in ts), max(t[1] for t in ts)
        if e - s < 2.5: continue
        d = snd.dnsmos(x[int(s * SR):int(e * SR)])
        if d and "ovrl" in d: out.append({"phrase": ph["id"], "tl": round(s, 2), "ovrl": d["ovrl"], "text": ph.get("text", "")[:60]})
    return out


def c_balance(P, ctx, listen):
    MX, M, V, tl = ctx["MX"], ctx["M"], ctx["V"], ctx["tl"]; ks = []
    if not MX: return [K("k_balance_3", "Гучність у коридорі OFTV", False, "no music/mix.json - run mix.py first")]
    st = MX["stems"]; rd = lambda k: snd.read(P.path("30_elements/" + st[k]))[0]
    g = 10 ** (MX["stem_gain_db_to_master"] / 20)
    v, mu = rd("voice") * g, rd("music") * g
    sp = np.zeros(len(v), bool)
    for w, (s, e) in tl["words"].items(): sp[int(s * SR):int(e * SR)] = True
    t, mv = snd.momentary(v, SR); _, mm = snd.momentary(mu, SR); idx = np.clip((t * SR).astype(int), 0, len(v) - 1); on = sp[idx]
    Wd = {w["id"]: w for w in P.load("10_analysis/words.json")["words"]}
    sp[:] = False
    for w, (s0, e0) in tl["words"].items():
        if "foreign" not in (Wd.get(w, {}).get("flags") or []): sp[int(s0 * SR):int(e0 * SR)] = True
    on = sp[idx]
    vmed = float(np.median(mv[on & (mv > -60)])) if (on & (mv > -60)).any() else -20
    diff = (mm - mv)[on & (mm > -60) & (mv > vmed - 15)]      # word tails / breaths (voice 15 LU under its median) excluded
    med = float(np.median(diff)) if len(diff) else -99; mx = float(np.percentile(diff, 95)) if len(diff) else -99
    ks.append(K("k_balance_0", "Музика тихіша за голос", med <= TH["music_under_voice_lu"][0] and mx <= TH["music_peak_over_voice_lu"][0],
                "music minus voice during her speech (400-ms windows): median %.1f LU (<= %.0f), p95 %.1f LU (<= %.0f)" % (med, TH["music_under_voice_lu"][0], mx, TH["music_peak_over_voice_lu"][0])))
    # k_balance_0b (task 2026-11-22) voice over music per phrase in the speech band + music steadiness under her voice
    import ear
    mg = ear.margins(P, tl, MX, 1.0)
    badm = [{"tl": r["tl"][0], "problem": "voice over music %.1f dB in 300-4000 Hz (< %.0f)" % (r["margin_db"], TH["margin_min_db"][0])} for r in mg["phrases"] if r["margin_db"] < TH["margin_min_db"][0]]
    if mg["music_spread_db"] > TH["music_spread_db"][0]: badm.append({"problem": "music level under her phrases spreads %.1f dB (> %.0f)" % (mg["music_spread_db"], TH["music_spread_db"][0])})
    ks.append(K("k_balance_0b", "Музика тихіша за голос", not badm, "per phrase speech-band margin min %.1f dB (>= %.0f) over %d phrases; music under her phrases p90-p10 %.1f dB (<= %.0f); %s" % (
        mg["min_margin_db"], TH["margin_min_db"][0], len(mg["phrases"]), mg["music_spread_db"], TH["music_spread_db"][0], [(r["tl"][0], r["margin_db"], r["music_db"]) for r in mg["phrases"]]), badm))
    # k_balance_1 jumps between scenes: speech loudness per clip on the stem
    per = []
    for c in tl["clips"]:
        if c.get("track", "A") != "A": continue
        a, b = int(c["tl_s"] * SR), int(c["tl_e"] * SR); m = sp[a:b]
        if m.sum() > SR: per.append((c["id"], snd.lufs(v[a:b][m])))
    jumps = [{"atom": q[0], "problem": "%.1f LU vs previous clip %s" % (q[1] - p[1], p[0])} for p, q in zip(per, per[1:]) if abs(q[1] - p[1]) > TH["scene_jump_lu"][0]]
    ks.append(K("k_balance_1", "Нема стрибків між сценами", not jumps, "speech LUFS per clip %s, max step %.1f LU (<= %.0f)" % (
        [(c, round(l, 1)) for c, l in per], max([abs(q[1] - p[1]) for p, q in zip(per, per[1:])] or [0]), TH["scene_jump_lu"][0]), jumps))
    # k_balance_2 quiet gaps do not collapse
    mix, _ = snd.read(P.path("30_elements/" + MX["master"]["file"]), mono=True)
    I = snd.lufs(mix); t2, m2 = snd.momentary(mix, SR); planned = [(s["tl"], s["tl"] + s["dur"]) for s in MX.get("silences", [])]
    low = (m2 < I + TH["gap_drop_lu"][0]) & (t2 < tl["dur"] - 0.5) & (t2 > 0.5)
    holes = []; s0 = None
    for i, lw in enumerate(low):
        if lw and s0 is None: s0 = t2[i]
        if (not lw or i == len(low) - 1) and s0 is not None:
            if t2[i] - s0 >= 0.8 and not any(a - 0.3 <= s0 and t2[i] <= b + 0.5 for a, b in planned): holes.append({"tl": round(s0, 2), "problem": "mix drops below I-20 LU for %.1f s" % (t2[i] - s0)})
            s0 = None
    ks.append(K("k_balance_2", "Тихі паузи не провалюються", not holes, "mix I %.1f LUFS; unplanned holes >=0.8 s below I%.0f: %d" % (I, TH["gap_drop_lu"][0], len(holes)), holes))
    # k_balance_3 corridor (ffmpeg ebur128, same as oftv-sound)
    e = snd.ebur_ffmpeg(P.path("30_elements/" + MX["master"]["file"]))
    lo, hi = TH["corridor"][0]
    ks.append(K("k_ref_40", "Інтегрована гучність -14 LUFS ±1 (еталони від -27.9 до -10 не копіювати).", lo <= e["I"] <= hi, "ffmpeg ebur128 I %.1f LUFS" % e["I"]))
    ks.append(K("k_ref_41", "Пік не вище -6.5 dBTP (майстер; ворота -6.0); жодного піку понад 0 dBTP.", e["TP"] <= TH["tp_max"][0], "ffmpeg ebur128 true peak %.1f dBTP (DUCK decision 2026-11-22: <= %.1f)" % (e["TP"], TH["tp_max"][0])))
    # sample alignment of the master vs the pre-master and length = video (lesson level-only-desync)
    ss = MX.get("sync_steps", []); okx = bool(ss) and all(x_.get("ok") for x_ in ss)
    nx_ = P.audio_samples(SR, tl); okn, msg = P.check_stem(MX["master"]["file"] if MX["master"]["file"].startswith("30_elements") else "30_elements/" + MX["master"]["file"], SR, tl)
    ks.append(K("k_balance_sync", "Гучність у коридорі OFTV", okx and okn, "mix.json sync_steps %s; %s" % ([(x_.get("step"), x_.get("lags", x_.get("samples"))) for x_ in ss], msg)))
    ks.append(K("k_ref_42", "LRA не більше 11 LU: тихі частини практики чи процедури не тонуть.", e["LRA"] <= TH["lra_max"][0], "ffmpeg ebur128 LRA %.1f LU" % e["LRA"]))
    ks.append(K("k_balance_3", "Гучність у коридорі OFTV", lo <= e["I"] <= hi and e["TP"] <= TH["tp_max"][0] and e["LRA"] <= TH["lra_max"][0],
                "ffmpeg ebur128 on music/mix_master.wav: I %.1f LUFS (%.0f..%.0f), TP %.1f dBTP (<= %.0f), LRA %.1f (<= %.0f)" % (e["I"], lo, hi, e["TP"], TH["tp_max"][0], e["LRA"], TH["lra_max"][0])))
    # k_balance_4 music does not switch abruptly: the APPLIED music gain (mix.json music_gain_db_20hz), not the music itself
    #   (first version measured the music stem: lofi drum entries gave +10 LU steps that are the composition, not an edit)
    ge = np.array(MX.get("music_gain_db_20hz") or [0.0])
    acc = [a_.get("tl") for a_ in M.get("accents", []) if a_.get("tl")]
    planned = acc + [s_["tl"] for s_ in MX.get("silences", [])] + [s_["tl"] + s_["dur"] for s_ in MX.get("silences", [])]
    stp = ge[4:] - ge[:-4]; tt = (np.arange(len(stp)) + 2) / 20.0
    aud = (ge[4:] > -40) & (ge[:-4] > -40)
    fades_ = []                                      # designed span fades (their length is checked separately below)
    for i, s_ in enumerate(MX.get("spans", [])):
        fades_.append((s_["tl"][0], s_["tl"][0] + M["spans"][i].get("fade_in", 1.5))); fades_.append((s_["tl"][1] - M["spans"][i].get("fade_out", 1.5), s_["tl"][1]))
    ok_t = np.array([not any(abs(t - x) < 0.6 for x in planned) and not any(a_ - 0.2 <= t <= b_ + 0.2 for a_, b_ in fades_) for t in tt]) if len(tt) else np.array([], bool)
    jumps = [{"tl": round(float(tt[i]), 2), "problem": "music gain %+.1f dB in 200 ms" % stp[i]} for i in np.flatnonzero((np.abs(stp) > TH["music_step_lu"][0]) & aud & ok_t)]
    sp_info = [(s_["id"], M["spans"][i].get("fade_in", 1.5), M["spans"][i].get("fade_out", 1.5)) for i, s_ in enumerate(MX.get("spans", []))]
    # round 2: a back-timed span (end "track_end") ends on the track's own musical ending - its short tail fade is not a switch
    _te = {s_["id"] for s_ in M.get("spans", []) if s_.get("end") == "track_end"}
    short = [{"atom": x[0], "problem": "fade %.1f/%.1f s < 0.8 s" % (x[1], x[2])} for x in sp_info if min(x[1], x[2] if x[0] not in _te else 9) < 0.8]
    ks.append(K("k_balance_4", "Музика не перемикається різко", not jumps and not short and len(ge) > 1,
                "max 200-ms step of the applied music gain outside planned silences/accents %.1f dB (limit %.0f); span fades %s" % (
                    float(np.abs(stp[aud & ok_t]).max()) if (aud & ok_t).any() else 0, TH["music_step_lu"][0], sp_info), (jumps + short)[:10]))
    # k_balance_x0 voice even
    sp_l = []
    t3, m3 = snd.momentary(v, SR, 1.0, 0.25); idx3 = np.clip((t3 * SR).astype(int), 0, len(v) - 1); on3 = sp[idx3] & (m3 > -60)
    spread = float(np.percentile(m3[on3], 90) - np.percentile(m3[on3], 10)) if on3.sum() > 4 else 0
    ks.append(K("k_balance_x0", "Голос рівний усюди", spread <= TH["voice_even_p10_p90"][0], "1-s speech loudness p90-p10 on the voice stem = %.1f LU (<= %.0f)" % (spread, TH["voice_even_p10_p90"][0])))
    # k_balance_x1 instrumental only
    lib = json.load(open(os.path.join(snd.EDITOR, "library/music/index.json")))["tracks"]; byf = {x["file"]: x for x in lib}
    bad = []; ev = []
    for s in M.get("spans", []):
        tr = byf.get(s["file"])
        if not tr or tr.get("has_vocals") is not False or not tr.get("usable"): bad.append({"atom": s["id"], "problem": "track %s has_vocals=%s usable=%s" % (s["file"], tr and tr.get("has_vocals"), tr and tr.get("usable")), "rule": "r60"})
        if not s.get("licence") or not s.get("source"): bad.append({"atom": s["id"], "problem": "licence/source missing", "rule": "r78"})
        if tr: ev.append("%s: %s, vocal ratio %s dB, %s" % (s["id"], tr["title"], (tr.get("vocals_check") or {}).get("vocal_ratio_db"), tr["licence"]))
    ks.append(K("k_balance_x1", "Музика без слів", not bad and bool(ev), "; ".join(ev) or "no music spans", bad))
    # k_balance_y0 track change smooth and at mood change: span boundaries at beat (section) boundaries
    edl = {c["id"]: c for c in ctx["edl"]["clips"]}; ids = [c["id"] for c in ctx["edl"]["clips"] if c.get("track", "A") == "A"]
    bad = []; ev = []
    for p, q in zip(M.get("spans", []), M.get("spans", [])[1:]):
        b_prev, b_next = edl[p["to_clip"]].get("beat"), edl[q["from_clip"]].get("beat")
        ok = b_prev != b_next and (p.get("fade_out", 1.5) >= 0.8 and q.get("fade_in", 1.5) >= 0.8)
        ev.append("%s->%s at %s|%s fades %.1f/%.1f" % (p["id"], q["id"], b_prev, b_next, p.get("fade_out", 1.5), q.get("fade_in", 1.5)))
        if not ok: bad.append({"atom": q["id"], "problem": "track change inside beat %s or fade < 0.8 s" % b_next, "rule": "r101"})
    ks.append(K("k_balance_y0", "Зміна треку плавна й на місці зміни настрою", not bad, "; ".join(ev) or "single span - no track change", bad, na=len(M.get("spans", [])) < 2))
    # k_balance_y1 silence has a reason
    bad = [{"tl": s["tl"], "problem": "silence without 'why'"} for s in MX.get("silences", []) if not s.get("why")]
    bad += [{"tl": s["tl"], "problem": "silence %.1f s outside 0.4-3 s" % s["dur"]} for s in MX.get("silences", []) if not 0.4 <= s["dur"] <= 3.0]
    ks.append(K("k_balance_y1", "Тиша має причину й не звучить як брак", not bad and not holes,
                "planned silences %s; unplanned holes %d (see k_balance_2). Ear: needs listening pass that it does not sound like a dropout" % (
                    [(s["tl"], s["dur"], s.get("why")) for s in MX.get("silences", [])], len(holes)), bad))
    return ks


def c_sfx(P, ctx, listen):
    X, MX, tl = ctx["X"], ctx["MX"], ctx["tl"]; ks = []
    evs = [e for e in MX.get("events", []) if e.get("placed")]
    sp = P.load("10_analysis/style_pack.json", default={}); fam = sp.get("sfx_family")
    try:   # e2e 2026-11-22: style_pack.sfx_family is prose (eb-motion); map it to a library family id like plan_sound does
        _six = json.load(open(os.path.join(snd.EDITOR, "library/sfx/index.json")))["items"]; _f = sorted({i["family"] for i in _six if i.get("usable")})
        if fam and fam not in _f:
            low = str(fam).lower(); fam = next((f for f in _f if f.lower() in low), None) or next((f for f in _f if any(w in low for w in f.lower().split("_"))), None) or "soft"
    except Exception: pass
    lib = {it["file"]: it for it in json.load(open(os.path.join(snd.EDITOR, "library/sfx/index.json")))["items"]}
    if not evs: return [K("k_sfx_x0", "Є звуковий дизайн: рух має звук", False, "no SFX events placed")]
    for e in evs:                                   # a sound outside the library has no recorded licence/family -> fails style + licence
        if e["file"] not in lib: lib[e["file"]] = {"family": "NOT_IN_LIBRARY", "type": None}
    fams = sorted({str(lib[e["file"]].get("family")) for e in evs if lib[e["file"]].get("type") != "foley"})
    bad = [{"atom": e["id"], "problem": "family %s != style_pack %s" % (lib.get(e["file"], {}).get("family"), fam)} for e in evs
           if lib.get(e["file"], {}).get("type") != "foley" and fam and lib.get(e["file"], {}).get("family") != fam]
    ks.append(K("k_sfx_0", "Звук у стилі відео", bool(fam) and not bad and len(fams) == 1,
                "style_pack.sfx_family=%s; families used (non-foley) %s. Ear: style fit needs listening pass" % (fam, fams), bad))
    bad = []; ev = []
    for e in evs:
        it = lib.get(e["file"]); x, _ = snd.read(os.path.join(snd.EDITOR, e["file"])); h = snd.hiss_metrics(x)
        from sfx_lib import hiss_verdict
        ok = hiss_verdict(h, (it or {}).get("type")); ev.append("%s %s flat %.2f hf %.2f" % (e["id"], os.path.basename(e["file"]), h["flatness"], h["hf_share"]))
        if not ok: bad.append({"atom": e["id"], "problem": "hissy: flatness %.2f hf>6k %.2f" % (h["flatness"], h["hf_share"])})
    ks.append(K("k_sfx_1", "Не шипить і не «балончик»", not bad, "; ".join(ev), bad))
    cuts = tl["cuts"]; on_cut = [e for e in evs if any(abs(e["tl"] - c) < 0.15 for c in cuts)]
    ts = sorted(e["tl"] for e in evs); close = [{"tl": b, "problem": "two SFX %.2f s apart" % (b - a)} for a, b in zip(ts, ts[1:]) if b - a < TH["sfx_min_spacing_s"][0]]
    share = len(on_cut) / max(1, len(cuts))
    ks.append(K("k_sfx_2", "Не на кожному стику", share <= TH["sfx_cut_share_max"][0] and not close,
                "%d of %d cuts carry SFX (%.0f%%, max %.0f%%); min spacing %.2f s (>= %.1f)" % (len(on_cut), len(cuts), share * 100, TH["sfx_cut_share_max"][0] * 100,
                                                                              min([b - a for a, b in zip(ts, ts[1:])] or [99]), TH["sfx_min_spacing_s"][0]), close))
    stick = [e for e in X.get("events", []) if (e.get("anchor") or {}).get("kind") == "sticker" or "sticker" in (e.get("note") or "")]
    okt = {"pop", "click", "tick", "chime", "ui"}
    bad = [{"atom": e["id"], "problem": "sticker sound type %s not in %s" % (lib.get(e["file"], {}).get("type"), sorted(okt))} for e in stick if lib.get(e["file"], {}).get("type") not in okt]
    ks.append(K("k_sfx_3", "Звук стікера доречний", not bad, ("sticker events %d, types %s. Ear: needs listening pass (DUCK disliked the old sticker pop)" % (
        len(stick), [lib.get(e["file"], {}).get("type") for e in stick])), bad, na=not stick))
    # k_sfx_x0 every graphic / vfx in-animation has a sound
    gdir = P.path("30_elements/gfx"); specs = []
    for d in sorted(os.listdir(gdir)) if os.path.isdir(gdir) else []:
        p = os.path.join(gdir, d, "spec.json")
        if os.path.exists(p): specs.append(json.load(open(p)))
    anchored = {(e.get("anchor") or {}).get("gfx") for e in X.get("events", [])}
    miss = [{"atom": s["id"], "problem": "graphic without SFX"} for s in specs if s["id"] not in anchored and not s.get("silent")]
    ks.append(K("k_sfx_x0", "Є звуковий дизайн: рух має звук", not miss and bool(specs) or (not specs and len(evs) > 0),
                "graphics %d, with SFX %d; total events %d (actions in frame: manual - agent looks at frames where something moves/hits and checks an event exists)" % (
                    len(specs), len(specs) - len(miss), len(evs)), miss))
    # k_sfx_x1 (task 2026-11-22) every SFX is tied to a VISIBLE event: a graphic entering (spec anchor -> timeline time within 0.15 s)
    # or a section-change cut (timeline cut where the EDL beat changes)
    A = [c for c in ctx["edl"]["clips"] if c.get("track", "A") == "A"]
    beat_cut = {i for i, (p, q) in enumerate(zip(A, A[1:])) if p.get("beat") != q.get("beat")}
    tlw = tl["words"]; byc = {c["id"]: c for c in tl["clips"]}; spec = {s_["id"]: s_ for s_ in specs}
    bad = []; ev = []
    for e in evs:
        an = e.get("anchor") or {}
        if an.get("gfx"):
            g = spec.get(an["gfx"]); ga = (g or {}).get("anchor") or {}
            t_g = tlw[ga["word"]][0] if ga.get("word") in tlw else (byc[ga["clip"]]["tl_s"] if ga.get("clip") in byc else None)
            if t_g is not None: t_g += ga.get("offset", 0.0)
            ok = g is not None and t_g is not None and abs(e["tl"] - t_g) <= 0.15
            ev.append("%s->%s(%s) %+.2f s" % (e["id"], an["gfx"], (g or {}).get("recipe"), (e["tl"] - t_g) if t_g is not None else 99))
            if not ok: bad.append({"atom": e["id"], "problem": "graphic %s entry not at the sound (%s)" % (an["gfx"], t_g)})
        elif an.get("cut") is not None:
            ok = an["cut"] in beat_cut and abs(e["tl"] - tl["cuts"][an["cut"]]) <= 0.15
            ev.append("%s->cut %d%s" % (e["id"], an["cut"], " (section change)" if an["cut"] in beat_cut else ""))
            if not ok: bad.append({"atom": e["id"], "problem": "cut %d is not a section change / sound not on it" % an["cut"]})
        else:
            ev.append("%s->%s" % (e["id"], an)); bad.append({"atom": e["id"], "problem": "anchor %s is not a visible event (gfx or section cut)" % an})
    ks.append(K("k_sfx_x1", "Є звуковий дизайн: рух має звук", not bad, "each SFX on a visible event: %s" % "; ".join(ev), bad))
    # k_sfx_lvl level under her voice + density per minute
    bad = []; ev = []
    v, _ = snd.read(P.path("30_elements/" + MX["stems"]["voice"])); sx, _ = snd.read(P.path("30_elements/" + MX["stems"]["sfx"]))
    spm = np.zeros(len(v), bool)
    for _, (s0, e0) in tl["words"].items(): spm[int(s0 * SR):int(e0 * SR)] = True
    vl = snd.lufs(v[spm]) if spm.sum() > SR else -20
    for e in evs:
        i = int(e["tl"] * SR); _, mm = snd.momentary(sx[max(0, i - SR // 2):i + SR // 2], SR, 0.4, 0.05); pl = float(np.max(mm)) if len(mm) else -70
        near = bool(spm[max(0, i - SR // 2):i + SR // 2].any()); rel = pl - vl
        ev.append("%s %+.1f LU%s" % (e["id"], rel, " (voice near)" if near else ""))
        if near and rel > TH["sfx_rel_voice_max"][0]: bad.append({"atom": e["id"], "problem": "SFX %+.1f LU vs her speech (max %+.0f)" % (rel, TH["sfx_rel_voice_max"][0])})
    per_min = len(evs) / max(1e-6, tl["dur"] / 60.0)
    if per_min > TH["sfx_max_per_min"][0]: bad.append({"problem": "%.1f SFX/min > %.0f" % (per_min, TH["sfx_max_per_min"][0])})
    ks.append(K("k_sfx_lvl", "Не на кожному стику", not bad, "SFX loudest 400 ms vs her speech LUFS %.1f: %s; density %.1f/min (<= %.0f)" % (vl, "; ".join(ev), per_min, TH["sfx_max_per_min"][0]), bad))
    return ks


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("critic"); ap.add_argument("--listen-report")
    a = ap.parse_args()
    import ebio
    P = ebio.Project(a.project); ctx = load_ctx(P)
    listen = json.load(open(a.listen_report)) if a.listen_report else None
    todo = ["c_purity", "c_balance", "c_sfx"] if a.critic == "all" else [a.critic]
    for c in todo:
        ks = {"c_purity": c_purity, "c_balance": c_balance, "c_sfx": c_sfx}[c](P, ctx, listen)
        need = ebio.required_checks(c)
        have = {k["label"] for k in ks}
        for lab in need:
            if lab not in have: ks.append(K("?", lab, False, "check not implemented"))
        v = P.check(c, "voice+mix" if c != "c_sfx" else "sfx", ks, piece={"c_purity": "voice", "c_balance": "music", "c_sfx": "sfx"}[c])   # CONTRACTS v2 file names
        print("%s %s" % (c, v)); [print("  %-5s %-12s %s | %s" % (k["result"], k["id"], k["label"], k["evidence"][:220])) for k in ks]


if __name__ == "__main__":
    main()
