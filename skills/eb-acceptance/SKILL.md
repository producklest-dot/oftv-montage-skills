---
name: eb-acceptance
description: Editor-brain acceptance (critic `c_accept`, tool review, gap "приймальник і таблиця правок", rules r125-r131) - the last gate before DUCK sees a video and the intake/closure of DUCK's notes. Runs the full final gate (every critic report from the brain present, fresh, PASS with evidence; hard stops c_child/c_sync/c_oftv first), calls oftv-check, oftv-sound, oftv-color, video-critic, oftv-drop-ready, takes DUCK's notes (timecode + text, Ukrainian), maps them to atoms/owner/critic, tracks fix attempts (r125), closes them with before/after frames (r130), writes acceptance.md and the short Ukrainian delivery message (r131). Triggers - "прийми відео", "чи можна показувати DUCK", "фінальна перевірка", "ось мої правки", "правки DUCK", "таблиця правок", "здача", before sending any final to DUCK.
---

# eb-acceptance - the final gate and DUCK's notes loop

## Purpose
Law `l_final`: DUCK sees only a video that passed every check. This skill does not judge pictures itself: it proves that
every critic did its job on the CURRENT files, then runs the existing final skills, then owns DUCK's notes until each is closed.

## Reads
- brain: `~/Editor/brain.json` (critics, their checks, owners) - via `scripts/eblib.py`, never a hard-coded list.
- project: `40_checks/<critic>__<piece>.json` (all critics, every piece; CONTRACTS v2 - v1 `<critic>.json` still read via `ebio.Project.check_candidates`), `50_build/FINAL.mp4`, `20_plan/edl.json` + `10_analysis/words.json`
  (for `ebio.Project.atoms_at` / timeline), `30_elements/subs/subs.json`, `30_elements/cover/cover_*.jpg` + `meta.json`,
  `project.json` (`final_dir`).
## Writes (only these)
`40_checks/duck_notes.json`, `40_checks/c_accept.json`, `40_checks/acceptance.md`, `40_checks/delivery_uk.md`,
`40_checks/notes/N##_before.jpg|_after.jpg|_before_after.jpg`, `40_checks/accept/*` (raw outputs of the final skills).

## Steps
1. `eb critic c_accept`, `eb if правку`, `eb gate` - re-read the checks; the gate list comes from brain.json at run time.
2. **Final gate**: `accept.py <project> --run-skills [--drop-folder <OFTV video folder>] [--link <Drive URL>]`.
   - Hard stops first (c_child, c_sync, c_oftv). Any of them not PASS -> verdict STOP, exit 2: nothing else is discussed.
   - Every other critic (all `crit` nodes except c_accept): FAIL if the report is missing, unreadable, stale (target file/folder
     of `checked` is newer than `at`; or `checked_sha1_16` differs when the critic stored it), verdict != PASS, a required
     check (by id or label) is missing, or PASS/NA has empty evidence.
   - Existing final skills on FINAL.mp4: oftv-check `--quick --no-frames`, oftv-sound `sound_check.py`, oftv-color
     `color_check.py --max 16`, video-critic `critic.py` (auto gates only; the fresh-eye frame review stays with c_fresh),
     oftv-drop-ready only with `--drop-folder` (it writes `_drop_check.md` in THAT folder). `--skip video-critic,colour`
     to skip heavy ones; results are reused while FINAL.mp4 is unchanged.
   - c_accept's own 8 checks (k_accept_0..3, y0..y3) from the notes and the delivery kit -> `40_checks/c_accept.json`.
   - Test data guard: any critic file with `"test": true` or made_by containing TEST -> banner in acceptance.md, never READY.
3. **DUCK's notes intake** (each note = timecode + free Ukrainian text, maybe a screenshot path):
   `notes.py add <project> --text "2:51 «73» без валюти" [--shot path]` or `notes.py import-md <project> notes.md` (numbered
   list "N. 0:38 text", clarifications "- N: ...", "# Part k: ~a-b" ranges). For each note: timecode parsed; atoms on screen
   via `atoms_at` (clips, cues, words) + an anchor {clip, offset} so the moment can be found after re-cuts; defect type =
   keyword table `scripts/defect_keywords.json` (uk+en, DUCK's clarification weighs x3; 2-3 defects in one note -> `also`);
   owner = maker of the piece the critic checks (catalog pieces -> cutter; `owner_override` for final-level checks);
   `law` field when a brain law overrides an old note (e.g. "blur the child" -> l_kids: cut).
   No timecode or no recognisable type -> `needs_clarification`; `notes.py ask` prints ONE short question per such note (r129).
4. Hand each open note to its owner (one fix = one element). **r125 bookkeeping**: every try is
   `notes.py attempt <p> N05 --method "<tool/approach>" --result ok|fail`. Attempt 3 with a method already used is REFUSED;
   failed attempt 3 -> status `removed` (the owner cuts/replaces the element; reported in delivery under «Прибрано»). No 4th try.
5. **Same defect across the whole video (r127)**: `notes.py sweep <p>` lists, per critic, notes whose critic (primary + `also`)
   has no whole-video report (checked final/edl) newer than the note. Run those critics on the whole final; rerun sweep.
6. **Closure (r130)**: `notes.py close <p> N05 --old <render DUCK saw> --new <new render> --did "що зроблено"` extracts both
   frames at the note's timecode (new timecode from the anchor clip if the EDL moved, or `--tl-new`) and a side-by-side.
   Manual: LOOK at `N05_before_after.jpg`; if the defect is still there, `notes.py set <p> N05 --status open` and log a failed attempt.
7. **Note -> brain (r128)**: eb-librarian adds/links the check; `notes.py set <p> N05 --new-check k_...` (librarian does it with
   `--project/--note-id`).
8. Rerun `accept.py` until READY. Send DUCK `40_checks/delivery_uk.md` (link first; ≤8 short lines; never the full table).

## Commands
```bash
S=~/.claude/skills/eb-acceptance/scripts; PY=~/Apps/_venvs/engine/bin/python
$PY $S/accept.py <project> --run-skills [--drop-folder <dir>] [--link URL] [--strong "..."] [--weak "..."] [--skip video-critic]
$PY $S/notes.py add|import-md|list|ask|sweep|attempt|close|set <project> ...
$PY $S/c_oftv.py <project> [--final 50_build/FINAL.mp4] [--refresh] [--no-frames]   # hard stop c_oftv (accept.py --run-skills calls it)
```
Exit codes of accept.py: 0 READY, 1 NOT READY, 2 STOP (hard stop). ffmpeg runs under `nice -n 10`, `-threads 4 -nostdin`.

## Gate
c_accept is the last critic; READY needs: all hard stops PASS, every critic PASS & fresh, final skills PASS (NOT RUN is allowed
only for drop-ready without a deliver folder), all 8 c_accept checks PASS (no open notes, before/after for every fixed note,
sweep done, every note has a brain check, one FINAL in 50_build and ≤1 mp4 in `final_dir`, link + cover + title ≤40 + description ≤600).

## Failure handling
r125 as above (enforced by `notes.py attempt`). A critic missing/stale -> call only that critic again (r32), not the whole chain.
Same failure twice in this skill's own scripts -> stop and ask.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
- `judge_critic` reads every report of a critic (one per piece). Each must be fresh (staleness by its own piece's target) and
  PASS; verdict PENDING (a looking agent has not answered) = not passed; required checks are collected across the reports (a
  FAIL in any report wins); a hard stop needs a report on `final`. A v1 `<critic>.json` is ignored only when a v2 file covers
  the same piece. `notes.py sweep` looks for `<critic>__final.json` / `__edl.json`.
- Re-ran on a light copy of proj_test (`/Volumes/CLAUDE/3_Work/scratch/crystallise/accept_proj`): same result as before
  (30 critics, 5 not passing, 6 c_accept checks failing, NOT READY); a planted `c_seam__edl.json` is judged next to the v1 file.

## c_oftv writer + gate fixes (2026-11-22, e2e fix round B32/B34/B35)
- **B32: `scripts/c_oftv.py <project>` writes the hard stop `40_checks/c_oftv__final.json`** (check/1, `checked_sha1_16` of the
  final, `coverage.scope full`). It wraps DUCK's oftv-check unchanged through `scripts/oftv_dump.py` (runs in
  `~/oftv-checker/venv`, captures every finding + lufs_i / true_peak / max_volume; cached by final sha in
  `40_checks/accept/oftv_check.json`). Checks: k_oftv_0 (res/16:9/duration/size/bitrate), k_oftv_1 (**I -14 +-1 LUFS, true
  peak <= -6.0 dBTP** = DECISION 2026-11-22, eb-sound masters to a -6.5 dBTP ceiling; plus oftv-check sample-peak/overload/
  dips/channels FAILs), k_oftv_2 (decode: assembler's FULL scan when build.json `file_sha1_16` = this file, else own decode),
  k_oftv_3 (black frames), k_oftv_4 (no Drive/Docs/Dropbox link in meta.json/project.json), k_oftv_y0 + k_ref_53 (text scan,
  then a LOOKING AGENT - pending until answered), k_ref_54 (scan of every editor text; the looking agent may FAIL it).
  Looking agent (never the maker): fill `40_checks/oftv_look/oftv_look.json` (answers ok/reason/tl + answered_by) using
  `oftv_look/sheets_<sha>/sheet_##.jpg` (1 frame / 2 s, timecodes) and `oftv_look/texts.md`; re-run c_oftv.py. A new final
  (other sha) gets a fresh template; old answers kept under `previous`. Exit 0 PASS / 1 FAIL / 3 PENDING.
- `project.json "test_slice": true` -> duration < 2:00 is WARN "test slice" in k_oftv_0 (real projects: FAIL) + banner in
  acceptance.md. `project.json "drop_dir"` is the default `--drop-folder`.
- `accept.py --run-skills` runs c_oftv.py FIRST (so the hard stop is judged on this final); the old raw `oftv-check --quick`
  call is gone; video-critic's "oftv-check has ❌" auto-fail is dropped when c_oftv PASSES (c_oftv judged it with project rules).
- **B34**: a required check missing from every report -> state `NO-EMITTER` with the message "критик X не видає перевірку K
  «label» (у звітах ... її нема; власник: скіл S)"; stdout + acceptance.md list all of them per critic. Results accepted:
  PASS, WARN (= PASS + warn), FAIL, NA / N/A / n/a (needs a reason in evidence, never blocks; listed under "N/A").
- **B35**: a report with `coverage {"atoms": [...], "scope"}` covering fewer clips than the project has for that piece
  (K/T/L files, voice.json rows, EDL clips) -> state `STALE` ("покриває 1 з 11 кліпів, бракує ..."). Hard stops need
  `scope: full` (a scoped c_sync from a rebuild without `--final` never passes). Reports without `coverage` are judged as
  before (critic owners must add it - see `/Volumes/CLAUDE/3_Work/scratch/e2e/needs_from_acceptance_agent.md`).
- Tested 2026-11-22 on a light copy `/Volumes/CLAUDE/3_Work/scratch/e2e/accept_copy` (json + a copy of the 05:58 FINAL.mp4):
  c_oftv first run 2:28 wall (oftv-check full pass + 40 s own decode), re-run 40 s (oftv-check cached); k_oftv_1 FAILs on the
  current master (TP -5.4 dBTP) as expected until eb-sound moves to -6.5; duration 1:00 -> WARN (test slice); the look
  template -> PENDING; a SIMULATED look answer (marked as such, not a real look) merged correctly (k_ref_54 false -> FAIL).
  accept.py: N/A with reason accepted (c_brand PASS), N/A without reason FAIL, planted partial coverage on c_look -> STALE
  "1 of 11", missing emitters listed (c_brand k_ref_55 ... c_spatial k_ref_49-51). **Not yet run on the live project.**

## Tested on (2026-11-21)
- Scratch copy of the Sakura project `/Volumes/CLAUDE/3_Work/scratch/eb-acceptance/proj_test` (live project untouched).
- `import-md` of the real `DUCK_notes_v26.md`: 40 notes, 8 with clarifications; 29 open + 11 needs_clarification (all 11 =
  no timecode; `ask` produced 11 Ukrainian questions, 3 with the part's range as hint). Classification read by hand:
  37/40 primary checks judged right by me; N08 primary should be k_sfx_0 (it is in `also`), N30 lost "word cut off" to the
  clarification weight, N26 has a false `also` (k_spatial_2 from "covers the lens"); N15 is debatable (face blur vs plane-children stop). No EDL exists yet in this project, so `atoms` is empty with the reason stored
  (`atoms_error`); atoms_at/anchor code path is NOT exercised on real data.
- r125: N39 attempts 1-2 fail, attempt 3 with a repeated method refused (exit 1), attempt 3 new method fail -> removed, 4th refused.
- Closure: N11 (2:51 «73») and N36 (10:35 child) frames from the real renders v26_FULL (DUCK saw) vs v28_FINAL_v20, ~2.5 s
  each. N11 after-frame shows «73 ₪» = really fixed. N36 after-frame shows a BLURRED full-body figure = the old fix violates
  law l_kids (cut, never blur) -> set back to open; this became the eb-librarian test input (check k_child_y0 on a brain copy).
- Gate on fabricated, clearly marked test critic files (`scratch/eb-acceptance/tools/make_test_checks.py`, `"test": true`):
  **Gate test result** (FINAL.mp4 = 60 s stream-copy excerpt 0:40-1:41 of v28_FINAL_v20): 30 critics read from the brain;
  hard stops PASS; exactly the 5 planted defects caught - c_quality FAIL, c_seam PASS-without-evidence, c_balance missing
  k_balance_y1, c_sfx stale (report older than FINAL), c_vfx missing. First run caught a real staleness bug in the test
  generator (FINAL touched after all reports -> 3 hard stops stale -> STOP, exit 2), which is the intended behaviour.
  Final skills ran for real: oftv-sound PASS (I -14.3 LUFS, TP -5.8, LRA 2.0), oftv-color PASS (0 issues), oftv-check FAIL
  (only "duration 1:01 < 2:00", expected for an excerpt), video-critic FAIL (inherits oftv-check), drop-ready NOT RUN (no
  deliver folder given). Whole run with skills took 47 min wall / 2.2 min CPU because the SSD image was saturated by other
  agents (load 13-19, 16 MB/s reads); the rerun reusing skill results took 1.3 s. c_accept own checks: 6 FAIL, all true
  (38 open notes, 24 mp4 in the real Sakura 03_final = "44 файли FINAL" problem still there, no link yet, etc.).
  Delivery message produced (8 lines, link placeholder first, "ТЕСТ" marker).
- Not covered: judging pictures (critics do that); Drive upload (link is a placeholder until uploaded); `t_review` page with
  buttons does not exist - notes come as text/markdown; screenshot path is stored, not analysed.

## Round 2 (2026-11-22)
- project.json test_slice: true -> c_cover (no report) and oftv-drop-ready are state N/A with reason; real projects keep them hard. OK_STATES = PASS, N/A.
