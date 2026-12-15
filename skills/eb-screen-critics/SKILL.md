---
name: eb-screen-critics
description: Two editor-brain critics that look at WHERE things are on screen - c_onetext "Один текст" (one subtitle text at a time - ghost/old burned subtitles under new ones, leftover text, subtitles jumping position, a card covering subtitles, OCR'd subtitle vs expected cue) and c_spatial "Просторовий критик" (text/graphics on her face, hand or body, over the object she talks about, cut by the frame edge / outside safe margins, word behind the model unreadable, map labels overlapping, graphics on subtitles). Local Apple Vision OCR + face/body/hand/saliency/person-matte. Also a free-zone finder for the motion designer BEFORE rendering. Triggers - "один текст", "подвійні субтитри", "старі субтитри", "залишки тексту", "текст на лиці", "графіка на руці", "обрізано краєм", "safe zone", "просторовий критик", "де вільне місце в кадрі", "c_onetext", "c_spatial", after subs/gfx are burned in and on every final render.
---

# eb-screen-critics  (critics c_onetext + c_spatial, tool t_ocr, gaps gap_13 / gap_14)

## Purpose
DUCK found these by eye in earlier Sakura edits: new subtitles over leftover old burned ones (v28 2:13-2:18), a card over
the subtitles, a label on her face/hair (note 2), a sticker on her hand (32), a card covering the dish (33), titles cut at
the bottom, GORGEOUS hidden behind her (37), map labels overlapping (14). Lesson x_4: 1 fps sampling misses ghosts, so the
scan takes >= 2 fps + the frame 0.2 s after every cut. Maker != critic: this skill only reports; graphics move (r19/r20/r21),
subtitles stay (r21, r64).

## Reads
- the render: `50_build/FINAL.mp4` (else `50_build/proxy.mp4`, or `--video`). Any plain video path also works (no project).
- `50_build/timeline.json` -> `cuts` (sampling) and `words` (cue times). Without it cuts are auto-detected (ffmpeg scene > 0.3).
- `30_elements/subs/subs.json` (+ timeline words) = expected cues; or `--srt FILE` for old edits. `subs/style.json`
  `position: {y0, y1}` (0..1) if present = the subtitle band; else the band is learned from the video.
- `30_elements/gfx/G##/spec.json` -> planned boxes: `render.json.zone.rect` (eb-motion, 1920x1080 px) > `pos.rect` >
  `pos.box` (0..1) > `pos.zone` (3x3 grid inside title-safe); time = anchor word + offset, `dur`; `layer`, `text`.

## Writes (only these)
- `40_checks/c_onetext__final.json`, `40_checks/c_spatial__final.json` (CONTRACTS v2 names; check/1 via `ebio.Project.check`; items carry `severity` fail|warn,
  `tc`, `tl`, `tl_end`, `problem`, `rule`, `evidence`).
- evidence crops: `40_checks/evidence_c_onetext/*.jpg`, `40_checks/evidence_c_spatial/*.jpg` (boxes drawn: red = offending
  text, yellow = face/hand/object, blue = subtitle band, magenta = card/behind text; `gfx_T###_*.jpg` = every graphic at mid-life).
- cache: `50_build/cache/eb-screen-critics/scan_*.jsonl` (per-frame detections, reused on re-runs) + `masks/`.
- `zones` writes only to `--save` (json + jpg picture).

## Layer truth (2026-11-22, replaces OCR guessing when the project has rendered layers)
`scripts/layers.py`: subtitle cues = subs/render.json frames + subs.mov alpha rect; graphics = timeline.layers.placed x
gfx/G##/render.mov alpha (mask every 6 frames, bbox per frame, full-res bbox confirms edge/safe findings). A layer whose
hash differs from the one in timeline.json (changed after the assembly) is NOT used and is reported as "STALE FINAL";
then subtitle rects come from OCR of the FINAL. OCR rows are re-labelled (sub / gfx G## / in-scene). Checks then:
k_onetext_x0 = graphic ink on a shown cue rect; k_ref_29 = graphic ink in the style band while a cue is shown;
k_onetext_one_gfx = two graphics visible at once; k_spatial_0/1 = ink share of real face/hand boxes on FINAL frames
(scan 2 fps + 4 fps over every graphic); k_spatial_3 on the alpha box in the hold; k_ref_49 (side/face/body), k_ref_50/51
NA unless PiP/inserts exist. `"subs_moved": true` in a gfx spec/render exempts it from band checks. `--no-layers` = old mode.
Evidence crops of an older render / unused crops are moved to /Volumes/CLAUDE/3_Work/_to_delete/eb-screen-critics/.
Reports carry `checked_sha1_16` (full file sha1).
Maker != critic: `scripts/fresh_packet.py build|verify|density|makers` - packet (contact 1 fps, seam triplets, rules,
genre numbers, density) + look_request.md for an INDEPENDENT agent; `verify` refuses a review whose author is a maker.

## Steps
1. `eb critic c_onetext` and `eb critic c_spatial` - checks k_onetext_0,1,2,x0 and k_spatial_0..7 must all be in the output
   (labels are taken from the brain at run time). Extra check `k_onetext_cue` = OCR text vs expected cue.
2. Run (Commands). Scan: Vision OCR (accurate, full 1080p) + faces/people/hands/salient objects (960 px) per sampled frame.
3. Text objects: OCR lines (conf >= 0.5) are tracked over time (IoU / same text); the subtitle band = where centred,
   subtitle-sized Latin lines sit most often. Classes: `sub` (centred in band), `subish` (subtitle-like line elsewhere, >= 1 s,
   not part of a >= 3-line list), `gfx` (steady overlay text, median move < 0.6 % W, conf >= 0.9), `scene` (moves with camera).
4. c_onetext: overlapping subtitle lines / > 2 lines; garbled subtitle (macOS spell checker) = text over text; subtitle-like
   line outside the band; subtitle off band centre (> 0.6 line height) or not centred (warn); graphic text inside the band;
   with cues: missing cue (after a second OCR on the band crop), text without a cue, neighbour cue (timing), wrong words,
   garbage = ghost. Single-sample cue findings are `warn` (OCR miss or < 0.5 s drift) - look at the crop.
5. c_spatial: face covered >= 5 % by any text (FAIL); hand box covered > 20 % by a graphic (FAIL); graphic > 50 % on her
   person matte (warn); salient object (not a person, < 45 % frame, not the card itself) covered > 30 % (warn); text touching
   the edge >= 0.9 s and >= 30 % of its life (FAIL, slide-ins ignored); outside action-safe 3.5 % (FAIL) / title-safe 5 %
   (warn); behind-model word = matte under the box and its reading broken where another reading is clean (FAIL k5, MANUAL
   matte look k4); two graphic lines colliding on the same row for >= 0.5 s (FAIL k6); k7 = c_onetext k_onetext_x0.
6. MANUAL (agent, mandatory before PASS is believed): open every crop listed in FAIL/warn items and every `gfx_T###` frame:
   - k_spatial_2: at each gfx frame, is the dish/object she is naming fully visible? (proxy check is weak.)
   - k_spatial_4: behind_* crops at 200 %: halo/fringe on hair, text showing through her, flicker - extract 3 neighbour
     frames `ffmpeg -ss t-0.033 -i V -frames:v 3`.
   - mark each finding real / false in your report; false = in-scene text (signs, T-shirt prints, packaging) or OCR noise.
7. Fix routing: graphics -> eb-motion (r19 move to free side, r20 next shot/full screen, r21 graphics move, subs stay);
   subtitle text/timing -> subber; ghosts/leftovers -> assembler (rebuild from pieces, never patch the final - x_0).

## Commands
```
PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-screen-critics/scripts
nice -n 10 $PY $S/screen_critics.py run <project>                      # both critics on 50_build/FINAL.mp4
nice -n 10 $PY $S/screen_critics.py run <video.mp4> --out <dir> [--srt cues.srt] [--start S --end E] [--only onetext|spatial]
nice -n 10 $PY $S/screen_critics.py zones <project> --clip F12 --start 2 --end 5 --save /path/zones_F12.json   # raw clip (uses proxy)
nice -n 10 $PY $S/screen_critics.py zones <video> --start S --end E [--band 0.87,0.96] --save z.json
$PY $S/scan.py <video> --cache DIR [--fps 2] [--cuts auto|none|timeline.json]   # detections only
```
`zones` output: up to 6 free boxes (0..1 of the clip frame + 1080p px, zone name, share on person/object) after removing
faces (+25 % pad), hands, existing text, subtitle band, outside title-safe; people/salient objects are soft cost; the jpg
shows blocked cells dark red and free boxes green. Boxes are in the CLIP frame - map through any crop/reframe.
Workers: default 3 (each Vision process warms up ~12-20 s). Needs `pyobjc-framework-Vision` (installed into the engine venv
2026-11-21 with `uv pip install --python ~/Apps/_venvs/engine/bin/python pyobjc-framework-Vision`).

## Thresholds (where the numbers come from)
- title-safe 5 % / action-safe 3.5 %: EBU R95 (16:9). Tolerance 10 / 5 px for OCR box padding (measured: the v20 history
  cards sit at exactly 96 px = 5 % and were flagged without it).
- OCR conf 0.5: Vision gives 1.0 to burned text and 0.3-0.5 to texture noise on Sakura v20.
- face 5 %, hand 20 %, body 50 %, object 30 %, edge 3 px, cue ratio 0.85, label collision 40 % row overlap: first values,
  set so every DUCK-confirmed defect on v20 fires and the reviewed false positives do not; calibrate on the next video.

## Gate
Both critics PASS (warns allowed but every warn crop looked at) before eb-acceptance; c_onetext is a final-gate critic
(eb-conductor). A scan with > 5 % planned frames missing aborts with no verdict (a critic without frames must not PASS).

## Failure handling
Same check fails twice on the same element -> change method (r125): e.g. OCR on the band crop at 2x, or a denser scan
(`--fps 5`) over the span; third failure -> remove the element and report. Two identical tool failures -> stop and ask (x_8).

## Shared code (CONTRACTS v2)
`scripts/vision.py` is the ORIGIN of the shared Apple Vision helper; a copy lives at `~/Editor/tools/ebvision.py` and the other
skills (eb-cutter, eb-cut-critics, eb-gfx-critics; eb-motion, eb-privacy, eb-vfx should follow) import that copy. Change the API
here and in ebvision.py together. The free-zone helper `screen_critics.py zones` is the canonical one (eb-motion's zones.py is
a duplicate to retire). Re-run 2026-11-22 after the rename on a copy of proj_test: c_onetext FAIL (k_onetext_0) and c_spatial
FAIL (k_spatial_0) - same verdicts as before, files now `*__final.json`.

## Tested on (2026-11-21/22, Mac mini M4, machine shared with other agents, load avg 6-13)
- `SAKURA_Israel_v28_FINAL_v20.mp4` (12:11, 1080p30) with `--srt audit_v20/v20.srt`: 1573 frames (2 fps + 115 auto cuts).
  Scan 200 s (16 s per video minute); whole run 453 s first time = 37 s/min; re-run on cached scan + cached mattes 120 s
  (10 s/min; evidence frame grabs dominate). Final verdicts: c_onetext FAIL (4 ghost items, 3 real), c_spatial FAIL. Steady Vision cost 0.18 s/frame (OCR + 4 detectors) in one warm process.
- Known defect FOUND: ghost subtitles 2:15.5-2:17.5 ("Riahtgnowvouu can see", "todetheuwvith me.") and a second ghost at
  2:21-2:22 ("At Ukraine we..." under "we have a basic breakfast") - both real (crops checked).
- Other real finds: STREETS title over her face 0:38.9-0:40.5; SAKURA over her hand 0:02.5; GORGEOUS clipped by her head
  10:41.5 (DUCK note 37; k5 FAIL, read 'GORGFOUS' with 38 % of the box under her matte); #3/#2 counters at x~70 px outside action-safe 9:25-9:39; history cards at the 5 % line (warn only).
- False positives seen and fixed: Hebrew signs read as subtitles, packaging/shirt text as second band, paragraph lines as
  "overlapping labels", the card itself as "salient object", text IN FRONT of her as "behind the model". Still false after
  fixes: in-scene text on a static shot classed as graphic (DION shirt print 8:41 body warn, street sign 4:57 action-safe,
  plywood print 0:37.7), karaoke-highlighted "I" read as "k" (9:54.5), single-sample cue timing warns vs an SRT that is not
  frame-exact (9:30, 11:04-11:25).
- Pseudo-project (`/Volumes/CLAUDE/3_Work/scratch/eb-screen-critics/proj_test`: 30 s excerpt, subs.json + timeline.json from
  the SRT, a planned G01 rect over her face): ghosts found via subs.json, planned box over face FAIL - code path for project
  files works. `zones` tested on raw clip F12 (proxy): blocks face, hands, FIRE sign, frees upper corners.
- NOT covered: stickers/graphics without text are invisible to OCR (only planned spec boxes cover them); thin or stylised
  fonts and Hebrew/Cyrillic are not compared; matte cleanliness (k4) and object-of-talk (k2) are manual; frames between
  samples (0.5 s) are not seen except after cuts; vertical/reframed clips: zones are in clip coordinates.
