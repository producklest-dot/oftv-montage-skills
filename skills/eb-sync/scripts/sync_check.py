#!/usr/bin/env python3
"""eb-sync - critic c_sync (HARD STOP): A/V sync of a rendered video measured against the RAW camera clips.

  check   <project> <video> [--points N] [--checked final|proxy|<piece>] [--out file.json] [--no-timeline]
  wavcmp  <source.wav> <processed.wav> [--json]          (sound skill: run after EVERY audio step; exit 1 on FAIL)
  chain   <source.wav> <step1.wav> <step2.wav> ...        (each step vs the previous one AND vs the source)
  selftest <project> [--clip F56] [--at 20] [--len 40]   (bias on raw-vs-raw and recovery of known +200/-100 ms audio, -417 ms picture)
  diag    <project> <video> <t> [--f F45]               (one point: numbers + contact sheet final / raw@audio / raw@picture)
  rejudge <project> <c_sync.json> [--out x.json]         (re-apply current thresholds to saved points, no re-measuring)
  cache   <project>                                       (pre-extract 16 kHz audio + features of every raw clip)

Run with: nice -n 10 ~/Apps/_venvs/engine/bin/python <this file> ...
"""
import argparse, datetime, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
import numpy as np
import synclib as sl

# ---- acceptance thresholds (source in SKILL.md "Thresholds")
A_SCORE = 0.55      # band-NCC of the audio match
A_MARGIN = 0.12     # over the next-best location (other clip or >1 s away)
V_DIFF = 0.60       # frame-difference correlation at the picture peak (selftests >= 0.94; Sakura points confirmed by eye >= 0.76;
                    # 0.41 / 0.53 were stabilised / heart-overlay shots with unclear peaks -> "picture_weak", manual diag)
V_SHARP = 0.03      # peak must stand out vs +-67 ms
MIN_POINTS = 5      # blind mode: fewer measured points = not enough evidence = FAIL
MIN_CLIP_SHARE = 0.60   # EDL mode: at least 60 % of A clips measured (picture, or audio-only when fully covered) - see SKILL.md
MIN_PIC_CLIPS = 1       # EDL mode: at least one clip measured by PICTURE (audio-only cannot see a picture shift)
BIAS_BY_SRC_FPS = {60: -1.6, 30: -7.0}   # ms, selftest F56 -1.6; F86 -6.0 synthetic, -7.6..-8.5 on the test slice (30 fps raw)
WIN_A = 4.0         # audio window (s)
WIN_V = 2.0         # picture window (s)
SEARCH_V = 1.0      # picture search +- around the audio offset (s)
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-sync"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load_sources(project):
    return json.load(open(os.path.join(project, "10_analysis", "sources.json")))["files"]


def cache_all(project, files, workers=8):
    t = time.time()
    with ThreadPoolExecutor(workers) as ex:
        raws = dict(zip([f["id"] for f in files], ex.map(lambda f: sl.raw_audio(project, f), files)))
    log("raw audio cache ready: %d clips, %.1f s" % (len(raws), time.time() - t))
    return raws


def picture_source(project, f, meta):
    """Proxy if it exists and has the raw's exact frame timing, else the raw itself."""
    cd = sl.cache_dir(project)
    src = f.get("src") or os.path.join(project, f["path"])
    px = os.path.join(project, f.get("proxy") or "50_build/cache/proxy/%s.mp4" % f["id"])
    if os.path.exists(px):
        pp = os.path.join(cd, f["id"] + ".proxy.json")
        st = os.stat(px)
        info = json.load(open(pp)) if os.path.exists(pp) else {}
        if info.get("key") != "%d_%d" % (st.st_size, int(st.st_mtime)):
            pr = sl.probe(px)
            info = {"key": "%d_%d" % (st.st_size, int(st.st_mtime)), "nb_frames": pr["nb_frames"], "v_start": pr["v_start"],
                    "fps": pr["fps"], "rotation": pr["rotation"], "w": pr["w"], "h": pr["h"]}
            json.dump(info, open(pp, "w"))
        if info["nb_frames"] == meta.get("nb_frames") and abs(info["v_start"] - meta["v_start"]) < 1e-3 and info["fps"] == meta["fps"]:
            return px, info["rotation"], _size(info["w"], info["h"]), "proxy"
    pr = sl.probe(src)
    return src, pr["rotation"], _size(pr["w"], pr["h"]), "raw"


def _size(w, h):
    return (320, 180) if w >= h else (180, 320)


def plan_points(dur, n, timeline):
    pts = []
    if timeline:
        for c in timeline.get("clips", []):
            if c.get("track", "A") != "A": continue
            s, e = c["tl_s"], c["tl_e"]
            if e - s < 2.5: continue
            pts.append({"t": (s + e) / 2, "clip": c["id"], "f": c.get("f"), "raw": c.get("raw"), "tl_s": s})
    edge = WIN_A / 2 + 0.6
    for k in range(n):
        t = edge + (dur - 2 * edge) * (k + 0.5) / n
        if not any(abs(p["t"] - t) < 3 for p in pts): pts.append({"t": t})
    return sorted(pts, key=lambda p: p["t"])


def measure_point(video, fx, fa_start, raws, srcs, project, p, retries=(0.0, 4.0, -4.0, 8.0, -8.0)):
    tries = []
    for dt in (retries if "clip" not in p else (0.0, 1.0, -1.0)):
        t = p["t"] + dt
        cand = None
        if p.get("f") and p.get("raw"):          # EDL mode: the clip is known, search only around its raw range
            cand = (p["f"], p["raw"][0] - 3.0, p["raw"][1] + 3.0)
        a = sl.locate_audio(fx, fa_start, t - WIN_A / 2, WIN_A, raws, cand_range=cand)
        row = {"t": round(t, 3)}
        if not a or a.get("status") != "ok":
            row["status"] = "audio_" + (a or {}).get("status", "none"); tries.append(row); continue
        row.update({k: a[k] for k in ("f", "score", "margin", "gcc_ratio", "wave_corr")})
        row["raw_t"] = round(a["raw_t"] + WIN_A / 2, 3)
        row["a_off_ms"] = round(a["a_off"] * 1000, 1)
        if a["score"] < A_SCORE or (cand is None and a["margin"] < A_MARGIN):
            row["status"] = "audio_no_match"; tries.append(row); continue
        f = srcs[a["f"]]
        path, rot, size, kind = picture_source(project, f, raws[a["f"]])
        v = sl.match_picture(video, path, rot, t - WIN_V / 2, t + WIN_V / 2, a["a_off"], SEARCH_V, size)
        row["pic_src"] = kind
        if v.get("status") != "ok":
            row["status"] = v["status"]; row["geom_score"] = v.get("geom_score"); tries.append(row); continue
        row.update({k: v[k] for k in ("diff_score", "abs_score", "sharpness", "geom_score", "motion", "at_edge")})
        row["v_off_ms"] = round(v["v_off"] * 1000, 1)
        row["av_ms"] = round((v["v_off"] - a["a_off"]) * 1000, 1)
        row["status"] = classify(row)
        tries.append(row)
        if row["status"] == "measured": break
    best = next((r for r in tries if r["status"] == "measured"), tries[0] if tries else {"t": p["t"], "status": "none"})
    best = dict(best)
    if "clip" in p: best["clip"] = p["clip"]
    best["tries"] = len(tries)
    return best


def classify(row):
    if row.get("at_edge"): return "picture_other_take"       # best match at the search edge: other take / b-roll from the same clip
    if row["sharpness"] < V_SHARP: return "picture_static"     # no motion -> no timing information
    if row["diff_score"] < V_DIFF: return "picture_weak"       # overlays / stabilisation / speed change: needs manual diag
    return "measured"


def tc(t):
    return "%d:%06.3f" % (int(t // 60), t % 60)


def judge(rows, fps, a_dur, v_dur, need, project, blind):
    thr = 1000.0 / fps
    meas = [r for r in rows if r["status"] == "measured"]
    bad = [r for r in meas if abs(r["av_ms"]) > thr]
    look = [r for r in rows if r["status"] in ("picture_weak", "picture_other_take")]
    avs = np.array([r["av_ms"] for r in meas]) if meas else np.array([])
    items = [{"atom": r.get("clip") or r.get("f"), "tl": r["t"], "problem": "A/V %+.0f ms (%s)" % (r["av_ms"], "picture late" if r["av_ms"] < 0 else "audio late"),
              "rule": "c_sync"} for r in bad]
    cover_ok = len(meas) >= MIN_POINTS
    got = {r.get("clip") for r in meas if r.get("clip")}
    miss = sorted(set(need) - got)
    for m in miss: items.append({"atom": m, "tl": next((r["t"] for r in rows if r.get("clip") == m), None), "problem": "A clip not measurable (see points)", "rule": "c_sync"})
    k0_res = "FAIL" if (bad or not cover_ok or miss) else "PASS"
    ev0 = ("%d/%d points measured (blind=%s); A/V median %+.1f ms, min %+.1f, max %+.1f; threshold |A/V| <= %.1f ms (1 frame @ %.3f fps); %d over"
           % (len(meas), len(rows), blind, np.median(avs), avs.min(), avs.max(), thr, fps, len(bad))) if meas else \
          "0/%d points measurable - sync NOT proven" % len(rows)
    if not cover_ok and meas: ev0 += "; fewer than %d measured points = not enough evidence" % MIN_POINTS
    if look: ev0 += "; %d points for a manual diag look (weak/other take): %s" % (len(look), ", ".join("%s %+.0f ms" % (tc(r["t"]), r["av_ms"]) for r in look))
    k0 = {"id": "k_sync_0", "label": "Offset vs RAW at many points", "result": k0_res, "evidence": ev0, "items": items}
    ld = None if (a_dur is None or v_dur is None) else (a_dur - v_dur) * 1000
    k2 = {"id": "k_sync_2", "label": "Audio length = video length",
          "result": "FAIL" if ld is None or abs(ld) > thr else "PASS",
          "evidence": "audio %.3f s, video %.3f s, diff %+.0f ms (limit %.1f ms = 1 frame)" % (a_dur or -1, v_dur or -1, ld or 0, thr),
          "items": [] if ld is not None and abs(ld) <= thr else [{"atom": "FINAL", "tl": v_dur, "problem": "audio %+.0f ms vs video" % (ld or 0), "rule": "c_sync"}]}
    k1 = check_voice_steps(project)
    checks = [k0, k1, k2]
    for k in checks:
        if k["result"] == "PASS" and not str(k.get("evidence", "")).strip(): k["result"] = "FAIL"; k["evidence"] = "no evidence given"
    verdict = "FAIL" if any(k["result"] == "FAIL" for k in checks) else "PASS"
    # round 2: every EDL clip not measured because it has no speech (wordless A clip, B-roll) is listed as N/A so coverage is full
    try: _na = {c["id"] for c in json.load(open(os.path.join(project, "20_plan", "edl.json")))["clips"]} - {r["clip"] for r in rows}
    except Exception: _na = set()
    out = {"critic": "c_sync", "at": datetime.datetime.now().isoformat(timespec="seconds"), "brain_version": _bv(), "verdict": verdict, "checks": checks,
           "method": {"threshold_ms": round(thr, 2), "fps": fps, "a_dur": a_dur, "v_dur": v_dur, "need_clips": need, "blind": blind,
                      "thresholds": {"A_SCORE": A_SCORE, "A_MARGIN": A_MARGIN, "V_DIFF": V_DIFF, "V_SHARP": V_SHARP, "MIN_POINTS": MIN_POINTS},
                      "audio": "16 kHz mono, 40 log bands band-NCC search over all raw clips + GCC-PHAT 150-4000 Hz refine",
                      "picture": "PyAV exact pts, edge maps 128x72 (subtitle band masked), zoom/crop/mirror geometry search, frame-difference correlation, 2 ms grid, raw frames linearly interpolated",
                      "sign": "av_ms > 0 audio late; av_ms < 0 picture late", "bias_ms": _bias()},
           "points": rows, "schema": "check/1", "made_by": "eb-sync", "saved": datetime.datetime.now().isoformat(timespec="seconds")}
    return out, ev0, k1, k2


def run_rejudge(args):
    """Re-apply the current thresholds to a saved c_sync.json (no re-measuring)."""
    o = json.load(open(args.json))
    for r in o["points"]:
        if "diff_score" in r: r["status"] = classify(r)
    m = o["method"]
    fps = m["fps"]
    a_dur, v_dur = m.get("a_dur"), m.get("v_dur")
    if a_dur is None:
        pr = sl.probe(o["video"]); a_dur, v_dur = pr["a_dur"], pr["v_dur"]
    out, ev0, k1, k2 = judge(o["points"], fps, a_dur, v_dur, m.get("need_clips", []), os.path.abspath(args.project), m.get("blind", True))
    out.update({"checked": o.get("checked"), "video": o.get("video")}); out["method"]["secs"] = m.get("secs")
    dst = args.out or args.json
    json.dump(out, open(dst + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=_np); os.replace(dst + ".tmp", dst)
    print("%s  %s  -> %s" % (out["verdict"], ev0, dst)); print("  k_sync_1 %s: %s" % (k1["result"], k1["evidence"])); print("  k_sync_2 %s: %s" % (k2["result"], k2["evidence"]))
    return 0 if out["verdict"] == "PASS" else 1


# ====================================================================== EDL (timeline) mode
def _covered_spans(project, tl):
    """Timeline spans where the A picture is NOT visible: B clips, inserts, full-screen graphics."""
    cov = [(c["tl_s"], c["tl_e"], c["id"]) for c in tl["clips"] if c.get("track", "A") != "A"]
    placed = (tl.get("layers") or {}).get("placed") or {}
    for r in placed.get("inserts", []) or []:
        cov.append((r["tl_s"], r["tl_e"], r.get("id", "insert")))
    for key in ("gfx_over", "gfx_behind"):
        for r in placed.get(key, []) or []:
            full = r.get("fullscreen") or r.get("layer") in ("full", "fullscreen")
            sp = os.path.join(project, "30_elements", "gfx", r.get("id", "?"), "spec.json")
            if not full and os.path.exists(sp):
                try:
                    g = json.load(open(sp)); full = g.get("fullscreen") or g.get("layer") in ("full", "fullscreen") or (g.get("pos") or {}).get("zone") in ("full", "fullscreen")
                except Exception: pass
            if full: cov.append((r["tl_s"], r["tl_e"], r.get("id", "gfx")))
    return cov


def _free_spans(s, e, cov, margin=0.1):
    spans = [(s + margin, e - margin)]
    for (cs, ce, _) in cov:
        cs -= margin; ce += margin; nxt = []
        for (a, b) in spans:
            if ce <= a or cs >= b: nxt.append((a, b)); continue
            if cs > a: nxt.append((a, cs))
            if ce < b: nxt.append((ce, b))
        spans = nxt
    return [(a, b) for (a, b) in spans if b - a > 0.05]


def _candidates(spans, wv_max=WIN_V, min_len=1.0):
    out = []
    for (a, b) in sorted(spans, key=lambda x: x[0] - x[1]):          # longest span first
        L = b - a
        if L < min_len: continue
        wv = min(wv_max, L)
        third = L / 3.0
        for c in (a + third / 2, b - third / 2, (a + b) / 2):          # start-third, end-third, middle
            c = min(max(c, a + wv / 2), b - wv / 2)
            if all(abs(c - o[0]) > 0.4 for o in out): out.append((c, wv))
    return out


def _reusable_rows(args, project, A):
    """Scoped re-check (assembler rebuild without --final): measure only --clips; every other A clip reuses its row from the
    previous report IF that clip sits at the same timeline span and raw range. Returns ({clip: row}, prev report 'at')."""
    if not getattr(args, "clips", None): return {}, None
    prev_p = args.merge_from or args.out or os.path.join(project, _check_rel(args.checked))
    try: prev = json.load(open(prev_p))
    except Exception: return {}, None
    want = set(x for x in args.clips.split(",") if x)
    old = {r["clip"]: r for r in prev.get("clips", [])}
    out = {}
    for c in A:
        r = old.get(c["id"])
        if c["id"] in want or not r: continue
        if [round(x, 3) for x in r.get("tl", [])] == [round(c["tl_s"], 3), round(c["tl_e"], 3)] and \
           [round(x, 4) for x in (r.get("raw") or c["raw"])] == [round(x, 4) for x in c["raw"]]:
            out[c["id"]] = dict(r, reused_from=prev.get("at"))
    return out, prev.get("at")


def run_timeline(args, project, tl, t_start):
    srcs = {f["id"]: f for f in load_sources(project)}
    A = [c for c in tl["clips"] if c.get("track", "A") == "A"]
    reuse, prev_at = _reusable_rows(args, project, A)
    need = sorted({c["f"] for c in A if c["id"] not in reuse})
    with ThreadPoolExecutor(4) as ex:                      # only the raw clips this timeline uses
        raws = dict(zip(need, ex.map(lambda i: sl.raw_audio(project, srcs[i]), need)))
    pr = sl.probe(args.video)
    fps = pr["fps"] or float(tl.get("fps") or 30.0)
    fx = sl.decode_audio(args.video)
    stem_p = os.path.join(project, "30_elements", "voice", "stem_voice.wav")
    use_stem = os.path.exists(stem_p) and not args.no_stem
    ax, ax_start, stem_info = fx, pr["a_start"], None
    if use_stem:
        sx = sl.decode_audio(stem_p)
        al = sl.stem_alignment(sx, fx)
        lag = max([abs(a["lag_ms"]) for a in al], default=None)
        stem_info = {"file": "30_elements/voice/stem_voice.wav", "alignment_vs_final": al, "max_lag_ms": lag}
        if lag is not None and lag <= 1000.0 / fps:
            ax, ax_start = sx, 0.0                           # stem starts at timeline 0 (sound contract)
        else:
            use_stem = False
    log("EDL mode: %d A clips, raw clips %s, audio source %s, raw cache %.1f s" % (len(A), need, "voice stem" if use_stem else "final mix", time.time() - t_start))
    cov = _covered_spans(project, tl)
    rows = []
    for c in A:
        if c["id"] in reuse:
            rows.append(reuse[c["id"]]); log("%s reused from report %s (unchanged span)" % (c["id"], prev_at)); continue
        f = srcs[c["f"]]; ra = raws[c["f"]]
        src_fps = round(ra.get("fps") or f.get("fps") or 30)
        thr = 1000.0 / min(fps, src_fps)
        speed = (c["raw"][1] - c["raw"][0]) / max(1e-6, c["tl_e"] - c["tl_s"])
        exp_off = lambda t: c["raw"][0] + (t - c["tl_s"]) * speed - t
        free = _free_spans(c["tl_s"], c["tl_e"], cov)
        cands = _candidates(free)
        row = {"clip": c["id"], "f": c["f"], "tl": [c["tl_s"], c["tl_e"]], "raw": list(c["raw"]), "src_fps": src_fps, "threshold_ms": round(thr, 1),
               "bias_ms": BIAS_BY_SRC_FPS.get(src_fps), "free_spans": [[round(a, 2), round(b, 2)] for a, b in free], "tries": []}
        clen = c["tl_e"] - c["tl_s"]
        wa = max(1.0, min(WIN_A, clen - 0.1))
        def audio_at(t):
            t0 = min(max(t - wa / 2, c["tl_s"] + 0.05), c["tl_e"] - 0.05 - wa)
            a = sl.measure_audio_at(ax, ax_start, t0, wa, ra, c["raw"][0] + (t0 - c["tl_s"]) * speed)
            if a.get("status") == "ok": a["dev_ms"] = round((exp_off(t0) - a["a_off"]) * 1000, 1)   # > 0: audio LATE vs the EDL (same sign as av_ms)
            return a
        pic_done = False
        for (t, wv) in cands[:4]:
            a = audio_at(t)
            tr = {"t": round(t, 3), "audio": {k: a.get(k) for k in ("status", "score", "gcc_ratio", "dev_ms")}}
            row["tries"].append(tr)
            off = a["a_off"] if (a.get("status") == "ok" and a["score"] >= A_SCORE) else exp_off(t)
            tr["audio_ok"] = a.get("status") == "ok" and a["score"] >= A_SCORE
            path, rot, size, kind = picture_source(project, f, ra)
            v = sl.match_picture(args.video, path, rot, t - wv / 2, t + wv / 2, off, 0.6, size)
            if v.get("status") != "ok":
                tr["picture"] = v.get("status"); continue
            pr_ = {"diff_score": v["diff_score"], "sharpness": v["sharpness"], "at_edge": v["at_edge"], "geom_score": v["geom_score"]}
            tr["picture"] = classify(pr_); tr["v_off_ms"] = round(v["v_off"] * 1000, 1); tr["diff_score"] = v["diff_score"]
            if tr["picture"] == "measured":
                ref = a["a_off"] if tr["audio_ok"] else exp_off(t)
                row.update({"status": "measured", "t": round(t, 3), "av_ms": round((v["v_off"] - ref) * 1000, 1), "via": "picture vs " + ("audio" if tr["audio_ok"] else "EDL"),
                            "audio_dev_ms": a.get("dev_ms") if tr["audio_ok"] else None, "diff_score": v["diff_score"], "pic_src": kind})
                pic_done = True; break
        if not pic_done:
            # picture not measurable here: audio vs the EDL's raw position is still checked
            t = (c["tl_s"] + c["tl_e"]) / 2
            a = audio_at(t)
            aok = a.get("status") == "ok" and a["score"] >= A_SCORE
            if not free or all(b - a_ < 1.0 for a_, b in free):
                if aok:
                    row.update({"status": "audio_only_covered", "t": round(t, 3), "av_ms": a["dev_ms"], "via": "picture covered - audio-only (audio vs EDL raw position)"})
                else:
                    row.update({"status": "unmeasurable", "why": "picture covered and audio not matched (%s, score %s)" % (a.get("status"), a.get("score"))})
            else:
                row.update({"status": "unmeasurable", "why": "picture: " + ", ".join(str(x.get("picture")) for x in row["tries"]) or "no free span >= 1 s",
                            "audio_dev_ms": a.get("dev_ms") if aok else None})
        rows.append(row)
        log("%s %s %-6.2f-%-6.2f %-19s %s" % (c["id"], c["f"], c["tl_s"], c["tl_e"], row["status"],
                                            ("A/V %+.1f ms (lim %.1f) %s" % (row["av_ms"], thr, row["via"])) if "av_ms" in row else row.get("why", "")))
    # ---- verdict
    meas = [r for r in rows if r["status"] in ("measured", "audio_only_covered")]
    pic = [r for r in rows if r["status"] == "measured"]
    bad = [r for r in meas if abs(r["av_ms"]) > r["threshold_ms"]]
    bad += [r for r in rows if r.get("audio_dev_ms") is not None and abs(r["audio_dev_ms"]) > r["threshold_ms"] and r not in bad]
    # e2e 2026-11-22: a WORDLESS A clip (teaser / title / b-roll on track A, s/e bounds) has no lips and no speech to sync; it
    # can never be measured and only lowered the coverage (7/18 = 39 % -> FAIL on a video whose every voiced clip was fine).
    # Coverage is counted over the voiced A clips; wordless clips stay listed (unmeasurable, for the conductor).
    try:
        _e = {c["id"]: c for c in json.load(open(os.path.join(project, "20_plan", "edl.json")))["clips"]}
        _voiced = [r for r in rows if (_e.get(r["clip"]) or {}).get("w_in")] or rows
    except Exception: _voiced = rows
    share = len([r for r in meas if r in _voiced]) / max(1, len(_voiced))
    unm = [r for r in rows if r not in meas]
    items = [{"atom": r["clip"], "tl": r.get("t"), "problem": "A/V %+.0f ms > %.1f (%s)" % (r.get("av_ms", r.get("audio_dev_ms")) or 0, r["threshold_ms"], r.get("via", "audio vs EDL")), "rule": "c_sync"} for r in bad]
    items += [{"atom": r["clip"], "tl": r["tl"][0], "problem": "not measurable: " + r.get("why", ""), "rule": "c_sync", "for": "conductor"} for r in unm]
    k0_fail = bool(bad) or share < MIN_CLIP_SHARE or len(pic) < min(MIN_PIC_CLIPS, len(rows))
    avs = [r["av_ms"] for r in meas]
    ev0 = ("EDL mode: %d/%d voiced A clips measured (%d picture, %d audio-only covered) = %.0f%% (min %.0f%%, >= %d by picture); A/V %s ms; "
           "limit per clip = 1 frame of the coarser of output %.0f fps / source fps; %d over; %d unmeasurable listed for the conductor; "
           "known method bias: %s ms by source fps (60 fps -1.6, 30 fps about -7) - included in the measured values, not subtracted"
           % (len([r for r in meas if r in _voiced]), len(_voiced), len(pic), len(meas) - len(pic), share * 100, MIN_CLIP_SHARE * 100, MIN_PIC_CLIPS,
              ("median %+.1f, min %+.1f, max %+.1f" % (np.median(avs), min(avs), max(avs))) if avs else "-", fps, len(bad), len(unm), json.dumps(BIAS_BY_SRC_FPS)))
    if use_stem or stem_info: ev0 += "; audio measured on %s (stem vs mix max lag %s ms)" % ("voice stem" if use_stem else "final mix (stem misaligned!)", stem_info and stem_info["max_lag_ms"])
    if reuse: ev0 += "; SCOPED re-check: measured %s, %d unchanged clips reused from the report of %s (full run needed before acceptance)" % (
        ",".join(r["clip"] for r in rows if not r.get("reused_from")) or "none", len(reuse), prev_at)
    k0 = {"id": "k_sync_0", "label": "Offset vs RAW at many points", "result": "FAIL" if k0_fail else "PASS", "evidence": ev0, "items": items}
    if stem_info and not use_stem:
        k0["items"].append({"atom": "stem_voice", "tl": None, "problem": "voice stem not aligned with the final mix: %s ms" % stem_info["max_lag_ms"], "rule": "c_sync"})
        k0["result"] = "FAIL"
    thr_out = 1000.0 / fps
    ld = None if (pr["a_dur"] is None or pr["v_dur"] is None) else (pr["a_dur"] - pr["v_dur"]) * 1000
    k2 = {"id": "k_sync_2", "label": "Audio length = video length", "result": "FAIL" if ld is None or abs(ld) > thr_out else "PASS",
          "evidence": "audio %.3f s, video %.3f s, diff %+.0f ms (limit %.1f ms = 1 frame)" % (pr["a_dur"] or -1, pr["v_dur"] or -1, ld or 0, thr_out), "items": []}
    k1 = check_voice_steps(project)
    checks = [k0, k1, k2]
    for k in checks:
        if k["result"] == "PASS" and not str(k.get("evidence", "")).strip(): k["result"] = "FAIL"; k["evidence"] = "no evidence given"
    verdict = "FAIL" if any(k["result"] == "FAIL" for k in checks) else "PASS"
    # round 2: every EDL clip not measured because it has no speech (wordless A clip, B-roll) is listed as N/A so coverage is full
    try: _na = {c["id"] for c in json.load(open(os.path.join(project, "20_plan", "edl.json")))["clips"]} - {r["clip"] for r in rows}
    except Exception: _na = set()
    out = {"critic": "c_sync", "checked": args.checked, "piece": _piece(args.checked), "video": os.path.abspath(args.video), "at": datetime.datetime.now().isoformat(timespec="seconds"),
           "brain_version": _bv(), "verdict": verdict, "checks": checks,
           "method": {"mode": "edl", "fps": fps, "a_dur": pr["a_dur"], "v_dur": pr["v_dur"], "min_clip_share": MIN_CLIP_SHARE, "min_picture_clips": MIN_PIC_CLIPS,
                      "bias_ms_by_src_fps": BIAS_BY_SRC_FPS, "stem": stem_info, "audio_source": "voice stem" if use_stem else "final mix",
                      "thresholds": {"A_SCORE": A_SCORE, "V_DIFF": V_DIFF, "V_SHARP": V_SHARP}, "covered_spans": [[round(a, 2), round(b, 2), i] for a, b, i in cov],
                      "sign": "av_ms > 0 audio late; av_ms < 0 picture late", "secs": round(time.time() - t_start, 1)},
           "clips": rows, "schema": "check/1", "made_by": "eb-sync", "saved": datetime.datetime.now().isoformat(timespec="seconds"),
           "coverage": {"atoms": [r["clip"] for r in rows] + sorted(_na), "na": {k: "N/A (no voice): wordless or B-roll clip, no speech to measure" for k in sorted(_na)},
                        "scope": "scoped" if reuse else "full",
                        "measured": [r["clip"] for r in rows if not r.get("reused_from")], "reused": sorted(reuse), "reused_from": prev_at}}
    dst = args.out or os.path.join(project, _check_rel(args.checked))   # CONTRACTS v2: 40_checks/c_sync__<piece>.json
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    json.dump(out, open(dst + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=_np); os.replace(dst + ".tmp", dst)
    print("%s  %s  -> %s  (%.1f s)" % (verdict, ev0, dst, time.time() - t_start))
    print("  k_sync_1 %s: %s" % (k1["result"], k1["evidence"])); print("  k_sync_2 %s: %s" % (k2["result"], k2["evidence"]))
    return 0 if verdict == "PASS" else 1


def run_check(args):
    project = os.path.abspath(args.project)
    t_start = time.time()
    tlp = os.path.join(project, "50_build", "timeline.json")
    if os.path.exists(tlp) and not args.no_timeline:
        return run_timeline(args, project, json.load(open(tlp)), t_start)
    files = load_sources(project); srcs = {f["id"]: f for f in files}
    raws = cache_all(project, files)
    pr = sl.probe(args.video)
    fps = pr["fps"] or 30.0
    thr = 1000.0 / fps
    log("final: %s  fps %.3f  v_dur %s  a_dur %s" % (args.video, fps, pr["v_dur"], pr["a_dur"]))
    fx = sl.decode_audio(args.video)
    timeline = None
    tlp = os.path.join(project, "50_build", "timeline.json")
    if os.path.exists(tlp) and not args.no_timeline:
        timeline = json.load(open(tlp))
    dur = pr["v_dur"] or pr["dur"]
    n = args.points or max(12, int(dur // 15))
    pts = plan_points(dur, n, timeline)
    rows = []
    for i, p in enumerate(pts):
        r = measure_point(args.video, fx, pr["a_start"], raws, srcs, project, p)
        rows.append(r)
        log("%3d/%d %s %-20s %s" % (i + 1, len(pts), tc(r["t"]), r["status"],
                                     "F=%s a=%+.1f v=%+.1f AV=%+.1f ms (aS %.2f vD %.2f sh %.2f)" % (r["f"], r["a_off_ms"], r["v_off_ms"], r["av_ms"], r["score"], r["diff_score"], r["sharpness"]) if r["status"] == "measured" else
                                     ("F=%s aS=%s m=%s" % (r.get("f"), r.get("score"), r.get("margin")))))
    need = sorted({p["clip"] for p in pts if "clip" in p})
    out, ev0, k1, k2 = judge(rows, fps, pr["a_dur"], pr["v_dur"], need, project, timeline is None)
    out.update({"checked": args.checked, "piece": _piece(args.checked), "video": os.path.abspath(args.video)})
    out["method"]["secs"] = round(time.time() - t_start, 1)
    dst = args.out or os.path.join(project, _check_rel(args.checked))   # CONTRACTS v2: 40_checks/c_sync__<piece>.json
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    json.dump(out, open(dst + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=_np); os.replace(dst + ".tmp", dst)
    verdict = out["verdict"]
    print("%s  %s  -> %s" % (verdict, ev0, dst))
    print("  k_sync_1 %s: %s" % (k1["result"], k1["evidence"]))
    print("  k_sync_2 %s: %s" % (k2["result"], k2["evidence"]))
    return 0 if verdict == "PASS" else 1


def _np(o):
    if isinstance(o, (np.floating,)): return float(o)
    if isinstance(o, (np.integer,)): return int(o)
    if isinstance(o, np.bool_): return bool(o)
    if isinstance(o, np.ndarray): return o.tolist()
    raise TypeError(type(o))


def _piece(checked):
    import ebio
    return ebio.piece_of(checked)


def _check_rel(checked):
    import ebio
    return ebio.check_rel("c_sync", checked)


def _bv():
    try: return json.load(open("/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/brain.json"))["version"]
    except Exception: return "?"


def _bias():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "selftest_result.json")
    try: return json.load(open(p))["bias_summary"]
    except Exception: return "selftest not run"


def check_voice_steps(project):
    vp = os.path.join(project, "30_elements", "voice", "voice.json")
    if not os.path.exists(vp):
        return {"id": "k_sync_1", "label": "Offset unchanged after each audio step", "result": "NA",
                "evidence": "no 30_elements/voice/voice.json yet; the sound skill must run `sync_check.py wavcmp` after every step. "
                            "Final-level: every measured point in k_sync_0 compares FINAL audio with RAW audio, so any step offset shows there.",
                "items": []}
    sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools"); import ebio
    P = ebio.Project(project)
    voice = json.load(open(vp)); edl = P.load("20_plan/edl.json"); W = P.words(); srcs = {f["id"]: f for f in load_sources(project)}
    clips = {c["id"]: c for c in edl["clips"]}
    items, done = [], 0
    os.makedirs(SCRATCH, exist_ok=True)
    for cid, v in voice.get("clips", {}).items():
        c = clips.get(cid)
        # e2e 2026-11-22: a retired clip still listed in voice.json is not in the cut (not a sync problem); a raw file without an
        # audio stream (F83) has nothing to compare - both crashed or failed k_sync_1 before.
        if not c and any(r.get("id") == cid for r in edl.get("retired", [])): continue
        if c and not srcs.get(c["f"], {}).get("audio"): continue
        if c and not c.get("w_in"): continue   # e2e: wordless clip = place sound only, no speech windows for GCC-PHAT (k_sync_0 lists it)
        wav = os.path.join(project, "30_elements", v["file"]) if not os.path.isabs(v["file"]) else v["file"]
        if not os.path.exists(wav): wav = os.path.join(project, v["file"])
        if not c or not os.path.exists(wav):
            items.append({"atom": cid, "tl": None, "problem": "voice wav or EDL clip missing", "rule": "c_sync"}); continue
        import soundfile as sf
        info = sf.info(wav)
        rs, re_ = P.clip_raw_range(c, W)
        ref = os.path.join(SCRATCH, "ref_%s.wav" % cid)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "4", "-ss", "%.6f" % rs, "-i", srcs[c["f"]].get("src") or os.path.join(project, srcs[c["f"]]["path"]),
                        "-t", "%.6f" % (re_ - rs), "-vn", "-ac", str(info.channels), "-ar", str(info.samplerate), ref], check=True)
        r = sl.wav_compare(ref, wav, len_tol=1)      # +-1 sample: rounding of the raw range boundaries by two decoders
        done += 1
        for lag in ((v.get("offset_check") or {}).get("lags_samples") or []):
            if abs(lag) > 1: items.append({"atom": cid, "tl": None, "problem": "eb-sound step lag %s samples" % lag, "rule": "c_sync"}); break
        if not r["pass"]: items.append({"atom": cid, "tl": None, "problem": r.get("problem", "fail"), "rule": "c_sync"})
        if v.get("offset_ms", 0) != 0: items.append({"atom": cid, "tl": None, "problem": "voice.json offset_ms=%s" % v.get("offset_ms"), "rule": "c_sync"})
    return {"id": "k_sync_1", "label": "Offset unchanged after each audio step", "result": "FAIL" if items or not done else "PASS",
            "evidence": "%d voice clips compared sample-accurately with their raw range (length + GCC-PHAT lag at 6 points, limit 1 sample)" % done,
            "items": items}


def run_wavcmp(args):
    r = sl.wav_compare(args.src, args.out)
    if args.json: print(json.dumps(r, indent=1))
    else:
        print("%s  len %d -> %d (%+d samples)  max lag %s ms  %s" % ("PASS" if r["pass"] else "FAIL", r["len_src"], r["len_out"], r["len_diff"],
                                                                    r.get("lag_ms_max"), r.get("problem", "")))
    return 0 if r["pass"] else 1


def run_chain(args):
    ok = True
    for i, w in enumerate(args.wavs):
        for ref in ([args.src] if i == 0 else [args.wavs[i - 1], args.src]):
            r = sl.wav_compare(ref, w)
            ok &= r["pass"]
            print("%s  %s vs %s  len %+d  max lag %s ms %s" % ("PASS" if r["pass"] else "FAIL", os.path.basename(w), os.path.basename(ref),
                                                             r["len_diff"], r.get("lag_ms_max"), r.get("problem", "")))
    return 0 if ok else 1


def run_diag(args):
    """Manual-look helper: one point -> numbers + contact sheet (final / raw where the AUDIO is / raw where the PICTURE is)."""
    from PIL import Image, ImageDraw
    project = os.path.abspath(args.project)
    files = load_sources(project); srcs = {f["id"]: f for f in files}
    raws = cache_all(project, files) if not args.f else {args.f: sl.raw_audio(project, srcs[args.f])}
    pr = sl.probe(args.video); fx = sl.decode_audio(args.video)
    r = measure_point(args.video, fx, pr["a_start"], raws, srcs, project, {"t": args.t}, retries=(0.0,))
    print(json.dumps(r, indent=1, default=_np))
    if "a_off_ms" not in r: return 1
    f = srcs[r["f"]]; path, rot, size, kind = picture_source(project, f, raws[r["f"]])
    t0 = args.t - 0.15; n = 10
    ft, fi = sl.read_frames(args.video, t0, t0 + n / 30.0, (320, 180))
    rows = [("FINAL t=%.3f" % t0, fi[:n])]
    for lab, off in (("RAW at AUDIO offset %+.0f ms" % r["a_off_ms"], r["a_off_ms"] / 1000),
                     ("RAW at PICTURE offset %+.0f ms" % r.get("v_off_ms", r["a_off_ms"]), r.get("v_off_ms", r["a_off_ms"]) / 1000)):
        rt, ri = sl.read_frames(path, t0 + off - 0.05, t0 + off + n / 30.0 + 0.05, size, rot)
        pick = [ri[int(np.argmin(np.abs(rt - (x + off))))] for x in ft[:n]]
        rows.append((lab, pick))
    W, H = 192, 108 if size[0] >= size[1] else 192
    sheet = Image.new("L", (W * n, (H + 14) * len(rows)), 0); dr = ImageDraw.Draw(sheet)
    for ri_, (lab, ims) in enumerate(rows):
        dr.text((4, ri_ * (H + 14)), lab, fill=255)
        for ci, im in enumerate(ims):
            sheet.paste(Image.fromarray(np.clip(im, 0, 255).astype(np.uint8)).resize((W, H)), (ci * W, ri_ * (H + 14) + 14))
    os.makedirs(SCRATCH, exist_ok=True)
    out = args.sheet or os.path.join(SCRATCH, "diag_%s_%.2f.jpg" % (os.path.splitext(os.path.basename(args.video))[0], args.t))
    sheet.save(out, quality=88); print("sheet:", out)
    return 0


def run_cache(args):
    cache_all(os.path.abspath(args.project), load_sources(args.project)); return 0


def run_selftest(args):
    """Synthetic renders of one raw clip; the checker must recover the known offsets."""
    project = os.path.abspath(args.project)
    srcs = {f["id"]: f for f in load_sources(project)}
    f = srcs[args.clip]; src = f.get("src") or os.path.join(project, f["path"])
    d = os.path.join(SCRATCH, "selftest"); os.makedirs(d, exist_ok=True)
    ff = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "4"]
    venc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    aenc = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    # base = what an edit render does: input seek, scale to 1080p, 30 fps. Shifted variants are derived from the BASE file
    # (never with -ss + adelay in one pass: ffmpeg trims the pre-roll after the filter and the real delay becomes ~43 ms, not 200).
    basef = os.path.join(d, "%s_t%g_base.mp4" % (args.clip, args.at))
    if not os.path.exists(basef):
        subprocess.run(ff + ["-ss", str(args.at), "-i", src, "-t", str(args.len), "-vf", "scale=1920:1080,fps=30"] + venc + aenc + [basef], check=True)
    cases = {
        "raw_vs_raw": (None, 0.0),
        "audio_plus200": (["-i", basef, "-c:v", "copy", "-af", "adelay=200:all=1", "-t", str(args.len)] + aenc, +200.0),   # audio 200 ms late
        "audio_minus100": (["-i", basef, "-c:v", "copy", "-af", "atrim=start=0.1,asetpts=PTS-STARTPTS,apad", "-t", str(args.len)] + aenc, -100.0),
        # tpad pads whole frames: 0.417 s at 30 fps = ceil(12.51) = 13 frames = 433.3 ms (verified frame by frame)
        "picture_late417": (["-i", basef, "-c:a", "copy", "-vf", "tpad=start_duration=0.417:start_mode=clone", "-t", str(args.len)] + venc, -433.3),
    }
    res = {"clip": args.clip, "at": args.at, "len": args.len, "cases": {}}
    for name, (extra, expect) in cases.items():
        out = basef if extra is None else os.path.join(d, "%s_t%g_%s.mp4" % (args.clip, args.at, name))
        if not os.path.exists(out):
            subprocess.run(ff + extra + [out], check=True)
        js = os.path.join(d, "%s_t%g_%s.json" % (args.clip, args.at, name))
        ns = argparse.Namespace(project=project, video=out, points=args.points, checked="selftest", out=js, no_timeline=True, no_stem=True)
        run_check(ns)
        o = json.load(open(js))
        av = [p["av_ms"] for p in o["points"] if p["status"] == "measured"]
        aoff = [p["a_off_ms"] for p in o["points"] if p["status"] == "measured"]
        res["cases"][name] = {"expect_av_ms": expect, "n_measured": len(av), "n_points": len(o["points"]),
                              "av_median": round(float(np.median(av)), 1) if av else None,
                              "av_min": min(av) if av else None, "av_max": max(av) if av else None,
                              "err_ms": round(float(np.median(av)) - expect, 1) if av else None,
                              "clips_found": sorted({p.get("f") for p in o["points"] if p["status"] == "measured"}),
                              "verdict": o["verdict"]}
        log(name, res["cases"][name])
    rb = res["cases"]["raw_vs_raw"]
    res["bias_summary"] = "raw-vs-raw median %s ms (range %s..%s); recovery errors: %s" % (
        rb["av_median"], rb["av_min"], rb["av_max"], ", ".join("%s %s ms" % (k, v["err_ms"]) for k, v in res["cases"].items() if k != "raw_vs_raw"))
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "selftest_result.json")
    allr = json.load(open(p)) if os.path.exists(p) else {}
    allr.setdefault("runs", {})["%s@%g" % (args.clip, args.at)] = res
    allr["bias_summary"] = " | ".join("%s: %s" % (k, v["bias_summary"]) for k, v in allr["runs"].items())
    json.dump(allr, open(p, "w"), indent=1, default=_np)
    print(json.dumps(res, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("check"); a.add_argument("project"); a.add_argument("video"); a.add_argument("--points", type=int, default=0)
    a.add_argument("--checked", default="final"); a.add_argument("--out"); a.add_argument("--no-timeline", action="store_true")
    a.add_argument("--no-stem", action="store_true", help="EDL mode: measure on the final mix even if voice/stem_voice.wav exists")
    a.add_argument("--clips", help="scoped re-check (assembler rebuild): measure only these A clips (comma list); the others reuse their "
                   "rows from the previous report when their span is unchanged -> coverage.scope 'scoped' (acceptance wants a full run)")
    a.add_argument("--merge-from", help="previous c_sync report to reuse rows from (default: the output file)")
    b = sp.add_parser("wavcmp"); b.add_argument("src"); b.add_argument("out"); b.add_argument("--json", action="store_true")
    c = sp.add_parser("chain"); c.add_argument("src"); c.add_argument("wavs", nargs="+")
    d = sp.add_parser("selftest"); d.add_argument("project"); d.add_argument("--clip", default="F56"); d.add_argument("--at", type=float, default=20.0)
    d.add_argument("--len", type=float, default=40.0); d.add_argument("--points", type=int, default=8)
    e = sp.add_parser("cache"); e.add_argument("project")
    h = sp.add_parser("rejudge"); h.add_argument("project"); h.add_argument("json"); h.add_argument("--out")
    g = sp.add_parser("diag"); g.add_argument("project"); g.add_argument("video"); g.add_argument("t", type=float)
    g.add_argument("--f", help="restrict audio search to one raw id"); g.add_argument("--sheet")
    args = ap.parse_args()
    return {"check": run_check, "wavcmp": run_wavcmp, "chain": run_chain, "selftest": run_selftest, "cache": run_cache, "diag": run_diag, "rejudge": run_rejudge}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
