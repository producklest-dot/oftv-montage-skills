---
name: eb-assembler
description: Assembler stage of DUCK's OFTV editor brain (role `assembler`, piece `final`, laws "Пазл" and "Правлю одну частинку", gap "складання пазла з кешем"). ONE assembly pass that builds 50_build/FINAL.mp4 from the RAW clips and the separately stored elements - per-clip mezzanine cache keyed by a hash of everything that affects that clip's pixels (raw range, colour K, stab T, look L, blur tracks, vertical, size/fps), frame-accurate timeline from the EDL, layers in a fixed order (picture -> B clips -> in-frame VFX -> inserts -> graphics behind/over -> subtitles) anchored by word/clip ids at assembly time, sound master muxed with exactly the video's length and no latency filter, one final encode, full decode scan + boundary-frame check, then eb-sync as a hard gate. Change one element -> only that clip re-renders. Triggers - "збери фінал", "складання", "assembler", "зроби фінал", "перезбери", "що перерендериться", "проксі для критиків", "eb-assembler", after the element makers, and after every fix of one atom.
---

# eb-assembler  (role `assembler`, piece `final`)

## Purpose
DUCK's laws: "Пазл" - every element is made, stored and checked separately, the final is only ASSEMBLED; "Правлю одну
частинку" - a fix changes one piece, nothing else is touched. Lessons already paid for (cards/lessons.md): x_0 never patch a
finished file; x_1 stream-copy splices broke frames on Sakura (2:50) -> the final is ONE encode, never a concat/copy splice;
x_2/x_3 sync is checked against RAW after assembly (eb-sync), never against a previous version; x_6 fixing one clip must
not touch another (content-hash cache: only the changed clip renders); x_11 keep finished pieces in a cache; x_9 never say
"done" without the check table (build.json + scan + c_sync). Rules: r48 4K out if shot in 4K; r52 subtitles burned in; r11
lengths change -> subs/graphics/sfx ride along (anchors resolved at assembly time); r32 a critic FAIL calls only that atom's
owner; r73 heavy jobs not while World of Tanks runs (heavy_guard); r82 big video only; r125 third try by another method.
A past edit drifted because clip lengths were not whole frames and 30/60 fps sources were mixed: here every clip is a whole
number of frames at the project fps, starts on the source frame nearest its in-point (real pts, iPhone files are VFR) and
audio uses exactly the same raw span.

## Reads
- `20_plan/edl.json` (`fps`, `size`, clips, B `over`) through `ebio.Project.timeline()` / `clip_raw_range()` (frame-accurate
  since 2026-11-22, see "ebio change"); `10_analysis/sources.json` (path, fps, sha1_16, vertical, rotation, rotation_tag_wrong,
  proxy); `10_analysis/words.json` (via ebio); `10_analysis/style_pack.json` (`subs` fallback style).
- `30_elements/color/K###.json` (+ `.cube`): `filter.input_args`, `filter.vf` = normalise[,lut3d] (eb-colorist)
- `30_elements/stab/T###.json` (+ `.trf`): `decision`, `filter` (vidstabtransform on EXACTLY the trimmed range), `trf`
- `30_elements/look/L###.json`: `filter_complex` `[in]`->`[out]` (+ the png masks it references - hashed)
- `30_elements/blur/B###.json` via `plib.load_tracks(P, f, raw_s, raw_e)` + `plib.polys_at` / `plib.blur_frame` (eb-privacy)
- `30_elements/gfx/G##/spec.json` (`anchor.word|clip`, `offset`, `layer`) + `render.mov` (ProRes 4444 alpha) + `render.json`
  (`size`, `fps`, `frames`, `hash`) (eb-motion)
- `30_elements/vfx/V##/spec.json` (`src{f,s}`, `anchor.word`, `files.render`) (eb-vfx); `30_elements/inserts/I##.json` (`file`, `anchor.word`, `dur`)
- `30_elements/subs/subs.json` (cues = word ids, `lines`, `tok[{t,a,e}]`, `emph`) + `subs/style.json`; or `subs/subs.mov` + `render.json` (CONTRACTS v2) if
  eb-subber delivers its own full-length alpha overlay (then used as is)
- audio: `30_elements/music/mix_master.wav` (preferred) else the stems `voice/stem_voice.wav voice/stem_amb.wav
  music/stem_music.wav sfx/stem_sfx.wav` summed, else the RAW camera audio of the A clips as a sync guide (noted)

## Writes (only these)
- `50_build/FINAL.mp4` (exactly one; a build that fails the scan or c_sync is renamed `FINAL_FAILED.mp4`, an older file of a
  previous run is MOVED to `50_build/cache/_rejected/`, never deleted) · `50_build/proxy.mp4` (--proxy)
- `50_build/timeline.json` (ebio frame-accurate timeline + `layers.placed` = every overlay's frame/time, `layers.subs_cues`)
- `50_build/build.json` / `build_proxy.json`: status, final_hash, per clip `key` + `parts` (hash of every input part),
  `rerendered` (clip + why), `reused`, layers, audio source, timings per stage, scan result, sync verdict, notes, warnings
- cache: `50_build/cache/clips/<C###>_<key>.mov` (+ `_thumbs.npz`, `.json`), `cache/clips_proxy/`, `cache/pts/F##.json`
  (real frame pts), `cache/subs_<W>x<H>/` (cue PNGs + ffconcat), `cache/audio/`, `cache/_final_graph.txt`
- eb-sync writes `40_checks/c_sync__final.json` (CONTRACTS v2) when the assembler calls it (proxy: `50_build/cache/c_sync_proxy.json`).

## Steps
0. `eb stage assembler`, `eb piece final`, `eb if фінал`; `heavy_guard.sh` (exit 3 = game running -> hold, tell DUCK).
1. `assemble.py <project> --explain` - read what will re-render and why (nothing rendered or written).
2. `assemble.py <project> --proxy` for critics during the edit (<= 720p, from the 1080p analysis proxies when their frame count
   equals the raw's; look graphs are skipped in proxy mode and noted).
3. `assemble.py <project>` for the final. Order inside one run:
   timeline (ebio) -> per-clip plan + hash -> render only missing mezzanines (2 in parallel) -> resolve layers through the
   timeline -> audio of exactly `frames/fps*48000` samples -> ONE encode -> decode scan + boundary check -> eb-sync.
   Per clip filter order (eb-colorist's contract): `input_args -> -ss (real pts - 1/4 frame) -> normalise -> [blur in raw
   geometry, real pts] -> vidstabtransform -> lut3d -> look graph -> rotation/vertical -> fps=<project fps> -> scale ->
   exactly n frames`. Mezzanine = HEVC main10 VideoToolbox 120 Mbit/s at 4K60 (scaled by pixel rate).
   Final pass: concat of A mezzanines decoded (not stream-copied) with an exact frame clock, every overlay placed with
   `setpts=N/(fps*TB)+F/(fps*TB)` and `overlay=...:enable='between(n,F,F+n-1)'`; HEVC main10 50 Mbit/s 4K60 (OFTV checker
   floor 25 Mbit/s), AAC 320k 48 kHz, bt709 tags, +faststart. `--codec h264` if a platform refuses HEVC.
4. Read build.json: `status`, `warnings` (e.g. gfx scaled, VFX baked plate soft/ungraded, audio length fixed), `notes` (skipped
   layers). Look at frames yourself (sheet of boundary frames + one per graphic) before handing to the final gate.
5. Hand to the final gate (eb-conductor step 8): c_child, c_sync (already run), c_oftv, c_private, c_contin, c_flicker,
   c_onetext, c_fresh. The assembler does not judge the final.

## Commands
```
PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-assembler/scripts
$PY $S/assemble.py <project> --explain
$PY $S/assemble.py <project> --proxy
$PY $S/assemble.py <project> [--jobs 2] [--codec hevc|h264] [--rerender C014] [--skip-sync (dev only -> INCOMPLETE)] [--force-heavy]
```
Exit 0 PASS (or INCOMPLETE_NO_SYNC with --skip-sync) · 2 gate failed (scan / c_sync) · 3 held by the game guard.

## Checks done here (evidence in build.json) - not a critic verdict, the final gate critics judge
- frame count of every mezzanine == planned n (else the clip render raises); final frames decoded == timeline frames
- full decode of EVERY frame of the final: decoder errors, black frames (mean luma < 16 and std < 6, 0-255), flash frames
  (luma jump > 40 vs both neighbours - reported, not failed)
- boundary check: first/last frame of every clip (A not covered by B, and every B) in the final vs the same frame of its
  mezzanine - median |luma diff| at 320x180 <= 6 (subtitles/cards change < 50 % of pixels so the median ignores them), and the
  frame must match its own mezzanine better than the neighbouring shot (off-by-one / foreign frame)
- audio stream length == video length (<= 1 frame); then eb-sync `sync_check.py check` - FAIL => assembly FAILS
- Threshold origin: 6 = measured margin - own frames 0.0-1.4, neighbouring shots 55-72 on the test slice (see Tested on).

## Gate
c_sync PASS for this exact FINAL.mp4 (hard stop), scan PASS; then the final-gate critics listed in step 5.

## Failure handling (r125)
- A mezzanine fails (ffmpeg error / wrong frame count): fix that clip's input (K/T/L/B owner) and rerun - only it renders.
  Second failure of the same clip -> other method (e.g. drop the look graph for that clip, software tone-map `K.filter.sw_vf`),
  third -> report to the conductor; never patch the final.
- Scan FAIL at a boundary -> the clip named in `scan.boundaries`, `--rerender <clip>`; if it persists, check its source pts.
- c_sync FAIL -> `sync_check.py diag` at the point; a real offset in one clip -> fix that clip's raw range / audio (owner),
  rebuild. See "Known limits" for the B-roll point issue.
- Missing optional layer (no graphics, no music, no subs yet) -> skipped with a note; the assembler runs at every stage.

## Codec choice (measured 2026-11-22, Mac mini M4, C001 = F84 HLG 4K30 -> 4K60, 359 frames, load 8-10)
| mezzanine | encode | size | PSNR / SSIM vs ProRes 422 HQ |
|---|---|---|---|
| ProRes 422 HQ (prores_videotoolbox) | 9.3 s | 1244 MB | reference |
| ProRes 422 HQ (prores_ks, software) | 21.1 s | 1076 MB | - |
| HEVC main10 VT 120 Mbit/s (real ~103) | 6.5 s | 77 MB | 57.8 dB / 0.9994 |
| HEVC main10 VT 200 Mbit/s | 6.5 s | 154 MB | 60.1 dB / 0.9997 |
-> HEVC 120 Mbit/s: visually lossless for one more generation, 16x smaller (a 12-min 4K60 video ~ 11 GB of cache instead of
~160 GB), hardware decode in the final pass. One re-encode only: raw -> mezzanine -> final.

## ebio change (made by this skill, 2026-11-22; backup `/Volumes/CLAUDE/3_Work/scratch/eb-assembler/backup/ebio.py.before-frame-timeline`)
`Project.clip_raw_range()` is now frame-accurate when edl.json has `fps`: in-point = first source frame at/after the word
in-point (grid k/source_fps), length = whole frames at the EDL fps (`exact=True` gives the old value). `timeline()` adds
`tl_f`, `n` per clip, `fps`, `frames`, B clips start on the frame nearest their word and carry `raw`. So colorist (stab trf
frame 0), sound (voice WAV span), sync and the assembler all use the same frames/samples. On the test slice the old timeline
said 48.97 s, the frame-accurate one 48.90 s (2934 frames) - 70 ms of drift over 9 clips.

## Tested on (2026-11-22, `/Volumes/CLAUDE/3_Work/montage/sakura-test-slice`, hand-made EDL: 9 A + 2 B clips, real 4K Sakura raw,
F84/F88 HLG 10-bit 30 fps, F85 HLG 60 fps, F42/F45/F30/F09 SDR 60 fps (VFR); subs from eb-subber; machine shared, load 8-10)
1. **Full 4K build (first run)**: 2934 frames 3840x2160 60 fps, 295 MB (48 Mbit/s). Timings: timeline 0.1 s · plan 2.8 s ·
   layers 39 s (cue PNGs at 4K, word-highlight states; cached afterwards: 1.8 s) · 11 mezzanines 77 s (2 parallel; 5-25 s each)
   · audio 0.9 s · final encode 79 s · decode scan 39 s · eb-sync 356 s. Total 594 s (238 s without sync).
   Proxy build (720p, from analysis proxies): mezzanines ~30 s cold, final 14 s, scan 4 s.
2. **eb-sync on the result** (EDL mode, 11 points): every measured point within 1 frame (16.7 ms):
   | clip | raw | A/V ms | | clip | raw | A/V ms |
   |---|---|---|---|---|---|---|
   | C001 | F84 30p HLG | -8.0 | | C006 | F85 60p HLG | +2.4 |
   | C002 | F84 | -8.1 | | C007 | F85 | +2.4 |
   | C003 | F84 | not measurable in EDL mode (B clip C010 over its middle); blind pass: -2.1 (picture_static) | | C008 | F88 30p HLG | -8.5 |
   | C004 | F42 60p | not measurable in EDL mode (B clip C011 over its middle); blind pass: -0.1 | | C009 | F88 | -7.6 |
   | C005 | F45 60p | -4.1 (3 points) | | | | |
   k_sync_2 PASS (audio 48.900 = video 48.900 s). **Verdict FAIL** only because k_sync_0 demands a measured point in every A
   clip and eb-sync places that point at the clip middle, which the B-roll covers (see Known limits). The assembler honours
   the hard gate: the file was renamed FINAL_FAILED.mp4, exit 2. The 30 fps sources read -8 ms = eb-sync's own measured bias
   on 30 fps raw (-6 ms, its SKILL.md).
3. **Change one thing**: eb-colorist `color_ref.py --auto` + `color_fit.py --target C005` wrote K005 (skin_only, dE00 5.11 ->
   2.59). `--explain` listed exactly `C005 RE-RENDER: color changed`, all others cached. Rebuild: only C005 re-rendered
   (20.0 s); mezzanine stage 20 s vs 77 s; total without sync 139 s vs 238 s (fixed costs: final encode ~70-80 s + scan ~40 s
   for 49 s of 4K). Frame 1400 (before any changed content) of the rebuilt final was bit-identical to the earlier final.
4. **Graphic anchored to a word**: G01 location-pin "JAFFA / Tel Aviv" rendered by eb-motion `render_gfx.py --size 3840x2160
   --fps 60` (240 frames, 101 s), `anchor.word` W00499 "cream" (raw F45 8.62 s). Resolved to timeline 23.617 s = frame 1417.
   Verified against the build without the graphic: frames 1412-1417 identical (graphic frame 0 is transparent), the first
   changed frame is 1418 = graphic frame 1 (alpha 4), full pin at 1421 = graphic frame 4 - the graphic's frame k sits on final
   frame 1417+k exactly; fade-out ends at 1656. Looked at: pin appears as "cream" is highlighted, lower-left, clear of face and
   subtitles. Rebuild: 0 mezzanines, final 79 s.
5. **Decode scan + boundaries** (every run): 2934/2934 frames, 0 decoder errors, 0 black, 0 flash; 22 boundary frames: final vs
   own mezzanine median |diff| 0.0-1.4, vs the neighbouring shot 55-72 -> all PASS. Looked at a sheet of 12 boundary/mid frames
   of the 4K final: HLG clips tone-mapped correctly, cuts clean, B clips in place. Found by looking: a subtitle's 0.4 s hold
   crossed the cut into the next shot ("a lot of food." over the cafe) -> fixed: a cue never holds past its clip's end.
6. **Blur path** (scratch project `/Volumes/CLAUDE/3_Work/scratch/eb-assembler/blurproj`, F42 24-28 s at 4K with the live B087
   stranger-face track): 243 frames blurred through the plib pipe, scan PASS, stranger face blurred on the frame looked at,
   model untouched. Cost: 48 s for 4 s of 4K (~5 fps, Python pipe) vs ~25 s for a 7 s clip without blur.

7. **State left in the slice** (run 4, all layers incl. G01 + subs, nothing re-rendered): final 77 s, scan 54 s, sync 212 s ->
   FAIL_SYNC for the B-roll point reason above -> `50_build/FINAL_FAILED.mp4` + build.json; no FINAL.mp4 until eb-sync is fixed.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
- `edl.json` clip `punch {scale,cx,cy}` (static punch-cut by eb-cutter) is now applied per clip (crop around cx,cy by 1/scale,
  lanczos back to output size) and is part of the clip's cache key. Verified: filter graph runs on a test source; NOT yet seen
  in a real build (the slice EDL has no punch).
- Subtitles: eb-subber's `30_elements/subs/subs.mov` is used when current (checked: `--explain` on the slice -> `subber subs.mov`);
  otherwise the assembler draws them and warns.
- Audio: every stem / master length is compared with `ebio.Project.audio_samples()` (frames/fps*48000); any difference is a
  WARN "audio CONTRACT" + listed in build.json `audio.stem_lengths`. Not exercised (no stems in the slice yet).
- c_sync report path `40_checks/c_sync__final.json` (via `ebio.check_rel`); subprocesses get `stdin=DEVNULL`.
- Still NOT applied: `audio_from` (voice of another take), `fx` transitions, `ramp`; vertical sources are crop-to-fill with a
  subject-aware window since 2026-11-22 (no blurred sides); a designed frame (vt_multi/vt_outpaint) is still not implemented.

## 2026-11-22 fix round (e2e B-list; acceptance agent)
- **FINAL.srt**: every full build writes `50_build/FINAL.srt` (also when the video is up to date): one SRT entry per on-screen
  cue (the corrected `lines` from subs.json, 1-2 lines exactly as burned in), times from frames - eb-subber's subs.mov cue
  frames (render.json `cues f0/f1`) when that overlay is used, else the assembler's own placed cues. No subtitles -> an old
  FINAL.srt is moved to `cache/_rejected/`. build.json `srt`. Tested: 15 cues on the copy, oftv-check's parser reads it as English.
- **Vertical / non-16:9 sources: no blurred sides any more (DUCK r40/r119).** Crop-to-fill: scale to cover WxH, crop a WxH
  window centred on the subject. Centre priority: EDL `crop {cx, cy}` override -> shots.json shot `subject_box`/`person_box`
  (fractions, upright) -> Apple Vision (ebvision) on 3 frames of the clip from the upright proxy (largest face put at 38 % of
  the crop height, else largest person box head end) -> centre (+ warning). Cached in `cache/vertical/`; part of the clip key
  (`vertical.fill/cx/cy/method`). Static window per clip (no tracking); a portrait 9:16 source is upscaled ~1.8x (softer).
  vt_outpaint / vt_multi still not implemented -> crop-to-fill + note.
- **Rotation direction fixed**: a display-matrix rotation r needs a turn of -r (ffmpeg autorotate); the old map turned
  iPhone portrait (r = -90) upside down (seen on F34 vs autorotate/proxy). Clip key of rotated clips changed (`rotation.turn`).
- **Scoped checks on rebuilds**: without `--final`, a rebuild of a PASSED full build with the same length/fps/size/audio
  (`audio_desc`)/subtitle overlay decodes only the changed clips + changed layer spans (+-2 frames = the seams) and runs
  eb-sync only on the A clips there (others reuse their rows). build.json `checks_scope`, scan `scope/ranges`; c_sync
  `coverage.scope "scoped"` -> acceptance / plan.py do NOT accept it as the hard stop. `--final` = full scan + full sync, and
  "up to date" is not trusted for `--final` unless the previous build was full. Changes over 50 % of the video -> full.
  Tested: scoped scan of 276 frames 4.0 s vs 41 s full; range seek frame-exact (MAD 0 vs full decode); check_scope unit test on
  the live metadata (read-only): one changed clip -> 216 frames + sync C005-C007; gfx change -> its span; --final / no
  audio_desc -> full. **A real scoped rebuild has not been run** (orchestrator runs the integrated rebuild).
- build.json `file_sha1_16` (c_oftv reuses the decode scan only for that exact file) and `audio_desc`.

## Known limits (honest)
- **eb-sync places its EDL-mode point at each A clip's middle**; when a B clip covers it the clip is "not measurable" and
  c_sync FAILS -> today every edit with B-roll over a clip middle fails the gate although sync is fine. Fix belongs in
  eb-sync (`plan_points`: put the point in the longest stretch of the A clip NOT covered by any B clip of timeline.json).
- Not exercised on this slice: look graphs (L###), stabilisation (T###), vertical/rotated sources (vt_frame / vt_crop and the
  `rotation_tag_wrong` path are written but untested; blur tracks made on autorotated proxies may not match a raw decoded with
  -noautorotate on rotated files), speed != 1, inserts, VFX layers, sound stems/master (no sound skill output in the slice -
  audio was the raw guide), subber's own render.mov.
- eb-vfx renders a baked, ungraded plate (opaque mp4, plate resolution); the assembler places it but warns - an alpha layer from
  eb-vfx would let it sit over the graded mezzanine.
- Blur clips go through an 8-bit pipe (plib works on uint8) and are ~5x slower than other clips.
- Final encode + scan are fixed costs (~2.4 s per second of 4K60 under load); eb-sync is the slowest step (~4-6 min for 49 s).
- Old mezzanines stay in `50_build/cache/clips` (keyed, never deleted automatically) - pruning needs DUCK's yes.
- The assembler draws subtitles itself from subs.json + style.json (word-highlight states, emph by weight) until eb-subber
  delivers a current `subs/subs.mov` (frames == timeline frames, newer than subs.json/style.json - then it is laid at 0:00 unscaled); band clash card-vs-subtitle is not checked here (c_onetext).

## Round 2 (2026-11-22)
- 50_build/timeline.json is written BEFORE eb-sync runs (sync reads it); before, the first build after an EDL change was measured against the previous timeline (+1 frame on every later clip).
