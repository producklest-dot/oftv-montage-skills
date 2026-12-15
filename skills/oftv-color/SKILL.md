---
name: oftv-color
description: MASTER colour skill for OFTV edits - per-shot colour QC (face-gated skin hue, white-balance cast, highlight clipping, shot-to-shot skin delta E 2000), shot matching to a reference by SKIN baked into a .cube LUT, plus looks via color-grade. Use for any colour work - "колір", "кольорокорекція", "шкіра різна", "підтягни кадри", "баланс білого", "грейд", before delivery. Supersedes ad-hoc ffmpeg-color-grading-chromakey; color-grade stays for creative looks.
---
Talk to DUCK in Ukrainian; notes in English. Python: `~/Apps/_venvs/engine/bin/python` (C=`~/.claude/skills/oftv-color/scripts`). Deps: colour-science, opencv (YuNet face model in `~/Apps/_resources/models/face/`).

## 1. QC (measure first)
`$C/color_check.py video.mp4 --max 24 --json qc.json` - one frame per shot (scene cut >0.3).
Only shots with a dominant face (>=0.8% of frame) get skin/WB gates; graphics, B-roll, crowds are skipped (stylised).
| gate | target |
|---|---|
| skin hue (CIE LCh h°) | 35..70 (natural skin 40-55) |
| WB cast on neutral pixels a*/b* | abs <= 8 (warm b* 5-7 = DUCK house look, ok) |
| highlight clip on person shots | <= 2% |
| skin dE00 vs previous face shot | <= 6 (2 = invisible) |

## 2. Fix a jump: match by skin (DUCK rule color-match-by-skin)
1. Pick the reference = DUCK's reference frame, or the best-lit talking-head shot (skin hue ~45, no cast).
2. `ffmpeg -ss T -i v.mp4 -frames:v 1 src.png` (and ref.png).
3. `$C/color_match.py --src-frame src.png --ref-frame ref.png -o shot.cube [--strength 0.8]`
   Lab mean/std transfer on face-skin pixels, baked to a 33^3 .cube. Prints skin dE00 before -> after (aim < 3).
   Night shot vs day reference: use `--strength 0.5-0.6` (full strength crushes blacks).
4. Apply ONLY to that shot (point fix, cache-first): `lut3d=file=shot.cube:interp=tetrahedral` in the segment render, splice by stream copy (`edit-point-fixes-only`).
5. Board for DUCK: `$C/board.py board.png "label|before.png|after.png|metrics"` and look at it yourself (director's eye) - never ship a match on an overlay/dissolve frame.

## 3. Look
Creative look after matching: `color-grade` (variants on 2 frames -> pick), verified soft portrait `oftv-montage/templates/grade_soft_portrait.txt`.
Re-run step 1 after grading: gates must still PASS.

Tested 2026-11-20 on SAKURA 0302, VICKY 1502, ARIA 0053: skin dE00 9.2->2.0, 8.6->1.8, 6.0->1.2.
