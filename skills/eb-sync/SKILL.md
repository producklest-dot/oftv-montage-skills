---
name: eb-sync
description: Hard-stop critic c_sync of DUCK's OFTV editor brain ("Синхрон", tool t_syncraw "Звірка з оригіналом", gap "синхрон проти оригіналу"). Measures A/V sync of any rendered video (final, proxy, piece) against the RAW camera clips - audio offset by cross-correlation with raw audio, picture offset by edge-map frame matching with exact PyAV pts - at many points, works blind (no EDL) or per A-clip from timeline.json; plus audio length = video length, and a sample-accurate WAV-vs-WAV check the sound skill runs after EVERY audio step. Writes 40_checks/c_sync__final.json (CONTRACTS v2 per-piece name; old c_sync.json still read). Triggers - "перевір синхрон", "звук з'їхав", "губи не збігаються", "sync check", "c_sync", after every render, after every audio processing step, before eb-acceptance.
---

# eb-sync - critic c_sync (HARD STOP)

## Purpose
Lips must match the voice. The old Sakura edit shipped with the picture 417 ms late for ~15 versions because every version was
compared with the previous one (lesson x_3) and audio-vs-audio checks cannot see a picture offset. This critic compares the
rendered video with the **raw camera files only** (ground truth), never with an earlier render.

Brain: `eb critic c_sync` -> checks `k_sync_0` (offset vs raw at many points), `k_sync_1` (offset unchanged after each audio step),
`k_sync_2` (audio length = video length). Tool `t_syncraw`. Lessons x_2, x_3. Rules that send work here: r39, r95, r100
(voice from one take + picture from another only where lips are not visible -> such points show up as `picture_other_take`).

## Reads
- `10_analysis/sources.json` (raw ids, `src`, `proxy`), raw files (read-only), proxies `50_build/cache/proxy/F##.mp4`
  (used for picture only when their frame count / start / fps equal the raw's; otherwise the raw is decoded).
- `50_build/timeline.json` if present -> EDL mode (see below): A rows (`f`, `raw`, `tl_s/tl_e`, `tl_f`, `n`), B rows
  (`track:"B"`, `over`), `fps`, `layers.placed.inserts` and full-screen graphics (`layers.placed.gfx_*` with `fullscreen` /
  `layer:"full"`, or `30_elements/gfx/G##/spec.json` `pos.zone:"full"`) = spans where the A picture is covered.
- `30_elements/voice/stem_voice.wav` if the sound skill wrote it (EDL mode measures audio on the voice-only stem after
  proving the stem sits within 1 frame of the final mix; `--no-stem` to skip).
- `30_elements/voice/voice.json` + `20_plan/edl.json` + `10_analysis/words.json` if present (k_sync_1 per voice clip).
- The video to check (any render).

## Writes
- `40_checks/c_sync__<piece>.json` (default `c_sync__final.json`, from `--checked`; CONTRACTS v2) (CONTRACTS check format + extra keys `video`, `method`, and `points[]` (blind) or `clips[]` (EDL:
  per A clip status `measured` / `audio_only_covered` / `unmeasurable`, `av_ms`, `threshold_ms`, `bias_ms`, `free_spans`, `tries`)). `--out` writes elsewhere (tests).
- Cache (owned by this skill): `50_build/cache/sync/F##.a16.npy` (16 kHz mono), `F##.feat.npy` (40 log bands, 10 ms hop),
  `F##.json`, `F##.proxy.json`. Invalidated by raw size+mtime. 88 Sakura clips = 143 MB, built in ~90 s.
- Scratch: `/Volumes/CLAUDE/3_Work/scratch/eb-sync/` (selftest renders, diag sheets).

## Steps
1. `eb critic c_sync` (re-read the checks; if the brain added one, implement it or mark it manual here).
2. `sync_check.py cache <project>` once per project (also runs implicitly).
3. After every render: `sync_check.py check <project> <video> [--checked final|proxy|C014]`.
4. Read the table (stderr) and the JSON. For every point over the threshold and for every `picture_other_take` point run
   `sync_check.py diag <project> <video> <t> --f F##` and LOOK at the sheet: row 1 = final frames, row 2 = raw where the audio is,
   row 3 = raw where the picture is. If row 1 matches row 3 and not row 2 and her mouth is visible -> real desync: send the
   clip to the cutter/assembler (one fix = that clip only), re-render, re-check. If lips are not visible (r39/r100 take swap)
   note it in the point as accepted with the sheet path as evidence.
5. Sound skill: after EVERY processing step on a voice/mix WAV: `sync_check.py wavcmp <input.wav> <output.wav>` (exit 1 = stop),
   or `sync_check.py chain <source.wav> <step1.wav> <step2.wav> ...`. In Python: `from synclib import wav_compare`.

## Commands
```
PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-sync/scripts
nice -n 10 $PY $S/sync_check.py cache   <project>
nice -n 10 $PY $S/sync_check.py check   <project> <video> [--points N] [--checked final] [--out x.json] [--no-timeline] [--no-stem]
nice -n 10 $PY $S/sync_check.py diag    <project> <video> <t_seconds> [--f F45]
nice -n 10 $PY $S/sync_check.py wavcmp  <source.wav> <processed.wav> [--json]
nice -n 10 $PY $S/sync_check.py chain   <source.wav> <step1.wav> [<step2.wav> ...]
nice -n 10 $PY $S/sync_check.py rejudge <project> <c_sync.json> [--out x.json]   # new thresholds, no re-measure
nice -n 10 $PY $S/sync_check.py selftest <project> --clip F56 --at 20 [--len 40]     # bias + known-shift recovery
```
Sign: `av_ms = v_off - a_off`; **negative = picture late** (audio early), positive = audio late.

## Method (what each number is)
- Audio: final audio and raw audio -> 16 kHz mono (ffmpeg). 4 s window per point. Coarse: 40 log-spaced band energies
  (80-7600 Hz, 10 ms hop), per-band locally normalised cross-correlation over ALL raw clips (blind) or over one clip's range
  (EDL mode). Accept if score >= 0.55 and >= 0.12 above the next-best place (other clip or > 1 s away). Fine: GCC-PHAT on the
  waveform, 150-4000 Hz, +-60 ms, parabolic sub-sample. Presentation times use each stream's start_time.
- Picture: PyAV decode with exact pts (duplicate pts dropped) - never `-vf fps=30` (misreads files with DTS collisions, the
  cause of the earlier -55 ms bias). Final frames 2 s around the point, raw +-1 s around the audio offset. Edge maps of 128x72
  gray, subtitle band (bottom 20 %) masked. Geometry search: zoom 1.0-1.5 with crop centres, mirrored shots, portrait raw
  cropped to 16:9 or pillarboxed. Then time search on a 2 ms grid: correlation of FRAME DIFFERENCES (motion) between final and
  raw (raw frames linearly interpolated between their pts). Accept if diff-corr >= 0.60 (selftests >= 0.94, eye-confirmed Sakura points >= 0.76; below = `picture_weak`), peak sharper than +-67 ms by >= 0.03,
  peak not at the search edge.
- Threshold: |A/V| <= 1 frame of the checked video (33.3 ms at 30 fps). Why: the edit can only place picture in whole frames,
  so a correct cut is within +-0.5 frame plus method error (measured below as < 5 ms); one frame is stricter than broadcast
  detectability (ITU-R BT.1359: +45 / -125 ms) because DUCK noticed 0.4 s and the brain treats sync as a hard stop.
- k_sync_0 (blind) FAILS if any measured point is over the threshold or fewer than 5 points could be measured.
- **EDL mode** (timeline.json exists; the normal mode inside the pipeline). Per A clip: free spans = clip minus B clips, inserts
  and full-screen graphics (0.1 s margin). Candidate points in every free span >= 1 s: start-third, end-third, middle (longest
  span first, up to 4 tries). Audio = 4 s (or clip length) of the voice stem / final mix around the point, GCC-PHAT only
  +-0.25 s around the raw time the EDL expects (no search over other clips) -> `audio_dev_ms` vs the EDL. Picture searched
  +-0.6 s around the audio offset. A clip fully covered by B-roll/inserts -> `audio_only_covered`: audio vs the EDL's raw
  position must be within the limit; counts as measured. Limit per clip = 1 frame of the COARSER of output fps and source fps
  (60 fps output of a 30 fps iPhone clip: 33.3 ms, because each source frame is shown twice and a correct edit can be up to
  half a source frame off; 60 fps source: 16.7 ms).
  FAIL only if: a measured A/V or audio-vs-EDL offset is over the limit; fewer than **60 %** of A clips measured (picture or
  audio-only); no clip measured by picture (audio-only cannot see a picture shift); or the voice stem is not aligned with the mix.
  Why 60 %: a global shift (the 417 ms class) shows in every clip, so one picture point catches it; local shifts (v20 2:41,
  7:28) live in single clips, so the share bounds the unchecked risk - on the old music-heavy final only ~42 % of blind points
  were measurable because music masked the voice; with the voice stem and the covered-clip rule a share under 60 % means
  something is wrong and a person should look. Unmeasurable clips are listed in k_sync_0 items with `"for":"conductor"`.
- Known method bias (included in the numbers, NOT subtracted; reported per clip as `bias_ms`): about -1.6 ms on 60 fps raw,
  about -7 ms on 30 fps raw (selftest -6.0; test slice F84/F88 -7.6..-8.5).
- k_sync_2: |audio stream duration - video stream duration| <= 1 frame (ffprobe).
- k_sync_1: with voice.json, each voice WAV vs its raw range decoded at the same rate: same length in samples and GCC-PHAT lag
  at 6 windows <= 1 sample. Without voice.json: NA (final audio vs raw is still measured in k_sync_0).

## Gate
c_sync is a hard stop: eb-acceptance must not show DUCK a video whose latest `40_checks/c_sync__final.json` is not PASS for that exact
file. Re-run after every render and after every audio step (wavcmp).

## Failure handling
- Over threshold -> diag sheet, decide real vs take swap (step 4), fix only that clip, re-render, re-check (r125: if the same fix
  fails twice, a third try by another method - e.g. re-cut the clip from raw with word ids - then drop + report).
- Too few measured points (music over everything, heavy speed ramps): add `--points 60`, or run on a pre-music render (voice only)
  of the same timeline; if still < 5, manual procedure: for 5 talking shots extract 10 final frames + the raw frames at the audio
  offset with `diag` and confirm mouth shapes match; write the sheet paths as evidence.
- wavcmp FAIL -> the step that broke it is the last one compared; fix its parameters (e.g. ffmpeg `alimiter` needs `latency=1`),
  never "fix" by shifting the audio blindly.

## Scoped re-check (2026-11-22, for eb-assembler rebuilds)
`check ... --clips C006,C007 [--merge-from <previous c_sync json>]`: only those A clips are measured; every other A clip
reuses its row from the previous report when its timeline span (and raw range, stored in rows since now) is unchanged.
The report gets `coverage {"atoms", "scope": "scoped"|"full", "measured", "reused", "reused_from"}` and the evidence says
SCOPED. eb-acceptance / plan.py never accept a scoped c_sync as the hard stop: the last build before acceptance is
`assemble.py --final` (full). Tested on the copy: --clips C006,C001 measured 2, reused 16, 35 s vs 58 s full (k_sync_1
FAILed there only because the copy has no voice wavs).

## Tested on (2026-11-21, real Sakura material; Mac mini under load ~12 from parallel agents)
Raw cache: 88 clips (13.7 GB of 4K MOV) -> 143 MB in 85-120 s. A 12-min final with 48 points took 15 min (~19 s/point).

Selftest (`selftest_result.json`; synthetic renders = raw excerpt -> 1080p 30 fps H.264/AAC, shifts derived from that base;
blind search over all 88 clips found the right clip at every point):
| raw clip | raw vs raw (bias) | audio +200 ms | audio -100 ms | picture late 433.3 ms (tpad = 13 whole frames) |
|---|---|---|---|---|
| F56 60 fps, 8 pts | -1.6 ms (-3.6..+4.4) | +198.5 (err -1.5) | -101.6 (err -1.6) | -433.8 (err -0.5) |
| F86 30 fps, 6 pts | -6.0 ms (-8..+6) | +194.0 (err -6.0) | -106.0 (err -6.0) | -440.0 (err -6.7) |
EDL mode (mini project with a 2-clip timeline.json, scratch/eb-sync/tlproj): base PASS 5/5 (+0.4 ms), picture-late FAIL 5/5 (-435.8).
So the method bias is about -2 ms on 60 fps raw and -6 ms on 30 fps raw (the old method's -55 ms bias is gone).
Note: my first +200 ms test measured 42.7 ms - correctly: `-ss` + `adelay` in one ffmpeg pass trims the pre-roll after the
filter, so the file really was only 42.7 ms late. Build shifted test files from a base file, never in the seeking pass.

Old edit, blind mode (no EDL), 48 points each, `--out` to scratch (`/Volumes/CLAUDE/3_Work/scratch/eb-sync/c_sync_v17.json`, `_v20.json`):
| point | raw | v20 A/V ms | v17 A/V ms |
|---|---|---|---|
| 0:55 | F56 | -5.6 | -441.8 |
| 1:14 | F56 | -18.1 | -452.0 |
| 1:29 / 1:40 | F57 | -6.5 / -10.5 | -440.3 / -446.3 |
| 2:07 | F58 | -18.5 | -452.3 |
| 2:26 | F15 | -4.5 | -438.3 |
| **2:41** | F14 | **-174.5** | -606.2 |
| 4:38 | F36 | +1.0 | -434.0 |
| 5:01 / 5:04 | F50 | -5.0 / -15.1 | -446.1 / -448.1 |
| 5:35 / 5:38 | F29 | +25.2 / +21.2 | -407.8 / -411.9 |
| 6:43 / 7:02 | F42 | -13.1 / -11.0 | weak |
| **7:28** | F45 | **-317.2** | -752.3 |
| 7:43 | F45 | -11.0 | -444.1 |
| 9:21 / 9:22 | F86 | +25.2 / +27.2 | -407.8 |
| 11:00 | F82 | -19.1 | -452.1 |
- v17: FAIL, 19/48 measured, median -446 ms (picture late; v17 -> v20 moved the picture by ~435 ms = 13 frames). The skill FAILS it.
- v20: FAIL, 20/48 measured, median -8.5 ms, but TWO REAL local desyncs nobody had found: 2:41 picture 174 ms late (F14) and
  7:28 picture 317 ms late (F45, talking head eating ice cream). Both confirmed by eye with `diag` sheets
  (`scratch/eb-sync/diag_SAKURA_Israel_v28_FINAL_v20_161.37.jpg`, `..._448.67.jpg`: final frames match raw at the picture
  offset, not at the audio offset). Plus k_sync_2 FAIL on both (audio stream 355 / 229 ms shorter than video).
- Not measurable in v20: 17 points audio_no_match (music-only intro/montages, b-roll under music, sped-up parts),
  7 picture_not_from_clip (b-roll over her voice - correct, not a sync point), 4 picture_weak (stabilised/zoomed shots,
  animated hearts overlay: 6:05 -39 ms, 9:51 -72 ms looked identical by eye at 2-frame difference -> undecidable, left for manual).
- wavcmp on real raw audio (F56, 48 kHz, 20 s): `alimiter` default -> FAIL lag 47 samples (0.98 ms lookahead), `alimiter
  latency=1:level=0` -> PASS 0 samples, highpass+EQ+acompressor -> PASS (0.002 ms), adelay 10 ms -> FAIL 480 samples.

EDL mode (2026-11-22, test slice `/Volumes/CLAUDE/3_Work/montage/sakura-test-slice`, FINAL_FAILED.mp4 4K HEVC 60 fps, 48.9 s,
9 A + 2 B clips; reports in `/Volumes/CLAUDE/3_Work/scratch/eb-sync/slice_c_sync.json` and `slice_tests/`):
| clip | raw (fps) | point | A/V ms | audio vs EDL ms | limit |
|---|---|---|---|---|---|
| C001 | F84 (30) | 1.10 | -8.0 | 0.0 | 33.3 |
| C002 | F84 (30) | 7.08 | -8.0 | +0.4 | 33.3 |
| C003 | F84 (30) | 13.86 (B-roll C010 covers 9.8-12.8) | -8.0 | +1.4 | 33.3 |
| C004 | F42 (60) | 20.30 (B-roll C011 covers 16.7-19.2) | +1.0 | -0.2 | 16.7 |
| C005 | F45 (60) | 23.55 | -5.0 | 0.0 | 16.7 |
| C006 / C007 | F85 (60) | 30.47 / 33.97 | -2.0 / -2.0 | -3.6 / -5.3 | 16.7 |
| C008 / C009 | F88 (30) | 40.67 / 44.65 | -8.0 / -8.0 | -0.4 / +1.7 | 33.3 |
PASS 9/9 clips by picture, first candidate each. Run time 57 s inside the script (77 s wall incl. Python start) vs 356 s before:
only the 5 raw clips used are loaded, audio is GCC only around the EDL position, picture search +-0.6 s with an 8 ms -> 1 ms
grid and an early stop of the geometry grid. Negative controls on the same build: audio +50 ms (adelay, video copied) -> FAIL
9/9 (A/V +42..+51, audio vs EDL +45..+52); picture +100 ms late (`-itsoffset 0.1`) -> FAIL 9/9 (-99..-109). Covered clip: a
fake B clip over all of C002 -> `audio_only_covered` +0.4 ms, PASS. Voice-stem path: ran only with a FAKE stem (the final mix
saved as stem_voice.wav, alignment 0.0 ms) - code path works, real stem not tested (none exists yet).

Known limits (honest):
- Needs her voice audible: music-only or VO-from-elsewhere spans cannot be measured (counted, reported, never PASSed alone).
- Speed-changed picture over live voice, heavy stabilisation, animated overlays lower the picture score -> `picture_weak`.
- Vertical raw framing (vt_crop / vt_frame) geometry exists in code but no Sakura point exercised it; rotation sign untested.
- Take swaps within +-1 s of the same clip would read as a desync -> use `diag` and judge lips (r39/r100).
- k_sync_1 per-voice-clip path (voice.json + EDL) is written but NOT run: no voice.json exists yet. wav_compare itself is tested.
- 30 fps raw has a plateau: +-8 ms spread. Threshold 33 ms leaves margin for both.

## Round 2 (2026-11-22)
- coverage.atoms now lists EVERY EDL clip; clips without speech (wordless A clips, B-roll) are in coverage.na as 'N/A (no voice)' so acceptance sees full coverage.
