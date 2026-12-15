---
name: eb-child-guard
description: Hard-stop critic c_child of DUCK's editor brain ("Сторож дітей", tool t_child "Пошук дітей у кадрах") - finds every child or child-like figure in raw clips, a rendered final, or inserts (stock / archive / AI), so the shot is DROPPED (blur never counts). Two layers - local detector tuned for recall (YOLO11m person + CLIP ViT-B/16 body age + YuNet/SigLIP2 face age + low-figure cue) and a mandatory agent look at contact sheets. Triggers - "сторож дітей", "перевір на дітей", "діти в кадрі", "child check", "c_child", after the analyst, before the EDL lock, on every final render, on every insert.
---

# eb-child-guard  (critic c_child, HARD STOP)

## Purpose
DUCK's permanent rule r1 / lesson l_kids: no shot with a child or a child-like figure is ever used - not close, not far in
the background, not a low silhouette on a square, not on a poster, stock clip or AI picture. The shot is dropped; blurring
the child does NOT count. The previous Sakura edit (v28_FINAL_v20) shipped with children in the plane-cabin shots
(~46.6-51.0 s, ~110.8-123.8 s) - all of them under face blur, so face-only checks would have missed them.
No detector is reliable alone, so the skill has two layers:
1. `child_scan.py` - automatic CANDIDATE finder, tuned for recall (missing a child is the failure; false alarms are cheap).
2. The agent's own eyes on every candidate sheet (and, for a final, on the whole video at 1 fps). Any "maybe" = child.

## Reads
- raw mode: `10_analysis/sources.json` (`files[].id`, `files[].proxy` or `50_build/cache/proxy/F##.mp4`, fallback `files[].path`)
- final mode: the rendered video (`50_build/FINAL.mp4` or any path)
- inserts mode: `30_elements/inserts/*` (or any files/folders), images and clips

## Writes (only these)
- `40_checks/c_child/<mode>/candidates.json`, `review.json`, `sheets/*.jpg` (work folder of this critic)
- via `ebio.Project.check` (CONTRACTS v2 names): raw -> `40_checks/c_child__shots.json`, final -> `40_checks/c_child__final.json`,
  inserts -> `40_checks/c_child__inserts.json`. Raw also writes the legacy copy `40_checks/c_child_raw.json` (same content).
  Raw reports carry `flagged_files` [{f, drop, spans[{s,e,kind,verdict,cand,note}]}] + `clean_files`: the analyst sets
  `shots[].child/child_like` and `usable:false, drop_reason:"child"` from it; the cutter never uses a flagged file/span.
- unreviewed candidates => checks get `pending:true` => verdict PENDING (never PASS).

## Steps
0. `eb critic c_child` - the 5 checks k_child_0..4 below must all appear in the output file (child_verdict.py does that).
1. Layer 1 - run the scanner (Commands). Sampling: regular grid (raw 3 fps, final 5 fps, never < 2) PLUS every frame in a
   +-2..3 frame window around each detected cut, so 1-frame flashes at cuts are seen.
   Raw clips skip the cut windows (single takes). Per sample: YOLO person boxes at conf >= 0.08, imgsz 1280 -> each box:
   CLIP p(child) on the padded crop (>= 0.45; boxes taller than half the frame need >= 0.70 or a child face), low-figure
   ratio <= 0.62 vs neighbours on the same floor line (+ CLIP >= 0.5), SigLIP2 age on YuNet faces (>= 0.5). Whole-frame tile
   CLIP is computed and logged but OFF by default (it was noise, see Tested on). Inference is stored per sample in
   `samples.jsonl` (resumable per file); thresholds are applied afterwards (`--build-only` re-flags in ~2 min, no models).
   Flagged samples within 4 s in the same shot = one candidate CC###. Sheet tile = best frame with numbered red boxes +
   a 2x4 gallery of the most suspicious crops spread over the whole candidate (time + score under each crop).
2. Layer 2 - MANDATORY agent look (the scanner never says PASS on its own):
   - Open EVERY `sheets/cand_##.jpg` with the Read tool (read candidates.json first: it maps CC ids to sheets/timecodes).
   - For each CC id write into `review.json` -> `candidates.CC###` = `{"verdict":"child|maybe|no","kind":"close|far|low|photo","note":"what you see"}`.
   - What counts as child (verdict `child` or `maybe`): a child close to camera; a child far in the background, even a
     few pixels tall; a baby carried by an adult; a low/short figure whose proportions (big head, short legs, standing
     next to adult hip height) could be a child; a child on a poster, billboard, photo, screen, stock or AI image; a
     blurred face on a small body (the earlier edit blurred kids - blur means someone already saw a child there).
   - `no` only if you can clearly name what it is: adult (adult face/proportions visible), statue, mannequin, bag, seat back, sign.
     If the crop is too small to tell: `child_zoom.py --work <w> --project <p> --cand CC### [--t sec]` crops every gallery
     box from the RAW 4K clip (raw mode) with context -> `<w>/zoom/CC###.jpg`, open it with Read. Still unsure -> `maybe`.
   - Seen in practice (Sakura raw): CLIP flags back-of-head adults, hands, statues, fish, fridge reflections, T-shirt prints
     - those are `no`. Prams, girls who could be 12-15, a short figure the old edit had blurred - those are `maybe`.
   - Final mode, k_child_4 (second full pass, lesson x_4 "1 frame per second misses errors"): open EVERY
     `sheets/overview_FINAL_##.jpg` (1 frame / s, 30 s per sheet), independent of the detector. List every sheet you opened
     in `review.json.full_pass.sheets_seen`, any child in `full_pass.found` as `{"t":seconds,"note":"..."}`, set `done:true`.
     Doubtful spans from it: re-run the scanner with `--range s e --every-frame` and review those candidates too.
3. `child_verdict.py` -> the critic file. Unfilled verdict = child. Verdict FAIL => report the items; the CUTTER drops the
   shot (rule r1, eb-cutter / r1 "робить: Різальник"), never blur. After the new render, run final mode again (full).

## Checks written (ids from `eb critic c_child`)
| id | label | how |
|---|---|---|
| k_child_0 | Child close up | agent kind `close` (default from boxes >= 25 % of frame height) |
| k_child_1 | Child far in the background (DUCK: child silhouette on the square, kids in the plane) | agent kind `far` (boxes < 25 %, face-only hits) |
| k_child_2 | Low figure that could be a child | agent kind `low` (low_ratio <= 0.62 vs neighbours + CLIP >= 0.5) |
| k_child_3 | Child on an archive photo or stock | inserts mode (all candidates are kind photo) + any candidate the agent marks `photo` |
| k_child_4 | Second full pass of the whole final | manual: agent opens every overview sheet; FAIL until `full_pass.done` with all sheets listed |

## Commands
```
PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-child-guard/scripts; P=<project>
# A raw shots (all, or --ids F01,F07)
nice -n 10 $PY $S/child_scan.py raw --project $P
# B final / any render (adds the 1-fps overview sheets)
nice -n 10 $PY $S/child_scan.py final --project $P --video $P/50_build/FINAL.mp4
nice -n 10 $PY $S/child_scan.py final --video any.mp4 --out /Volumes/CLAUDE/3_Work/scratch/eb-child-guard/x [--range 40 60] [--every-frame]
# C inserts (images + clips)
nice -n 10 $PY $S/child_scan.py inserts --project $P [--inputs dir_or_files ...]
# re-flag / redraw sheets without inference (after a threshold change), zoom, calibrate
$PY $S/child_scan.py raw --project $P --build-only [--thr body=0.5]
$PY $S/child_zoom.py --work $P/40_checks/c_child/raw --project $P --cand CC062 --t 41
$PY $S/child_calibrate.py --work <workdir> --gt 46.6-51.0 110.8-123.8 --grid body=0.45,0.6
# after the agent filled review.json
$PY $S/child_verdict.py --work $P/40_checks/c_child/raw --project $P        # -> c_child__shots.json + c_child_raw.json
$PY $S/child_verdict.py --work $P/40_checks/c_child/final --project $P      # -> c_child__final.json
$PY $S/child_verdict.py --work <workdir> --out file.json                    # any video, no project
```
Re-running the scanner keeps verdicts already written in review.json for the same CC ids (ids follow scan order, so
re-review if the candidate list changed). `--dump file.jsonl` writes per-sample max scores (calibration).

## Models (all local; weights cached; `HF_HUB_OFFLINE=1`, `YOLO_OFFLINE=1` set by the script - frames never leave the Mac)
| cue | model | licence | weights |
|---|---|---|---|
| person boxes | Ultralytics YOLO11m (default) / YOLO11x (`--heavy`), COCO class 0; `ultralytics 8.4.216` installed into the engine venv 2026-11-21 (6 new packages, nothing upgraded) | AGPL-3.0 (internal use) | `/Volumes/CLAUDE/2_Apps/_resources/models/yolo/yolo11m.pt`, `yolo11x.pt` |
| body age | OpenAI CLIP ViT-B/16 (default) / ViT-L/14 (`--heavy`) zero-shot, 8 child vs 6 adult prompts | MIT | `/Volumes/CLAUDE/2_Apps/_resources/hf-cache/hub/models--openai--clip-vit-base-patch16`, `...clip-vit-large-patch14` |
| faces | OpenCV YuNet 2023mar (`cv2.FaceDetectorYN`) | MIT | `/Volumes/CLAUDE/2_Apps/_resources/models/face/face_detection_yunet_2023mar.onnx` |
| face age | prithivMLmods/Age-Classification-SigLIP2 (Child 0-12, Teen 13-20, ...) | Apache-2.0 | `.../hf-cache/hub/models--prithivMLmods--Age-Classification-SigLIP2` |
Default = light set: peak 1.4 GB RAM, ~2 samples/s on the M4 next to other jobs. The heavy set thrashed the 16 GB Mac
while other agents ran (7.6 GB, swap full) - use it only on a quiet machine. insightface was NOT used (its age model is non-commercial and needs a compile); mediapipe's short-range face model misses small faces.

## Maker != critic + re-scan by content (2026-11-22)
review.json must carry `"author": {"agent": "<name>", "role": "independent"}`; child_verdict.py (final/inserts) leaves every
check PENDING when the author is missing or matches a maker (eb-screen-critics fresh_packet.author_is_maker). scanned.json
signature = size:mtime:sha1_16 of the file, so a changed FINAL is always re-scanned (B36 verified 2026-11-22: the
signature change forced a full re-scan). Open: a dedicated full-res crop packet for the independent looker (sheets/ + zoom
are used for now).

## Gate
c_child must be PASS (zero candidates with verdict child/maybe/unreviewed, full pass done) before: EDL lock (raw + inserts)
and before any drop / showing DUCK (final). It is a hard stop: no override, no "blurred is fine".

## Failure handling
- Scanner crash / model missing: fix once; second same failure -> do the manual procedure (1 frame / 0.5 s overview sheets
  with `--fps 2` is still produced by final mode; for raw, extract `fps=2,scale=640:-1` tiles per file) and report (r125).
- Too many candidates to review (> 150): do not raise thresholds silently; review by file (group sheets per F id) and say so.
- A child found in the final => the cutter replaces that clip (one fix = one element), then final mode runs again in full.

## Tested on (2026-11-22, real material; light model set)
**A. Old edit `SAKURA_Israel_v28_FINAL_v20.mp4` (731 s, final mode, 5 fps + cut frames = 4335 samples, 52 min while other jobs ran).**
Ground truth from my own full pass over all 25 overview sheets + full-size frames: plane kids 46.6-51.0 and 110.8-123.8
(known), PLUS three the task did not list: 1909 archive photo with a little girl (2:57-3:03), 1930s archive photo with small
figures (3:56-4:02, maybe), night plaza child that the old edit had BLURRED (10:32-10:39). Result at the shipped thresholds:
span recall 5/5, shot recall 9/9 real shots (calibrate reports 9/10: the 10th is a 1-frame transition shot at 636.03);
box level: plane kids CLIP 0.74-0.99, 1909 girl 0.56-0.63, blurred plaza child only ~0.50 (that is why body = 0.45).
False alarms: 99 of 108 candidates are not children = **8.1 false candidates per minute** (crowded travel vlog; small
distant people score ~0.5 no matter the age). 27 candidate sheets + 25 overview sheets to read. Verdict file (test only):
`/Volumes/CLAUDE/3_Work/scratch/eb-child-guard/v20/c_child__final_TEST.json` (FAIL, all 5 checks). The v20 candidate
verdicts were filled from the full-pass ground truth, not sheet by sheet.
Old v22 scan artefacts were used as reference only.
**B. All 88 Sakura raw proxies (1859 s, raw mode, 3 fps = 5616 samples, 66 min).** 122 candidates / 31 sheets, every one
looked at by eye, 16 doubtful ones zoomed from the 4K raw. 8 child + 7 maybe = 15 files flagged; 107 false candidates =
**3.5 false candidates per minute**. Written: `40_checks/c_child__shots.json` + `c_child_raw.json` (FAIL).
Raw miss check: the v20 night-plaza WIDE shot is not among the 88 raw files (thumbnail search found no match), so raw recall
on it could not be tested; its selfie part (F78) was caught.
**Failed / not covered:** whole-frame tile cue = noise (child shots scored lower than non-child; 0.95 on a stone wall),
switched off. CLIP cannot tell age on small or blurred figures - layer 1 there just flags most small people, so the agent
look is what really decides. Face-age model fired 0.97 on Sakura herself (adult) - faces alone never clear a candidate.
Heavy set (yolo11x + CLIP-L) on v20 40-129 s (495 samples): both plane spans hit, but NOT better - small-box CLIP median
child 0.54 vs non-child 0.59 (light: 0.57 vs 0.49), 4.7 vs 4.0 false candidates/min, ~3 s/sample vs ~0.5. Keep light.
Inserts mode was smoke-tested on 4 archive cards cut from v20 (1909 girl, 1930s, 1931, 1906): all 4 flagged; no real
project inserts exist yet. A child hidden by a prop/blur for the whole shot cannot be detected.
Thresholds are measured on ONE video + ONE raw set; re-check with `child_calibrate.py` when a new video has known kids.
