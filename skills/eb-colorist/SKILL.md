---
name: eb-colorist
description: Colorist stage of DUCK's OFTV editor brain (role `colorist`, pieces color / stab / look, critics c_skin c_even c_flicker c_look c_quality, gap skills "стабілізація" and "кіно-вигляд"). Per CLIP - skin-matched colour to one reference frame (wraps oftv-color), shake measure + vidstab with limited crop, conservative "camera, not phone" look with invisible skin retouch and optional background softening; one small JSON per clip so one bad shot is fixed alone. Triggers - "колорист", "колір по шкірі", "зрівняй кадри", "стабілізуй", "тряска", "кіно-вигляд", "щоб виглядало як на камеру", "ретуш", "eb-colorist", after the cutter locks edl.json.
---

# eb-colorist  (role `colorist`: color, stab, look)

## Purpose
DUCK: colour natural and even; the MODEL looks the same in every shot (home / day street / evening / food) - skin is
stabilised, the scene's mood may differ (night/neon keep their light, only her skin is matched: r26, r67); the picture should
look "shot on a camera, not a cheap iPhone" (clean, light on her face, optional soft background only where the matte is
clean, subtle film character: r54, r53); retouch = whatever is needed but invisible, she still looks like herself (r97, r98);
unsalvageable light -> stylise, else the cutter covers it (r68); shaky but fixable -> stabilise and re-check graphics (r8),
not fixable -> the cutter replaces the shot (r9); 4K out when shot in 4K.
Lessons already paid for (cards/lessons.md): x_5 match by SKIN to a reference, never a global filter; x_6 a fix of one clip
must not touch another (one JSON + one cube per clip); x_0/x_1 never patch a rendered file - the assembler renders once
from these per-clip filter strings; x_8 two failures in a row -> change method.

## Reads
- `10_analysis/sources.json` (path, fps, w/h, rotation, vertical, folder) · `20_plan/edl.json` + `edl.lock` (clip ranges via
  `ebio.clip_raw_range`) · `10_analysis/shots.json` `look.daypart` when present · `10_analysis/profile.json` dial `d_look`
  (how strong the look may be; today one preset) · `30_elements/color/reference.jpg` (DUCK's frame if he gave one).
- Reused code (not rewritten): `~/.claude/skills/oftv-color/scripts/color_match.py` (skin Reinhard -> .cube) and
  `color_check.py` (skin definition: YuNet face gate + YCrCb mask at 640 px, gates).

## Writes (only these; ids share the clip number: C014 -> K014 / T014 / L014)
- `30_elements/color/reference.jpg` + `reference.json`; `color/K###.json` + `K###.cube` + `color/frames/K###_*.png`
- `30_elements/stab/T###.json` + `T###.trf` (+ `T###_check640.mp4`, residual check render)
- `30_elements/look/look_preset.json` (ONE per video), `look/L###.json` + `L###_light.png` + `L###_region.png`
  (+ `L###_matte.mp4`, `L###_matte.json`, `L###_matte_check.jpg` when background softening is tried)
- `30_elements/renders/<clip>_{before,graded,look}.mp4|png`, `<clip>_board.jpg` (test excerpts for critics/boards)
- critics write `40_checks/c_skin.json c_even.json (+c_even_state.json) c_flicker.json c_look.json c_quality.json`
Raw-file tests (no clip ids yet) go to a scratch dir (`--out`), keyed `K_F86_5-15` etc. - never into 30_elements.

JSON fields beyond CONTRACTS.md examples (the assembler relies on them):
- K: `filter.input_args` (VideoToolbox hwaccel args for HDR sources, else []), `filter.vf` (normalise + lut3d),
  `filter.sw_vf` (software tone-map fallback), `mode` global|skin_only|none, `salvage` ok|stylise|no_skin, `raw` [s,e].
- T: `decision` none|stab|replace, `filter` (vidstabtransform...; apply to EXACTLY the trimmed range raw[s,e]), `before`/`after`
  shake metrics, `recheck` ["c_spatial"] when stabilised (r8).
- L: `filter_complex` (graph `[in]` -> `[out]`, input = clip AFTER normalise/stab/lut3d), `preset_hash`, `retouch_not_automated`.
Assembler order per clip: `input_args` -> `-ss raw_s -i raw -t dur` -> normalise -> vidstabtransform -> lut3d -> look graph.

## Steps
0. `eb stage colorist` (5 steps, 10 rules), `eb critic c_skin|c_even|c_flicker|c_look|c_quality`, `eb if колір|тряска|ретуш`.
1. Reference (step "Вибрати еталонний кадр"): DUCK's frame first (`color_ref.py --image`). No frame from DUCK -> `--auto` over
   the talking-head clips, then SHOW the chosen frame to DUCK before grading everything (memory color-match-by-skin).
2. Stabilise shaky clips (r8): `stab.py` per clip. decision none / stab / replace. replace -> tell the cutter (r9).
3. Colour per clip by skin (t_skin): `color_fit.py` per clip. Night/neon (sun < -4 deg from the clip's own time+GPS, or
   shots.json daypart night, or measured dark/neon) -> skin_only qualifier cube: her skin moves to the reference, the scene keeps
   its light (r26). `salvage: stylise` -> r68 (stylise the scene: e.g. a consistent night teal / mono for that scene, re-run
   c_skin; if still FAIL the cutter covers it).
4. Look per clip: `look.py` (same preset for all clips). Background softening only after `matte.py` and only if `edge_ok`
   AND the agent's look at `L###_matte_check.jpg` is clean (r53); otherwise `--bg-blur off`.
5. Render excerpts (`render.py`) for clips the critics will judge (all clips with a face; all stabilised clips).
6. Critics in a SEPARATE agent (maker != critic): c_skin, c_even (neighbours, home vs street, "fix one broke another"),
   c_quality, c_look (+ the MANUAL looks), c_flicker on the assembled proxy/FINAL. Fix ONLY the clip a critic names (r25: both
   neighbours to the reference skin, not one to the other), re-run that clip's critic + c_even.

## Commands  (C=~/.claude/skills/eb-colorist/scripts, PY=~/Apps/_venvs/engine/bin/python; all ffmpeg calls are `nice -n 10 ... -threads 4`)
```
$PY $C/color_ref.py --project P --image duck_ref.png            # or --auto C001 C005 ... | --target C003 --t 4.2
$PY $C/stab.py      --project P --target C014 [--crop-max 6]
$PY $C/color_fit.py --project P --target C014 [--mode auto|global|skin_only] [--strength 0.8]
$PY $C/matte.py     --project P --target C014                   # optional, only if background softening is wanted
$PY $C/look.py      --project P --target C014 [--bg-blur auto] [--retouch auto|on|off] [--strength 0.3]   # re-run look.py after any colour refit
$PY $C/render.py    --project P --target C014 [--dur 5]
$PY $C/critic.py c_skin|c_even|c_quality|c_look --project P [--clips C001 ...] [--manual k_look_5=PASS:"what I saw" ...]
$PY $C/critic.py c_flicker --project P --video 50_build/proxy.mp4
$PY $C/shake.py any.mp4 [--s 0 --e 8]                            # the shake number for any file
```
Test mode: `--target F86:5-15 --out /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test` (and `--clips F86:5-15 ... --out ...`).

## Gate
c_skin, c_even, c_quality, c_look PASS (MANUAL items recorded with `--manual`), c_flicker PASS on the assembled render.
Then c_spatial for every stabilised clip that carries graphics (r8).

## Failure handling (r125)
- skin dE00 > 6 after fit: 2nd try = other mode (global <-> skin_only) or a better-lit frame set (`--n 9`); 3rd = stylise the
  scene (r68); still FAIL -> remove the clip and tell the cutter to cover it (report, do not loop).
- stab residual above gate: 2nd try `--crop-max 8`; then `decision replace` -> cutter (r9). Never crop > 8 % on 4K-out.
- retouch visible / floating (k_look_y0 FAIL): halve `--strength`; still visible -> `--retouch off` for that clip (r98);
  if the clip is unusable without retouch -> cutter replaces it.
- matte dirty: `--bg-blur off` for that clip (r53). Never ship a blur over a dirty hair edge.

## Thresholds and where they come from
- skin dE00 to reference <= 3 good / <= 6 gate, skin hue 35..70, clip-to-clip skin dE00 <= 6, highlight clip <= 2 % on person
  shots: oftv-color gates (color_check.py / SKILL.md, tested 2026-11-20 on SAKURA/VICKY/ARIA).
- everything else is a FIRST value measured on the Sakura tests below - recalibrate when DUCK rejects/accepts real results.

## Speed (measured 2026-11-21/22 on Mac mini M4, 4K60 HEVC iPhone, while 5-8 other agents loaded the machine; expect ~2x faster idle)
- input normalise + hevc_videotoolbox encode ("before"): 14-40 fps · + lut3d colour ("graded"): 7.5-20 fps
- + vidstab transform at 4K: ~2.5 fps · + look graph (bilateral retouch, masks, cas, grain at 4K): 1.1-3.7 fps  <- the bottleneck
- vidstabdetect: 960 px copy ~13 s for 6 s of 4K60 (full-res detect was 0.6 fps - never use it)
- shake measure ~15-55 s per clip; color_fit ~1 min of compute per clip (Python start-up on the busy sparsebundle added 2-3 min each)
- matte.py (RVM mobilenetv3, MPS, 1280 px): 3.2-7.7 fps
So a 10 min 4K60 final with look on every clip is ~1.5-4 h of render: render look only where it pays (faces), or run look at 1080p when
the output is 1080p.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
critic.py writes `c_skin__color`, `c_even__color`, `c_look__look`, `c_flicker__final`, `c_quality__stab` (project and test mode).
Re-ran c_skin in test mode on the 6 raw targets (`/Volumes/CLAUDE/3_Work/scratch/crystallise/colorist_test`): same verdict as before
(k_skin_0 FAIL only F53, k_skin_x0 FAIL 9.82). Proxies must be SDR + upright before any pixel analysis (CONTRACTS v2, r132).

## Tested on  (2026-11-21/22, Sakura Israel raw, scratch /Volumes/CLAUDE/3_Work/scratch/eb-colorist/test - raw ids, no 30_elements writes)
Reference = DUCK's frame from the Sakura v28 work (`sakura-verification/v22/v28/pt4/ref.png`, F56/F57 street): skin Lab
46.3/19.7/20.9, hue 46.7, neutral cast [-2.6, 5.4].
| clip (raw range) | light | mode | maker skin dE00 before -> after | CRITIC re-measured dE00 (other frames) | hue after | luma before -> after |
|---|---|---|---|---|---|---|
| F86 5-15 (home, HLG/DV) | indoor day | global 0.8 | 2.88 -> 1.81 | 1.98 | 47.8 | 0.377 -> 0.368 |
| F13 2-12 (cafe street) | day shade | global 0.8 | 4.05 -> 1.83 | 1.67 | 46.7 | 0.451 -> 0.425 |
| F57 30-40 (street, trees) | day | global 0.8 | 4.55 -> 1.21 | 1.19 | 46.2 | 0.413 -> 0.378 |
| F45 20-30 (food, stone wall) | indoor warm | global 0.8 | 11.18 -> 3.11 | 3.75 | 45.9 | 0.474 -> 0.395 |
| F50 10-20 (plaza 19:18) | night, lit | skin_only 1.0 | 9.58 -> 3.05 | 3.76 | 47.5 | 0.400 -> 0.460 |
| F53 20-30 (neon selfie) | night neon | skin_only 1.0 | 14.27 -> 4.39 | **6.36 FAIL** | 45.6 | 0.303 -> 0.242 |
c_skin: k_skin_1 PASS (all hues 40.8-49.9); k_skin_0 FAIL only on F53; k_skin_x0 FAIL (max pair dE00 9.82 F50 vs F53).
c_even: k_even_0 PASS home vs street 1.30; k_even_1 FAIL on F50->F53 (luma 0.236, skin 5.39) - both night, F53 is the outlier;
k_even_2 PASS on the 2nd run (only F50/F53 K changed, untouched clips did not move).
History that changed the code: (1) auto mode first called F50/F53 "global" (lit plaza luma 0.40) -> global brightened the night
scene and washed it; fixed with sun elevation from the clip's own CreationDate+GPS (F50 -32 deg, F53 -35 deg). (2) skin_only at
strength 0.8 left F53 at 8.59 (critic) -> default 1.0 for skin_only (critic 6.36, F50 5.09 -> 3.76). F53 = r68 case (stylise or cover).
My own look at the before/after stills (Read tool): day clips - skin matches the reference and looks natural; F45 skin is less
pink and right, but the stone wall got duller/darker (global Reinhard moves the whole frame: "different", not clearly better
for the background); F50 skin less yellow, night mood kept, warm stone shifted pinker with it (stone hue = skin hue); F53 face
less magenta while the neon on the wall stays - better, but still visibly off the others.

Stab (shake.py; gates residual shake <= 0.5 %, jitter <= 0.12 %/frame - first values from these clips):
| clip | decision | shake % before -> after | jitter before -> after | crop |
|---|---|---|---|---|
| F86, F13, F57, F45, F50 | none (0.02-0.11 %, jitter <= 0.024) | - | - | 0 |
| F31 1-7 walk from behind | none (jitter 0.021; a stab try made it WORSE 0.021 -> 0.055, now auto-reverted) | - | - | 0 |
| F70 3-10 walking | stab | 0.664 -> 0.452 | 0.111 -> 0.085 PASS | 3.1 % |
| F53 20-30 selfie | stab | 1.293 -> 0.789 | 0.316 -> 0.178 FAIL | 5.4 % |
| F21 1-7 selfie walking | stab | 2.711 -> 1.383 | 0.963 -> 0.522 FAIL -> r9 | 8 % |
| F08 2-9 fast pan/walk | replace (needs 15 % crop) | - | - | - |
vidstab (1 s smoothing) removes ~30-50 % of shake on handheld selfie walks - not "gimbal smooth". Honest limit.

Look (one preset, hash 8246b74cb5, on all 6 clips): c_look k_look_1..4 PASS - texture ratio 0.89-1.44 (cas + grain raise HF, so
this metric CANNOT see mild plastic skin: rely on the 200 % look), shadow chroma noise not up, edge HF ratio 0.39-0.95, mean dE00
look vs grade 4.0-5.3 (gate 6). k_look_6 FAIL only because of the F53 skin (8.2). k_look_y1 SFace graded->look 0.80-0.99: F57 0.80
with a visibly identical face (look brightens the face; SFace is exposure-sensitive) -> gate set to 0.70 (SFace's own same-person
threshold is 0.363). Retouch-delta jitter 0.46-2.8 on mean 9-13 (no floating seen at 200 %). Visual: face brighter and a
touch smoother, still her; the look is subtle - honestly "a bit more polished", not a different camera. Background blur: matte
F86 clean (edge_flicker 0.029, my 200 % look: hair fine) -> usable; F57 automated edge_ok TRUE (0.030) but my look found the
handheld mic half-blurred -> no blur there: the manual look is required, the number alone is not enough.
c_flicker: on the old v28_FINAL_v20 (12 min) the first version flagged 23 tile blinks - all hands entering frame / dissolves;
after adding the "returns to the same picture" verification: 4 left, of which t=471.2 is a real 1-frame foreign-shot flash and
t=730.3 a real colour jump in the ending (both visible in strips), 643.7 unclear. On F53 look render: PASS.
c_quality: k_quality_0 FAIL (F21, F53, F08 - correct), k_quality_2 FAIL F13 (3.46 % highlight clip in the window behind her), finger/
flare/camera-adjust heuristics found nothing (no known positives in the set - their recall is UNTESTED).

Bugs found and fixed during the test (so the assembler knows): look graph with looping still-image masks runs PAST the clip end
(F53: 339 frames for 300) -> always cap output with -t / -frames:v per clip; -ss seeking on look renders landed on other frames ->
stills/critics pick frames by index; HLG sources must be tone-mapped before anything (proxies F84-F88 are 8-bit HLG-tagged:
any pixel analysis on them is washed out).

NOT covered / weak: under-eye, shine, stray hair and figure retouch (not automated - manual or a future tool); retouch region is a
static per-clip box (fast movers can leave it); face light is a static ellipse; vidstab is weak on selfie walks; texture metric is
grain-sensitive (pre-smoothed sigma 1 since 2026-11-22); manual items (k_look_5, k_look_y0, k_quality_6) were NOT recorded - they
must be done by a separate critic agent; nothing was tested on vertical (rotated) clips or on a real EDL clip id.

## e2e fix round 2026-11-22 (B34, B35, C027 shadows, visible look)
- **Look v2 = this video's grade** (`look_style.py --project P [--force] [--strength 1.0]`): family chosen from profile `d_look`
  words + style pack palette (shadow hue toward the accent, highlight hue = tint_hue), baked into `look/look_grade.cube` (33^3)
  and applied with `lut3d` inside every clip's look graph. Skin protected (Lab hue 25-75: <= 25 % of vibrance/tint, 40 % of
  tone), shadows protected (no vibrance below L 22, no tint at black). look.py builds the preset on first use. Run look.py on
  EVERY clip (faceless too) - otherwise the grade jumps at cuts. Sakura: family travel_warm (vibrance 0.32, contrast 0.13,
  split 3.5/3.0), low-pass dE00 graded->look 1.9-3.3, skin dE00 2-4.
- **C027 shadow chroma fix**: cas sharpening now luma only (`planes=1`) + chroma-only hqdn3d; grade adds no chroma in shadows.
- Retouch bilateral at half size (`retouch_scale` 0.5): look render 2.3 -> 4.6 fps on C027 4K (faceless 9 fps).
- **B35**: every per-clip critic stores `rows` + `coverage`; `--clips` runs merge (ebio.merge_rows) and recompute all checks.
- **B34**: new checks k_ref_34/35 (c_even), k_ref_36/37 (c_skin), k_ref_38/39 + k_look_vis (c_look), k_ref_60/63/64 +
  k_quality_punch (c_quality). Camera kind per raw: `ebc.camera()` (exiftool, cache 50_build/cache/colorist/cameras.json).

## Round 2 (2026-11-22)
- look_style.py skin protection: vibrance/tint protection 0.92 (was 0.75), skin keeps 85 % of its lightness under the S-curve (was 60 %); face_light_gain 0.0 (0.05 alone moved skin ~2 dE00). Rebuild with --force changes every clip.
- critic k_look_2: FAIL only if shadow chroma noise rises relative (x1.1 + 0.05) AND above an absolute floor 0.5 (8-bit units).
- critic k_look_y0: the retouch-float (delta jitter) test applies only to clips with retouch on (without retouch the jitter is grain).
