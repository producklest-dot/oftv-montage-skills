#!/usr/bin/env python3
"""assemble.py - eb-assembler: ONE assembly pass from raw + elements, with a per-clip cache.

  assemble.py <project>                 full build -> 50_build/FINAL.mp4 (+ timeline.json, build.json), decode scan, eb-sync
  assemble.py <project> --proxy         <= 720p fast build for critics -> 50_build/proxy.mp4 (+ build_proxy.json)
  assemble.py <project> --explain       what WOULD be re-rendered and why (nothing is rendered or written)
  --final   full decode scan + full c_sync (mandatory for the last build before acceptance). Without it, a REBUILD whose audio,
            length, fps and size are unchanged scans/syncs only the changed clips + changed layer spans + their seams
            (build.json checks_scope "scoped"; c_sync coverage scope "scoped" = not accepted as the hard stop).
  options: --jobs 2 (mezzanines in parallel) · --codec hevc|h264 (final) · --skip-sync (dev only: build marked INCOMPLETE)
           --force-heavy (ignore the game guard) · --rerender C003,C010 (drop those clips from the cache key check)

Exit codes: 0 PASS · 2 gate failed (decode scan or c_sync) -> file renamed *_FAILED.mp4 · 3 heavy job held (game running).
"""
import argparse, datetime, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asm


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--proxy", action="store_true")
    ap.add_argument("--explain", action="store_true"); ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--codec", default="hevc", choices=["hevc", "h264"]); ap.add_argument("--skip-sync", action="store_true")
    ap.add_argument("--force-heavy", action="store_true"); ap.add_argument("--rerender", default="")
    ap.add_argument("--final", action="store_true", help="full scan + full sync (last build before acceptance)")
    a = ap.parse_args()
    T = {}; t0 = time.time()
    if not a.explain and not a.force_heavy:
        ok, msg = asm.heavy_guard()
        if not ok: print("HELD: heavy job not started -", msg); sys.exit(3)
    B = asm.Build(a.project, proxy=a.proxy); B.dry = a.explain
    tag = "proxy" if a.proxy else "full"
    bj_path = B.P.path("50_build/build_proxy.json" if a.proxy else "50_build/build.json")
    prev = json.load(open(bj_path)) if os.path.exists(bj_path) else {}
    prev_in = prev.get("clips", {})

    # 1. timeline (frame-accurate, from the EDL via ebio)
    t = time.time(); tl = B.timeline(); T["timeline"] = round(time.time() - t, 2)
    rows = [c for c in tl["clips"] if c["track"] == "A"] + [c for c in tl["clips"] if c["track"] != "A"]
    # 2. plan every clip (hash of everything that affects its pixels)
    t = time.time(); plans = [asm.plan_clip(B, r) for r in rows]; T["plan"] = round(time.time() - t, 2)
    force = set(x for x in a.rerender.split(",") if x)
    todo, why = [], {}
    for d in plans:
        have = os.path.exists(d["file"]) and os.path.exists(d["file"][:-4] + "_thumbs.npz")
        if have and d["id"] not in force: continue
        pp = (prev_in.get(d["id"]) or {}).get("parts")
        if d["id"] in force: r = ["forced by --rerender"]
        elif not pp: r = ["first build of this clip" if not prev else "new clip"]
        else:
            r = [k for k in sorted(set(pp) | set(d["parts"])) if pp.get(k) != d["parts"].get(k)]
            r = ["%s changed" % k for k in r] or ["cache file missing (same inputs)"]
        todo.append(d); why[d["id"]] = r
    # 3. layers resolved through the timeline
    t = time.time(); layers = asm.resolve_layers(B); T["layers"] = round(time.time() - t, 2)
    lay_sum = {k: ([{x: it.get(x) for x in ("id", "F", "n", "sha", "layer", "alpha")} for it in v] if isinstance(v, list) else
                   ({x: v.get(x) for x in ("mode", "sha", "style_hash")} if v else None)) for k, v in layers.items()}
    # audio source (cheap description for the hash)
    audio_desc = audio_source_desc(B, plans)
    final_hash = asm.sha_obj({"clips": [[d["id"], d["key"]] for d in plans], "layers": lay_sum, "audio": audio_desc,
                              "codec": a.codec, "total": B.total, "fps": B.fps, "size": [B.W, B.H], "v": asm.VERSION})
    # FINAL.srt sidecar (oftv-check looks for an .srt next to the final) - cheap, written on every full build, also when the
    # video itself is up to date
    srt = None
    if not a.proxy and not a.explain: srt = asm.write_srt(B, layers)
    elif a.explain and not a.proxy:
        _c, _src = asm.srt_cues(B, layers); print("  srt: %d cues from %s -> 50_build/FINAL.srt" % (len(_c), _src))
    out_name = "proxy.mp4" if a.proxy else "FINAL.mp4"
    final_path = B.P.path("50_build/" + out_name)
    up_to_date = (os.path.exists(final_path) and prev.get("final_hash") == final_hash and prev.get("status") == "PASS" and not todo
                  and (not a.final or prev.get("checks_scope", "full") == "full"))
    ranges, sync_clips, scope_why = check_scope(B, a, prev, plans, why, lay_sum, audio_desc)

    if a.explain:
        print("EXPLAIN (%s): timeline %d frames @ %g fps = %.3f s, %dx%d" % (tag, B.total, B.fps, B.total / B.fps, B.W, B.H))
        for d in plans:
            print("  %-5s %s %-4s %s" % (d["id"], d["track"], d["f"], ("RE-RENDER: " + "; ".join(why[d["id"]])) if d["id"] in why else "cached " + os.path.basename(d["file"])))
        for k, v in lay_sum.items(): print("  layer %-10s %s" % (k, v))
        print("  audio:", audio_desc.get("source"))
        print("  final:", "up to date (nothing to do)" if up_to_date else ("RE-ENCODE (inputs changed since last build)" if prev else "first build"))
        print("  checks:", ("SCOPED scan %s + sync clips %s" % (ranges, sync_clips)) if ranges else "FULL scan + sync", "-", scope_why)
        for n_ in B.notes: print("  note:", n_)
        for w in B.warn: print("  WARN:", w)
        return
    if up_to_date:
        print("%s is up to date (final hash %s) - nothing rendered" % (out_name, final_hash)); return

    # 4. mezzanines (only what changed)
    t = time.time(); rendered = []
    from concurrent.futures import ThreadPoolExecutor
    def job(d):
        print("  render %s (%s): %s" % (d["id"], d["f"], "; ".join(why[d["id"]])), flush=True)
        m = asm.render_mezz(B, d); print("  done   %s %.1fs" % (d["id"], m["render_s"]), flush=True); return m
    with ThreadPoolExecutor(max(1, a.jobs)) as ex:
        for m in ex.map(job, todo): rendered.append({"clip": m["id"], "why": why[m["id"]], "sec": m["render_s"], "file": os.path.basename(plans_by(plans)[m["id"]]["file"])})
    T["mezzanines"] = round(time.time() - t, 1)
    # 5. audio with exactly the video's samples
    t = time.time(); apath, ainfo = asm.build_audio(B, plans); T["audio"] = round(time.time() - t, 1)
    # 6. ONE final encode
    tmp = B.P.path("50_build/_%s.part.mp4" % tag)
    t = time.time(); fp = asm.final_pass(B, plans, layers, apath, tmp, codec=a.codec); T["final_encode"] = round(time.time() - t, 1)
    # 7. decode scan + boundary frames
    t = time.time(); scan = asm.scan_final(B, tmp, plans, layers, ranges=ranges); T["scan"] = round(time.time() - t, 1)
    status = "PASS"; sync = None
    failed_path = B.P.path("50_build/%s_FAILED.mp4" % out_name[:-4])
    if scan["verdict"] != "PASS":
        os.replace(tmp, failed_path); status = "FAIL_SCAN"
    else:
        os.replace(tmp, final_path)
        if a.skip_sync:
            status = "INCOMPLETE_NO_SYNC"
        else:
            t = time.time()
            # round 2 fix: eb-sync reads 50_build/timeline.json - write the CURRENT timeline before sync (it was written in step 8,
            # after sync, so the first build after an EDL change measured against the previous timeline: +33 ms on every later clip)
            if not a.proxy: B.P.save("50_build/timeline.json", dict(tl), schema="timeline/1", made_by="eb-assembler")
            sync = asm.run_sync(B, final_path, out=B.P.path("50_build/cache/c_sync_proxy.json") if a.proxy else None, clips=sync_clips)
            T["sync"] = round(time.time() - t, 1)
            if sync["verdict"] != "PASS":
                status = "FAIL_SYNC"
                if not a.proxy: os.replace(final_path, failed_path)
    # exactly one final in 50_build: an older *_FAILED file of a previous run is MOVED (not deleted) to cache/_rejected/
    if status in ("PASS", "INCOMPLETE_NO_SYNC") and os.path.exists(failed_path):
        rj = B.P.path("50_build/cache/_rejected"); os.makedirs(rj, exist_ok=True)
        os.replace(failed_path, os.path.join(rj, "%s_%s" % (time.strftime("%Y%m%d-%H%M%S"), os.path.basename(failed_path))))
    elif status.startswith("FAIL") and not a.proxy and os.path.exists(final_path) and final_path != failed_path:
        rj = B.P.path("50_build/cache/_rejected"); os.makedirs(rj, exist_ok=True)   # an older good-looking FINAL must not survive a failed rebuild
        os.replace(final_path, os.path.join(rj, "%s_previous_FINAL.mp4" % time.strftime("%Y%m%d-%H%M%S")))
    T["total"] = round(time.time() - t0, 1)
    # 8. timeline.json (+ resolved layers) and build.json
    if not a.proxy:
        tl2 = dict(tl); tl2["layers"] = {k: v for k, v in lay_sum.items()}
        if layers.get("subs") and layers["subs"].get("cues"): tl2["layers"]["subs_cues"] = layers["subs"]["cues"]
        for k in ("gfx_behind", "gfx_over", "vfx", "inserts"):
            for it in layers[k]: it["tl_s"] = round(it["F"] / B.fps, 3); it["tl_e"] = round((it["F"] + it["n"]) / B.fps, 3)
        tl2["layers"]["placed"] = {k: [{x: it.get(x) for x in ("id", "F", "n", "tl_s", "tl_e", "anchor")} for it in layers[k]] for k in ("vfx", "inserts", "gfx_behind", "gfx_over")}
        B.P.save("50_build/timeline.json", tl2, schema="timeline/1", made_by="eb-assembler")
    bj = {"status": status, "mode": tag, "at": datetime.datetime.now().isoformat(timespec="seconds"), "final_hash": final_hash,
          "file": "50_build/" + (out_name if status in ("PASS", "INCOMPLETE_NO_SYNC") or a.proxy else os.path.basename(failed_path)),
          "frames": B.total, "fps": B.fps, "size": [B.W, B.H], "codec": a.codec,
          "clips": {d["id"]: {"key": d["key"], "parts": d["parts"], "file": os.path.relpath(d["file"], B.root), "track": d["track"],
                              "tl_f": B.tl_by[d["id"]]["tl_f"], "n": d["n"], "src_start": round(d["start"], 5),
                              "blurred_frames": d.get("blurred_frames")} for d in plans},
          "layers": lay_sum, "audio": ainfo, "rerendered": rendered, "reused": [d["id"] for d in plans if d["id"] not in why],
          "timings_s": T, "final_encode": fp, "scan": scan, "sync": None if not sync else {k: sync[k] for k in ("verdict", "file", "sec")},
          "srt": srt, "checks_scope": "scoped" if ranges else "full", "checks_scope_why": scope_why, "audio_desc": audio_desc,
          "notes": B.notes, "warnings": B.warn}
    out_file = B.P.path(bj["file"])
    if os.path.exists(out_file): bj["file_sha1_16"] = asm.sha_file(out_file)   # c_oftv reuses this build's decode scan only for THIS file
    B.P.save(os.path.relpath(bj_path, B.root), bj, schema="build/1", made_by="eb-assembler")
    print(json.dumps({"status": status, "timings_s": T, "rerendered": [(r["clip"], r["why"], r["sec"]) for r in rendered],
                      "reused": bj["reused"], "scan": {k: scan[k] for k in ("verdict", "fails", "frames_decoded", "frames_expected", "av_len_diff_ms")},
                      "sync": bj["sync"], "notes": B.notes, "warnings": B.warn}, indent=1, ensure_ascii=False))
    if sync and sync["verdict"] != "PASS": print(sync["stderr_tail"][-2000:])
    sys.exit(0 if status in ("PASS", "INCOMPLETE_NO_SYNC") else 2)


def plans_by(plans): return {d["id"]: d for d in plans}


def check_scope(B, a, prev, plans, why, lay_sum, audio_desc):
    """-> (frame ranges, A clip ids for sync, why). (None, None, why) = FULL scan + sync. Scoped only on a rebuild of a
    PASSED full-quality build whose length / fps / size / audio / subtitles are unchanged; never with --final or --proxy."""
    if a.final: return None, None, "--final"
    if a.proxy: return None, None, "proxy build"
    if not prev or prev.get("status") != "PASS" or prev.get("mode") != "full": return None, None, "no previous PASS build"
    if prev.get("frames") != B.total or float(prev.get("fps") or 0) != B.fps or list(prev.get("size") or []) != [B.W, B.H]:
        return None, None, "length/fps/size changed"
    if prev.get("audio_desc") != audio_desc: return None, None, "audio changed (or previous build has no audio_desc)"
    pl, ll = prev.get("layers") or {}, lay_sum
    if (pl.get("subs") or {}).get("sha") != (ll.get("subs") or {}).get("sha"): return None, None, "subtitle overlay changed (whole video)"
    pc = prev.get("clips") or {}
    rs, changed = [], set(why)
    for d in plans:
        row = B.tl_by[d["id"]]; old = pc.get(d["id"])
        if not old or old.get("key") != d["key"] or old.get("tl_f") != row["tl_f"] or old.get("n") != d["n"]: changed.add(d["id"])
        if d["id"] in changed: rs.append((row["tl_f"] - 2, row["tl_f"] + d["n"] + 2))
    for gone in set(pc) - set(B.tl_by):                                  # removed clip: its old span
        rs.append((pc[gone]["tl_f"] - 2, pc[gone]["tl_f"] + pc[gone]["n"] + 2))
    for k in ("vfx", "inserts", "gfx_behind", "gfx_over"):
        old = {x["id"]: x for x in pl.get(k) or []}; new = {x["id"]: x for x in ll.get(k) or []}
        for i in set(old) | set(new):
            o, n_ = old.get(i), new.get(i)
            if o != n_:
                for x in (o, n_):
                    if x: rs.append((x["F"] - 2, x["F"] + x["n"] + 2))
    if not rs: return None, None, "nothing changed in the picture -> full check (cheap insurance)"
    import asm as _a
    spans = _a.merge_ranges(rs, B.total)
    cover = sum(b - a_ for a_, b in spans)
    if cover > 0.5 * B.total: return None, None, "changes cover %d%% of the video" % (100 * cover // B.total)
    A = [c for c in B.tl["clips"] if c.get("track", "A") == "A"]
    sync = [c["id"] for c in A if any(c["tl_f"] < b and c["tl_f"] + c["n"] > a_ for a_, b in spans)]
    return spans, sync or None, "rebuild: %d changed clip(s) %s, %d frames of %d scanned" % (len(changed), ",".join(sorted(changed)), cover, B.total)


def audio_source_desc(B, plans):
    m = B.P.path("30_elements/music/mix_master.wav")
    if os.path.exists(m): return {"source": "mix_master.wav", "sha": asm.sha_file(m)}
    st = [x for x in ("30_elements/voice/stem_voice.wav", "30_elements/voice/stem_amb.wav", "30_elements/music/stem_music.wav", "30_elements/sfx/stem_sfx.wav") if B.P.exists(x)]
    if st: return {"source": "stems", "sha": asm.sha_obj([asm.sha_file(B.P.path(x)) for x in st])}
    return {"source": "raw guide", "sha": asm.sha_obj([[d["id"], d["f"], round(d["start"], 5), d["n"]] for d in plans if d["track"] == "A"])}


if __name__ == "__main__":
    main()
