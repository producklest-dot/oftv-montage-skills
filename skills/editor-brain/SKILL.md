---
name: editor-brain
description: The AI-editor brain for OFTV montage - MUST be loaded before any video edit, re-edit, fix, subtitle/graphics/sound/colour element work or delivery of a video to DUCK. Gives laws, hard stops, per-stage steps, if-then rules, narrow critics and gates via the `eb` query tool. Triggers - "монтуй", "змонтуй <модель>", "перемонтуй", "правки до відео", "зроби субтитри/графіку/звук/колір", "покажи фінал", any work inside ~/Work/montage or 03_final.
---

# editor-brain

Home: `~/Editor` (= `/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain`). Read `~/Editor/README.md` once per session.
Talk to DUCK in Ukrainian, short. Notes and files in English.

The brain is a graph (laws, puzzle pieces, makers, narrow critics, if-then rules, dials, lessons). Do NOT work from memory
of it - query it. Each query takes ~0.1 s.

## Mandatory protocol
0. **The procedure is `eb-conductor`** (load that skill): `find_model.py` -> `new-project` -> `plan.py <project>` tells what is
   DONE / CRITICS DUE / READY NOW (parallel subagents, one per piece) / BLOCKED, gives filled briefs (`--brief <piece>`,
   `--brief-critic <critic> --for <piece>`) and after a change the minimal redo (`--changed <piece> --atom <id>`).
   File formats: `~/Editor/CONTRACTS.md` v2 (incl. "who writes / who reads" and "pipeline order with gates"); code helpers:
   `~/Editor/tools/ebio.py`.
1. **Start of any edit work:** `eb start` (laws, hard stops, order of roles). Genre known -> `eb genre <g>` and plan its kit.
2. **Makers (one skill per piece):** analyst eb-analyst (words, shots, profile) · style pack + gfx + inserts eb-motion · story
   eb-story · EDL eb-cutter · voice/music/sfx eb-sound · color/stab/look eb-colorist · blur eb-privacy · subs eb-subber ·
   in-frame VFX eb-vfx · final eb-assembler · cover oftv-cover (+ oftv-title-description) · rules eb-librarian.
   Before each stage `eb stage <role>`; follow the steps in order.
3. **Critics (separate agents, never the maker):** c_child eb-child-guard (RAW >= 2 fps before the EDL lock) · c_sync eb-sync ·
   c_seam c_dup c_picword c_contin eb-cut-critics · c_story eb-story · c_text c_split c_hl eb-sub-critics · c_onetext c_spatial
   eb-screen-critics · c_stylec c_motion c_accent c_fresh c_cover eb-gfx-critics · c_vfx eb-vfx · c_face c_brand c_private eb-privacy ·
   c_skin c_even c_look c_flicker c_quality eb-colorist · c_purity c_balance c_sfx eb-sound · c_words c_profile + c_stylec on style
   `~/Editor/tools/c_basic.py` · c_accept eb-acceptance. `eb critic <id>` = exact checklist; every line PASS/FAIL with evidence;
   reports go to `40_checks/<critic>__<piece>.json`. Matte/blur/graphic need a LOOKING agent's answer (PENDING = not passed).
   Same defect after 2 fixes -> third try another way -> else remove + report (r125).
4. **Any situation in the material:** `eb if <words>` BEFORE deciding. No rule -> priority (hard stops > DUCK rules > story >
   beauty), then eb-librarian adds the rule.
5. **One fix = one element:** `plan.py <p> --changed <piece> --atom <id>`; never rebuild everything for one defect.
6. **Before showing DUCK anything:** eb-acceptance `accept.py --run-skills` (all critic reports fresh + PASS, hard stops first,
   oftv-check / oftv-sound / oftv-color / video-critic) and `oftv-drop-ready`.
7. **Delivery:** Drive link first, short honest report, cover + title + description, doubtful timecodes (r131).
8. **DUCK's notes:** eb-acceptance `notes.py` (intake, r125 attempts, sweep, before/after closure), eb-librarian makes each a check.

## Updating the brain
Edit `~/Editor/build_brain.py` (new block before the `# ---------- DUCK's laws` marker), run `python3 build_brain.py`
(rebuilds brain.json, 3D page, cards), republish https://claude.ai/artifact/HEi6E4TLrW2zsS3PAPc4ny, append the decision to
memory `editor-brain-project.md`.

## Honest status (update when it changes)
v0.30, 2026-11-22 (crystallisation): all 20 eb-skills exist and each ran on real Sakura material in isolation (scratch copies or
the 49 s test slice `/Volumes/CLAUDE/3_Work/montage/sakura-test-slice`); file contracts unified (CONTRACTS v2, ebio selftest 28/28).
NOT yet done: one end-to-end run of the whole chain on the test slice, and no real video has gone through the brain. Known weak
spots: graphics below the Durniev bar (no plate match / tracking; eb-motion still in progress), no listening pass (video-listen
quota), eb-vfx exports no alpha layer, `audio_from` not implemented, vt_frame uses a blurred background (forbidden by r40/r119),
live Sakura shots.json does not yet drop 8 flagged child spans. Details: `~/Editor/CRYSTALLISE_REPORT.md`.
