---
name: eb-gfx-critics
description: Graphics critics of DUCK's OFTV editor brain, gap "критики графіки (стиль, рух, акценти)" - c_stylec "Критик стилю" (one style per video, one device per purpose, no filled plates, text without mistakes, line breaks by meaning, facts with 2 sources, no editor-side comments, fonts/palette from the style pack, accent from the footage, readable at 480p / WCAG contrast), c_motion "Критик руху" (flicker, jerk/pop/tremble, too long, on time, cards land in 8-10 frames with motion blur, counters roll, reading speed), c_accent "Критик акцентів" (teaser, greeting with OFTV, fan thanks hearts around her never on her face, final with OnlyFans accented), c_fresh "Свіже око" (pace from frames, static stretches, first 30 s, graphics density 2-4/min evenly, contact sheets + questionnaire for a looking agent; per-graphic "template / stuck on top / Durniev bar" verdicts) and c_cover "Критик обкладинки". Decides whether graphics look "$500, not $20". Triggers - "критик графіки", "перевір графіку", "графіка дешева?", "шаблонно?", "наліплено зверху", "стиль графіки", "рух графіки", "акценти", "сердечка", "свіже око", "перевір обкладинку", "c_stylec", "c_motion", "c_accent", "c_fresh", "c_cover", after eb-motion renders and on every final.
---

# eb-gfx-critics - is the graphics work "$500, not $20"?

## Purpose
DUCK: cheap = not modern / not in trend, template presets, graphics stuck ON TOP instead of living in the space of the shot,
torn sound, mismatched colour, shake. Expensive = graphics in the shot's space, sound design, rhythm, one thought-through
style (law l_expensive); graphics are DUCK's signature, film level (l_signature, reference: Durniev). Fixed rules checked
here: no filled plates (G6), one kind of graphic per purpose and one style per video (G1, k_stylec_0/1), text without
mistakes, no editor-side jokes (only her inner voice, labels on objects, light flirt), 2-4 graphics per minute evenly
spread, hearts around her and never on her face, mandatory beats (teaser, greeting with OFTV, fan thanks, final with
OnlyFans) visibly accented, first 30 s impress AND hook.
**Maker != critic.** The automatic half measures; the judgement half is done by a LOOKING agent that did not make the
graphics, from fixed evidence images and a fixed questionnaire. A graphic that is "template" or "stuck on top" FAILS and
goes back to eb-motion with one concrete fix (r125: third attempt by another approach, then remove).
Spatial / OCR placement checks (text on face, hand, subtitle band, safe areas, ghosts) are NOT duplicated: they belong to
eb-screen-critics (c_spatial, c_onetext) - run it on the final; matte quality of in-frame VFX belongs to eb-vfx (c_vfx).

## Round 3 decisions (2026-11-22, maker vs critic disputes settled by the orchestrator)
- **k_motion_1 tremble = residual RELATIVE TO THE PLATE** (`measure.relative_tremble`): 4K crops, phase correlation of the raw
  plate at the track point vs the graphic's alpha, residual detrended over 15 frames; RMS <= 0.5 px @4K (warn 0.35); a tracked
  graphic sliding > 8 px over the hold = warn. Absolute jitter only when no plate.
- **k_stylec_1 palette**: a cluster matches a pack colour by dE00 <= 10 OR hue within 8 deg (chroma within 45 %) OR both neutral -
  plate match may move luminance / grain / blur freely.
- **OCR for spelling = the graphic's own RGBA** (over grey + over the opposite of its ink), never the composite; 480p check on
  the same layer. Composite is used ONLY for contrast.
- **k_gfx_read contrast** = `eb-motion/scripts/legibility.py` (shared with the maker) on the composite over >= 5 hold frames:
  4.5:1 small, 3:1 display (cap >= 34 px @1080).
- **k_gfx_brand (new, DUCK hard rule)**: FAIL on any @handle (spec text or OCR), a logo/icon field, or a non-text blob beside
  the "OnlyFans" word.
- Darkening counts as a box only with a hard edge (hard_edge >= 0.5); a feathered glyph-shaped shade is not a plate.

## Reads
- `30_elements/gfx/G##/spec.json` + `render.mov` (ProRes 4444, straight alpha) + `render.json` (eb-motion: `timing`, `zone`,
  `plate`, `sfx_cues`, `hash`, `size`, `recipe`); `10_analysis/style_pack.json`; `10_analysis/sources.json` (raw plates),
  `words.json` (place/name flags -> names list), `profile.json` (genre), `project.json` (model name).
- When present: `20_plan/story.json` (beat roles), `20_plan/edl.json` + `ebio.timeline()` (anchor times, beat spans, cuts,
  punch-ins), `30_elements/subs/style.json` (subtitle font), `30_elements/music/music.json` beat grids, `50_build/FINAL.mp4`.
- `~/Editor/library/graphics/RECIPES.md` (timings, "cheap if"), templates source (font roles), other projects' style packs
  (`/Volumes/CLAUDE/3_Work/montage/*/10_analysis/style_pack.json`, reuse check), `references/cards/durniev_IvMRX51CTnE.md`.
- For an old final without a project: the eb-screen-critics scan cache (`--scan .../scan_*.jsonl`) gives graphic events.

## Writes (only these)
- `40_checks/c_stylec__gfx.json`, `c_motion__gfx.json`, `c_accent__gfx.json`, `c_fresh__gfx.json` (per-graphic look), `c_fresh__final.json`
  (whole video), `c_cover__cover.json` (CONTRACTS v2 names; a manual check without the looking agent = `pending` -> verdict PENDING) - check/1; every item: `atom` (G##, `style_pack`, `tl`, `cover`), `problem`, `rule`, `fix`,
  `route` (eb-motion | cutter | oftv-cover | subber | conductor), `severity` fail|warn|doubt, `attempt` (r125).
- Evidence: `40_checks/gfx_measure/G##.json`, `40_checks/gfx_look/` (G##_in/hold/out.jpg at full render size over the REAL
  raw plate, G##_strip.jpg, G##_edge200.png, G##_480p.png, family.jpg, **look.json**), `40_checks/fresh_look/` (sheet_##.jpg,
  first30.jpg, first3.jpg, **fresh_look.json**, cache npz), `40_checks/cover_look/` (cover_full.jpg, cover_320.png,
  cover_matte.jpg, **cover_look.json**). In directory mode everything goes under `--out` (default scratch).

## Steps
1. `eb critic c_stylec`, `eb critic c_motion`, `eb critic c_accent`, `eb critic c_fresh`, `eb critic c_cover`,
   `eb node l_expensive`, `eb node l_signature`, `eb genre <genre>` ("Чим перебиваємо еталони"). Check ids are read from
   brain.json at run time (`common.brain_checks`), so new brain checks show up as missing rows, not silently.
2. `measure.py` - per graphic, every frame at 960x540 + hold frame at 1080p + the real plate (raw, HLG tone-mapped).
3. `strips.py` - evidence images + `look.json` template.
4. **LOOKING agent** (not the maker) fills `look.json` (procedure below).
5. `critics.py` - writes c_motion / c_stylec / c_accent / c_fresh__gfx. Route every `fail` item to `route` for that atom only.
6. Final video: `fresh.py <project>` -> look at the sheets, fill `fresh_look.json`, re-run (cached, seconds).
7. Cover: `cover.py <project> --cover ...` -> look, fill `cover_look.json`, re-run.

## Commands (python = `~/Apps/_venvs/engine/bin/python`, run with `nice -n 10`; ffmpeg inside uses `-threads 4`)
```
S=~/.claude/skills/eb-gfx-critics/scripts; PY=~/Apps/_venvs/engine/bin/python
nice -n 10 $PY $S/measure.py <project>           # or: --renders DIR --specs DIR --style pack.json --project P --out DIR [--only G01] [--force]
nice -n 10 $PY $S/strips.py  <project>           # same args
nice -n 10 $PY $S/critics.py <project> [--critic c_motion|c_stylec|c_accent|c_fresh_gfx]
nice -n 10 $PY $S/fresh.py   <project>           # or: --video FINAL.mp4 --out DIR [--scan scan.jsonl] [--genre g_travel] [--no-sheets]
nice -n 10 $PY $S/cover.py   <project> --cover 30_elements/cover/cover_A.jpg   # or: --cover F.jpg --out DIR --theme "words" [--source-frame f.jpg]
```
Speed (Mac mini M4, light load): measure 10-65 s per 4K60 graphic (most of it is the plate decode + Vision), strips ~11 s per
graphic, critics < 10 s, fresh 6.5 min first run on a 12-min 1080p final (scene detection + 420 sheet grabs) then ~20 s
from cache, cover 1.5 min (Vision accurate person matte).

## What is measured (automatic) and where the numbers come from
| check | measure | threshold / source |
|---|---|---|
| k_motion_0 flicker | alpha-mass + luma residual vs 7-frame median in the hold; single-frame dropouts | dropout = frame < 0.8x / > 1.25x both neighbours; >= 3 alternating frames > 4 % = FAIL (first value; 0 on all 9 test renders) |
| k_motion_1 jerk / pop / tremble | entry pop ratio, travel, scale, fade frames; velocity reversals; hold tremble = phase-correlation shift vs 9-frame smooth on STEADY frames (no mass change +-3 f, no settle move > 2 px/f +-12 f) | hard pop (>= 50 % in 1 frame, no travel/scale/fade) = FAIL (RECIPES 2 "cheap if hard cut in"); tremble step > 1.0 px @1080p = FAIL (half of eb-vfx's 2 px tracked limit: an untracked overlay has no excuse), > 0.5 warn |
| k_motion_2 too long | visible seconds vs the longest span of this device in the references | RECIPES "Timing" per recipe (SPAN_MAX in critics.py, +10 %) |
| k_motion_3 on time | start vs anchor word on the timeline | within 1.0 s (same as eb-vfx k_vfx_3); NA until timeline exists |
| k_ref_47 cards | entry seconds; motion blur = alpha edge sharpness at the fastest entry frame / hold sharpness when expected blur (speed x shutter/360) >= 3 px | cards 0.25-0.45 s (Durniev 8-10 frames @25-30 fps); sharpness ratio > 0.8 = no blur; punch-in exit check with timeline |
| k_ref_48 counters | data.from present; changing frames inside the mech_roll cue window | >= 6 frames and >= 60 % of the window |
| k_gfx_read (c_motion) | characters / readable seconds | 17 cps (Netflix Timed Text Style Guide: 20 adult max, 17 children; graphics compete with subs + picture) |
| k_stylec_0 | purposes of recipes (PURPOSE map) | > 1 device per purpose = FAIL (DUCK: two kinds on SHABBAT) |
| k_stylec_1 | k-means (Lab) of flat opaque pixels at the hold frame vs pack colours; spec overrides; look "consistent" | off-palette cluster >= 3 % and > 10 dE00 = FAIL (doubt on photo recipes) |
| k_stylec_2 / k_ref_45 | alpha cover of each OCR text box (> 0.6 alpha) + fill texture; semi-transparent darkening shape | cover >= 0.85 on a flat fill = plate FAIL (glyph-only text measured 0.15-0.55 on 9 renders); darkening fill >= 0.6 and alpha >= 0.3 = box |
| k_stylec_3 | macOS spell checker + names.txt + project place/name words; OCR words vs spec; spec numbers must OCR intact (digit hidden by her = FAIL); line break splitting a multi-word name; line ending with a function word (warn); facts: 2 independent domains; numbers need facts[] or data.source | r49, r88, x_12 |
| k_stylec_y0 / k_ref_44 | pack has palette_source, not the same name/palette/2+ fonts as another video's pack (packs of the same footage are skipped) | r91 |
| k_stylec_y1 | 3rd-person text about her ("she/her") = narrator; react/joke/aside keys or "!" lines without a voice marker and not 1st person | RECIPES conflicts table (narrator captions dropped) |
| k_ref_43 | font roles per template source; literal .ttf in templates; subtitle font = pack subs font | <= 3 families, title one family |
| k_ref_46 | LCh hue of pack accent vs the sampled footage colour | <= 15 deg |
| k_gfx_read (c_stylec) | WCAG contrast of each graphic text line over the real plate; OCR at 854x480 vs full | 3:1 (WCAG 2.x AA large text); 480p keeps < 70 % of words = FAIL |
| k_accent_2 hearts | heart alpha inside padded face boxes (Vision on the plate, 10 frames); share inside 1.6x her body width; count | any face cover > 0.5 % = FAIL; < 50 % around her = FAIL; < 12 hearts warn (Durniev burst 12-20) |
| k_accent_3 final | OnlyFans in text, name/handle, banned retention words, plate luma (not black), contrast of the OnlyFans line | rs4, r66, r75, conflicts table |
| k_accent_0/1, k_ref_15/17 | beats from story.json, spans from EDL/timeline, teaser shots 7-15 x 0.5-1 s | rs8 / k_ref_15 / rs15 |
| k_ref_0 static | same-framing runs: frame (64x36 grey, brightness-normalised, 2 fps) vs the run's first frame, broken by cuts | > 20 s FAIL (brain), > 12 s warn (dials.json global max_static_talk_s); run threshold 20 from v20 1-s diffs p10 6.2 / p50 18.2 |
| k_ref_1/3/4/5 pace | cuts = ffmpeg scene > 0.3 + timeline cuts | brain values; k_ref_5 "flat" = 3 minutes within +-15 % (first value, no reference number exists) |
| k_gfx_density / k_ref_7 | gfx anchors on the timeline (or scan-cache overlay text events) per 60 s / 180 s window | DUCK 2-4/min; 0 in a 60-s window = FAIL; > 6 = cluster FAIL (MrBeast turning-point peak 4-6, RECIPES G2) |
| c_cover | size; OCR full vs 320 px (fuzzy); WCAG; text vs her Vision matte (behind / in front / beside); C2PA / generator markers; face size + sharpness | 1920x1080 (OFTV); 3:1; x_12; r118 |
| auto evidence for "stuck on top" (c_fresh__gfx, doubt) | camera motion of the plate under an untracked graphic (phase correlation); grain sigma of plate vs graphic flat fill | camera > 30 px/s; graphic grain < 40 % of plate |

## LOOKING agent procedure (mandatory; a check without it stays NA and the conductor must not pass it)
Per graphic open with the Read tool: `G##_strip.jpg` (in / hold / out over the real plate), `G##_edge200.png` (left plate,
right plate+graphic, 1:1 of 4K = 200 % of 1080p: grain, softness, light, halo), `G##_480p.png`, and `family.jpg` once.
Answer in `look.json -> items.G##.answers` (true/false) + `reasons` (one line each) + `fix` (ONE concrete change for eb-motion):
designed (not template / preset / app lower-third), in_space (depth, shadow direction, light, grain; behind her / on a surface
- or stuck on top), modern, consistent (same family), readable_480p, motion_ok, durniev (would the Durniev reference do it
better - true + HOW). Use the measured evidence in `gfx_measure/G##.json -> plate_fit` (camera px/s, grain) - do not answer
from the spec. Verdict rule: designed=false or in_space=false -> FAIL, back to eb-motion. Increase `attempt` by 1 each time
the same graphic fails the look again; critics.py turns attempt 3 into "another approach" and > 3 into "remove + report".
Whole video (`fresh_look.json`): read every `sheet_##.jpg` (1 frame / 2 s, timecodes burned in), `first30.jpg` (2 fps),
`first3.jpg`; answer as a viewer with timecodes. Cover (`cover_look.json`): cover_full.jpg, cover_320.png (phone grid
size), cover_matte.jpg; compare her face with 3 frames of the video for "real photo".

## Gate
c_stylec, c_motion, c_accent, c_fresh__gfx PASS on all graphics before assembly; c_fresh (whole) + c_spatial/c_onetext
(eb-screen-critics) + c_vfx (eb-vfx, behind_model) on the final; c_cover before oftv-drop-ready. `doubt` items do not
fail a check but must be answered by the looking agent.

## Failure handling
r125 via look.json `attempt`: 2nd failure -> same graphic, the fix given; 3rd -> other recipe / other zone / next shot (r20);
after that the item says REMOVE (route eb-motion+conductor). One fix = one graphic: re-run `measure.py --only G##` and
`strips.py --only G##`. Two identical tool failures -> stop and ask (x_8).

## Tested on (2026-11-22, Mac mini M4)
- **9 final 4K60 test graphics of eb-motion** (`/Volumes/CLAUDE/3_Work/scratch/eb-motion/tests/final/G*`, Sakura style pack),
  real raw plates (F31 F35 F36 F42 F59 F83 bt709; F85 F88 HLG tone-mapped) + OSM map plate for G13. Output:
  `/Volumes/CLAUDE/3_Work/scratch/eb-gfx-critics/test9/40_checks/`. All four critics FAIL; 0 of 9 graphics at the
  $500 / Durniev bar by the looking agent (this session; maker was the eb-motion agent). Automatic findings that are real
  (checked on the frames): "1909" OCRs as "19 9" (her head hides the 0), "THE YEAR TEL / AVIV" splits a name, "WHAT SHE
  ORDERED" = narrator voice, "older than Tel Aviv!" = editor gag, two devices for year facts (G06 vs G11), swing-card lands in
  11 frames @60 (0.18 s, ref 0.27-0.40), route-line 5.2 s vs 3 s refs, OnlyFans line 1.8:1 contrast (least visible line of
  the final card), "TEL AVIV IN" 2.1:1, "thank you" 2.5:1, blue kicker 1.2:1; every untracked graphic sits over a camera moving
  24-51 px/s. No flicker, no tremble, counter rolls over 21 frames, all colours inside the pack.
- False positives found and fixed during the test: tremble on G02/G11 (second card / reaction tag entering inside the hold,
  then the landing overshoot) -> steady-frame filter; Hebrew signs read under a darkening scrim counted as text contrast ->
  only lines matching the spec text; the Sakura test-slice pack flagged as "reused" -> packs of the same footage skipped;
  cover OCR "TELAVIK" vs "TELAVIY" at 320 px counted as lost words -> fuzzy match.
- **c_fresh on the old v20 final** (12:11, with the eb-screen-critics scan): 112 cuts (detector), longest same-framing run 11 s,
  first-30-s longest shot 9.1 s, per-minute cuts [19,5,7,9,9,5,10,8,10,11,9,8,(2)], k_ref_5 flat at minutes 7-11, gfx 4.6/min
  with a 60 s gap 0:40-1:50 and a 10-event cluster 6:20-7:20; looking agent (first30.jpg only) FAILs k_ref_2 / k_fresh_x5 /
  k_fresh_0: 28 s of home talk before the first Israel picture. The first threshold (frame diff 9 between seconds) counted
  1139 "changes" on handheld footage - replaced by the run-start comparison.
- **c_cover on SAKURA_Israel_COVER_final.jpg**: FAIL - k_cover_2 (title beside her, last V grazes her hair = tangent),
  k_cover_4 (Canva travel layout: polaroids + dashed plane); readable at 320 px, on theme, real photo (no C2PA/AI markers).
- NOT covered / limits: k_motion_3, k_accent_0/1, k_ref_15/17 and density on a real timeline never ran (no story/EDL yet -
  code paths written, NA in the test); k_fresh_x3 rhythm needs music beat grids (`tl_beats`, field proposed); font identity
  is from template source, not pixels; spelling is English only (Hebrew/Cyrillic not checked); OCR misses thin outline type
  (the outline "1909" over grey is the exception that worked); the hearts "around her" metric is coarse (body box x1.6);
  plate grain sigma is unreliable on textured walls (G01 flowers 9.6) - evidence only; "designed / modern / Durniev bar" are
  judgement by design and depend on the looking agent's honesty; scan-based density on old finals counts in-scene steady
  text (map labels) as graphics.

## Round 2 (2026-11-22)
- k_motion_1: a graphic NOT tracked (locked to the frame on a static shot) is judged by its own motion in the frame (own_rms_px_4k), not relative to the plate's micro-shake.
- k_gfx_read contrast: measured on the FINAL itself (graded + graphic) when FINAL is newer than the render, with a coded-frame ring (ink core eroded 1 px, ring from 3 px out); else composite over the plate (legibility.py, same as the maker).
- k_ref_17: story beats with recap: true are not sections (no chapter marker needed).
