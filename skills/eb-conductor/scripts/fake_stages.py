#!/usr/bin/env python3
"""fake_stages.py <real_project> <scratch_dst> <stage>  - test harness for plan.py (never touches the real project).

Copies project.json + 10_analysis/sources.json from the real project and writes minimal CONTRACTS-shaped fake files so
plan.py can be exercised at later stages. Content is FAKE (ids and shapes only), for testing the conductor logic.
  stage 1  analysis done (words, shots, profile, style_pack) + shot critics PASS
  stage 2  + story, edl (16 clips) with critics PASS, proxy, edl.lock
  stage 3  + voice, color, stab(none), look, blur, subs, gfx, vfx(none), inserts, music, sfx, cover; some critics; one FAIL
"""
import json, os, shutil, sys, time

sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
import ebio  # noqa: E402

src, dst, stage = sys.argv[1], sys.argv[2], int(sys.argv[3])
assert dst.startswith("/Volumes/CLAUDE/3_Work/scratch/"), "fake projects live in scratch only"
for d in ["10_analysis", "20_plan", "30_elements", "40_checks", "50_build/cache"]:
    os.makedirs(os.path.join(dst, d), exist_ok=True)
for rel in ["project.json", "10_analysis/sources.json"]:
    if not os.path.exists(os.path.join(dst, rel)): shutil.copy2(os.path.join(src, rel), os.path.join(dst, rel))
P = ebio.Project(dst)
F = [f["id"] for f in P.load("10_analysis/sources.json")["files"]][:16]


def chk(critic, piece, verdict="PASS", item=None):
    k = {"id": "k_" + critic, "label": "fake", "result": verdict, "evidence": "fake test evidence", "items": [item] if item else []}
    P.check(critic, piece, [k])
    os.replace(P.path("40_checks/%s.json" % critic), P.path("40_checks/%s__%s.json" % (critic, piece)))


def tick(): time.sleep(1.2)   # keep mtimes ordered (maker before critic)


if stage >= 1 and not P.exists("10_analysis/words.json"):
    words, n = [], 1
    for f in F:
        for j in range(6):
            words.append({"id": "W%05d" % n, "f": f, "s": round(1.0 + j * 0.5, 3), "e": round(1.4 + j * 0.5, 3), "t": "w%d" % n,
                          "fix": None, "conf": 0.9, "flags": []}); n += 1
    P.save("10_analysis/words.json", {"lang": "en", "words": words, "phrases": []}, "words/1", "fake")
    P.save("10_analysis/shots.json", {"shots": [{"id": "R%04d" % (i + 1), "f": f, "s": 0.0, "e": 5.0, "kind": "talk", "usable": True}
                                                for i, f in enumerate(F)]}, "shots/1", "fake")
    P.save("10_analysis/profile.json", {"genre": "g_travel", "dials": {}}, "profile/1", "fake")
    P.save("10_analysis/style_pack.json", {"name": "fake", "idea": "fake"}, "style_pack/1", "fake")
    tick()
    for c in ["c_child", "c_brand", "c_private", "c_quality"]: chk(c, "shots")

if stage >= 2 and not P.exists("20_plan/edl.lock"):
    tick()
    P.save("20_plan/story.json", {"beats": [{"id": "S01", "role": "teaser"}, {"id": "S02", "role": "greeting"},
                                            {"id": "S03", "role": "fan_thanks"}, {"id": "S04", "role": "final"}], "dropped": []}, "story/1", "fake")
    tick()
    for c in ["c_story", "c_accent"]: chk(c, "story")
    tick()
    W = P.load("10_analysis/words.json")["words"]
    clips = []
    for i, f in enumerate(F):
        ws = [w["id"] for w in W if w["f"] == f]
        clips.append({"id": "C%03d" % (i + 1), "beat": "S0%d" % (1 + i // 4), "track": "A", "f": f, "shot": "R%04d" % (i + 1),
                      "w_in": ws[0], "w_out": ws[-1], "pad_in": 0.12, "pad_out": 0.18, "speed": 1.0, "transition_in": "tr_cut"})
    P.save("20_plan/edl.json", {"fps": 30, "size": [3840, 2160], "clips": clips}, "edl/1", "eb-cutter")
    tick()
    for c in ["c_seam", "c_dup", "c_story", "c_picword", "c_contin"]: chk(c, "edl")
    open(P.path("50_build/proxy.mp4"), "w").close()
    P.lock_edl()

if stage >= 3 and not P.exists("30_elements/subs/subs.json"):
    tick()
    edl = P.load("20_plan/edl.json")["clips"]
    W = P.load("10_analysis/words.json")["words"]
    P.save("30_elements/voice/voice.json", {"chain": ["fake"], "clips": {c["id"]: {"file": "voice/%s.wav" % c["id"], "offset_ms": 0} for c in edl}}, "voice/1", "fake")
    for i, c in enumerate(edl):
        P.save("30_elements/color/K%03d.json" % (i + 1), {"clip": c["id"], "params": {}}, "color/1", "fake")
        P.save("30_elements/look/L%03d.json" % (i + 1), {"clip": c["id"], "retouch": []}, "look/1", "fake")
    P.save("30_elements/stab/_none.json", {"why": "fake: no shaky clips"}, "none/1", "fake")
    P.save("30_elements/vfx/_none.json", {"why": "fake: no vfx planned yet"}, "none/1", "fake")
    P.save("30_elements/blur/B001.json", {"clip": "C014", "target": "stranger_face", "track": []}, "blur/1", "fake")
    cues = []
    for i in range(0, len(W), 3):
        cues.append({"id": "Q%03d" % (i // 3 + 1), "w": [w["id"] for w in W[i:i + 3]], "text": "fake", "lines": ["fake"]})
    P.save("30_elements/subs/subs.json", {"cues": cues}, "subs/1", "fake")
    P.save("30_elements/subs/style.json", {"font": "fake"}, "subs_style/1", "fake")
    w14 = [w["id"] for w in W if w["f"] == edl[13]["f"]]
    P.save("30_elements/gfx/G01/spec.json", {"id": "G01", "anchor": {"word": w14[2], "offset": 0.0}, "dur": 3.0}, "gfx/1", "fake")
    P.save("30_elements/gfx/G02/spec.json", {"id": "G02", "anchor": {"word": W[0]["id"], "offset": 0.0}, "dur": 3.0}, "gfx/1", "fake")
    P.save("30_elements/inserts/I01.json", {"id": "I01", "kind": "stock", "anchor": {"word": W[40]["id"]}, "dur": 3.0}, "inserts/1", "fake")
    P.save("30_elements/music/music.json", {"spans": [{"id": "M01", "from_clip": "C001", "to_clip": "C008"},
                                                      {"id": "M02", "from_clip": "C009", "to_clip": "C016"}]}, "music/1", "fake")
    P.save("30_elements/sfx/sfx.json", {"events": [{"id": "X001", "anchor": {"gfx": "G01", "at": "in"}},
                                                   {"id": "X002", "anchor": {"gfx": "G02", "at": "in"}}]}, "sfx/1", "fake")
    P.save("30_elements/cover/cover.json", {"idea": "fake"}, "cover/1", "fake")
    tick()
    for c in ["c_sync", "c_purity", "c_balance"]: chk(c, "voice")
    for c in ["c_skin", "c_even", "c_flicker"]: chk(c, "color")
    chk("c_face", "blur")
    for c in ["c_text", "c_split", "c_hl"]: chk(c, "subs")
    chk("c_onetext", "subs", "FAIL", {"atom": "Q005", "tl": 12.3, "problem": "fake: double text", "rule": "r52"})
    for c in ["c_spatial", "c_stylec", "c_motion", "c_accent"]: chk(c, "gfx")
print("fake stage", stage, "->", dst)
