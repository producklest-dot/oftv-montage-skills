---
name: eb-conductor
description: Top-level procedure of DUCK's OFTV editor brain - the orchestrating Claude's playbook when DUCK says "монтуй <модель>" (also "змонтуй", "edit <model>", "що далі по монтажу", "хто зараз має працювати", "я поміняв субтитри / кліп - що переробити"). Finds the model folder and script (r72), plans which pieces are ready now and run in parallel as separate subagents, which critic follows each, what is blocked, and after any change the minimal set to redo and re-check (one fix = one element). Use before and between every editor-brain step; never edit footage itself.
---

# eb-conductor - the conductor ("диригент: хто за ким, що паралельно")

## Purpose
Brain neurons: laws `l_puzzle` ("Пазл") and "Правлю одну частинку", gap "Скіл: диригент (хто за ким, що паралельно)".
The conductor never makes or judges a piece. It reads the project state + the dependency graph in `~/Editor/brain.json`,
launches maker subagents (one per ready piece, in parallel), then critic subagents (always different agents), routes every
FAIL to the owner of that one atom, and assembles once. The DUCK-facing messages are Ukrainian, short, one action at a time.

## Reads
- `~/Editor/brain.json` - `dep` links piece->piece (what must exist first), `make` links role->piece, `check` links critic<->piece,
  `trig` piece->rule, nodes `g=stop` (hard stops). Run `eb start`, `eb roles`, `eb pieces`, `eb piece <id>` for the prose.
- the project: `ebio.Project.status()`, contract files (CONTRACTS.md), `40_checks/*.json` (verdict + mtime).
- `project.json` (model, raw_dir, script, duck_wishes, proposed `urgency`).

## Writes
Nothing in the project. Only EDL snapshots `/Volumes/CLAUDE/3_Work/scratch/eb-conductor/_snapshots/<project>/edl_<sha8>.json`
(used by `--changed edl` to find which clips changed). Fake test projects live in `/Volumes/CLAUDE/3_Work/scratch/eb-conductor/`.

## Commands (python = `~/Apps/_venvs/engine/bin/python`, stdlib only)
```
S=~/.claude/skills/eb-conductor/scripts
$S/find_model.py SAKURA israel                    # r72: model folder, raw count/size, script/brief files, existing editor project
~/Editor/tools/new-project sakura israel          # only if no editor project exists
$S/plan.py <project>                              # DONE / CRITICS DUE / READY NOW (parallel) / BLOCKED / missing skills
$S/plan.py <project> --brief color                # filled maker brief for the piece's role (paste into Agent tool)
$S/plan.py <project> --brief-critic c_skin --for color   # filled critic brief
$S/plan.py <project> --changed subs [--atom Q041] # minimal redo + re-check after one change
$S/plan.py <project> --changed edl  [--atom C014] # without --atom: diff vs last locked EDL snapshot
$S/plan.py --skills                               # which eb-* skills exist / in progress / missing
$S/heavy_guard.sh                                 # exit 3 = World of Tanks running -> hold heavy jobs
$S/fake_stages.py <real_project> <scratch_dst> 1|2|3   # test harness: fake later stages in a scratch copy
```
Piece states in plan.py: `missing` -> `unchecked` (made, critics not run or older than the piece / than an anchor upstream)
-> `failed` (any FAIL, with atoms + owner) -> `passed`. EDL extra states: `passed-unlocked` (critics PASS, cutter must lock),
`lock-broken`. A piece is STALE when an upstream it is *derived* from changed after it (remake edge); a critic is STALE when
the piece or an upstream it is only *anchored* to changed after the check (follow edge). A dependency counts only when it is
`passed` and not stale (law "gate before next step"). `30_elements/<dir>/_none.json` = "checked, nothing needed" (stab/vfx/blur...).

## Steps (stage order with gates)
0. Start (r72). DUCK: "монтуй <модель>" (+ wishes). `find_model.py <MODEL> [topic]` -> folder `Моделі/<MODEL>/<date_topic>/`,
   `00_raw`, script (01_brief or Craft link; none -> ask DUCK once). Existing editor project? else `new-project`. Put wishes in
   `project.json duck_wishes`. Ask DUCK ONE question: "терміново чи на ніч?" (r73) -> `project.json urgency`.
1. Analyse: words + shots (two heavy agents in parallel, eb-analyst) -> shot critics c_child (STOP), c_brand, c_private, c_quality.
2. Profile (analyst) -> critic c_profile; style pack (eb-motion; graph fixed in 0.30) -> critic c_stylec on style (c_basic.py).
   Words -> critic c_words (c_basic.py). Child guard RAW mode at >= 2 fps must have run before the EDL lock (r133).
3. Story (eb-story) -> critics c_story, c_accent. Missing mandatory beat -> missing_parts.md + tell DUCK + keep going.
   As soon as story + style pass: **cover** (eb-cover) and **inserts** (eb-motion) may start - they do not wait for the EDL.
4. EDL (eb-cutter) -> critics c_seam, c_dup, c_story, c_picword, c_contin -> low-res proxy (`50_build/proxy.mp4`) reviewed by a
   critic agent for story/pace -> cutter `Project.lock_edl()` -> LOCK. Nothing downstream starts before the lock.
5. Parallel element makers (one subagent per READY line of plan.py, disjoint folders): voice, color, stab, blur, vfx, music
   (+ inserts, cover if not done). Then as their inputs pass: look (after color), subs (after voice), gfx (after subs + blur),
   sfx (after gfx + vfx). Heavy pieces (words, shots, voice, stab, look, blur, vfx, final): max 2 at once (conductor's own limit,
   not from references - the Mac mini M4 also runs DUCK's work), each preceded by `heavy_guard.sh`.
6. Per-element critics, separate agents, right after each maker returns (plan.py "then critics"). FAIL -> plan.py prints the
   atom + owner; only that owner is called for only that atom (r32), then the same critic re-runs.
7. One assembly pass (eb-assembler) from raw + elements + per-clip cache. Never patch a final; exactly one FINAL.mp4.
8. Final gate: `eb gate` - hard stops first (c_child, c_sync, c_oftv), then the rest of the final critics
   (c_private, c_contin, c_flicker, c_onetext, c_fresh). Any hard stop FAIL = video is not shown.
9. Acceptance (eb-acceptance, c_accept): every critic verdict + every DUCK note closed with evidence (r130).
10. Delivery (r131): Drive link first, short honest report, cover + title + description, doubtful timecodes. Before upload:
    oftv-drop-ready + video-critic (CLAUDE.md video rule).
After DUCK notes: acceptance maps each note to atoms (`atoms_at`), conductor runs `plan.py --changed <piece> --atom <id>`,
launches only the listed makers/critics, re-assembles once, re-runs the final gate. Librarian turns the note into a rule + check.

## Hard rules for the conductor
- Maker != critic: never the same subagent, never the conductor itself judging a piece it asked for.
- One fix = one element: redo only what `--changed` lists; FOLLOW pieces are re-checked, remade only if their critic FAILs.
- r125: an atom that failed twice -> third attempt by a DIFFERENT method/tool; fails again -> remove the atom (cover the voice
  with other visuals or cut the phrase) and write it in the report. Same thing failing twice in a row = stop and change approach.
- No heavy job while World of Tanks runs (`heavy_guard.sh`, exit 3 -> queue, tell DUCK in one line). Heavy = `nice -n 10`,
  ffmpeg `-threads 4 -nostdin`. Urgent -> run as soon as the game is off; overnight -> queue for night (night-queue skill).
- Children: shot dropped, never blurred. She is never AI-generated. Sync always checked against RAW.
- DUCK sees only a final that passed the gate with zero open acceptance rows.

## Subagent briefs (ready to paste)
Templates: `briefs/maker.md` (+ `briefs/role_<role>.md` extras for analyst, storyed, cutter, sound, colorist, privacy, subber,
motion, assembler, coverart, librarian) and `briefs/critic.md`. Placeholders: {PROJECT} {ROLE} {SKILL} {PIECE} {PIECES}
{ATOMS} {FILES} {CRITICS} {DEPS} {EXTRA} / {CRITIC} {FILE} {STOP} {FALLBACK} {MAKER}. Get them filled: `plan.py <p> --brief <piece>`,
`plan.py <p> --brief-critic <critic> --for <piece>`. Maker return format: STATUS / WROTE / ATOMS / MEASURED / LEFT OUT / OPEN / NEEDS.
Critic return format: VERDICT / FILE / FAILS (atom | tl | problem | rule) / NA / OWNER.
Role -> skill: analyst eb-analyst, storyed eb-story, cutter eb-cutter, sound eb-sound, colorist eb-colorist, privacy eb-privacy,
subber eb-subber, motion eb-motion (style pack + graphics + inserts), vfx piece eb-vfx, assembler eb-assembler, coverart
oftv-cover (+ oftv-title-description), librarian eb-librarian.
Critic -> skill (CONTRACTS v2, 2026-11-22; first installed wins, then fallback): c_child eb-child-guard · c_sync eb-sync ·
c_oftv oftv-check/oftv-drop-ready · c_seam c_dup c_picword c_contin eb-cut-critics · c_story eb-story (c_story.py) ·
c_text c_split c_hl eb-sub-critics · c_onetext c_spatial eb-screen-critics · c_stylec c_motion c_accent c_fresh c_cover
eb-gfx-critics (c_stylec on `style` = `~/Editor/tools/c_basic.py`) · c_vfx eb-vfx · c_brand c_face c_private eb-privacy ·
c_quality c_flicker c_skin c_even c_look eb-colorist · c_purity c_balance c_sfx eb-sound (+ video-listen for the ear) ·
c_words c_profile `~/Editor/tools/c_basic.py` · c_accept eb-acceptance. Piece vfx is made by eb-vfx (role motion in the graph);
coverart = oftv-cover (+ oftv-title-description). Every critic writes `40_checks/<critic>__<piece>.json`; plan.py reads it
through `ebio.Project.load_check` (old `<critic>.json` still accepted); verdict PENDING (looking agent missing) = not passed.

## Gate
The conductor's own gate: every piece `passed` and not stale, EDL locked, `eb gate` hard stops PASS, acceptance zero open rows.

## Failure handling
r125 as above. plan.py prints per FAIL: atom, tl, problem, rule, owner role + skill. A critic file without evidence counts as
FAIL (ebio). Missing skill for a role -> brief returns BLOCKED; do not improvise the whole role inline - tell DUCK which skill is missing.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
plan.py: critic map rewritten (above), style owner = motion (graph fixed), vfx -> eb-vfx, coverart -> oftv-cover, raw-file atoms
(F##) routed to the maker of the checked piece, check files read via ebio (per-piece names + v1 fallback, PENDING = not passed).
Re-ran: `plan.py --skills` (all 20 eb-skills + oftv-cover ok), `plan.py sakura-fake` (c_words/c_profile/c_stylec(style) now due,
c_onetext FAIL Q005 routed to eb-subber), `--changed subs --atom Q005` (same minimal set as before), live Sakura project
(c_child on shots FAIL with 8 child findings from eb-child-guard's raw report, routed to analyst; story/EDL blocked).

## 2026-11-22 fix round (B32/B35)
- c_oftv is written by **eb-acceptance `scripts/c_oftv.py`** (CRITIC_SKILL c_oftv -> eb-acceptance, oftv-check fallback).
- **B35 scoped re-checks**: `plan.py --changed <piece> --atom X` prints, per critic, `SCOPED -> run with --clips C### --merge`
  (keep every other clip's rows, write coverage atoms = all clips, scope full); hard stops / final critics always FULL.
  `--brief-critic` carries the same rule (briefs/critic.md {SCOPE_RULE} + mandatory `coverage` field). `plan.py` shows a
  report whose `coverage` is smaller than the project's clips as `STALE(partial)` with the missing clips (same function as
  accept.py `coverage_problem`). Tested on the light copy: planted c_look coverage [C006] -> STALE(partial) "1 of 11".
- e2e test project `sakura-e2e/project.json`: `test_slice: true`, own drop folder `60_drop/` (`final_dir` 60_drop/03_final,
  `drop_dir`); the live SAKURA 03_final is only remembered in `final_dir_live_was`.

## Tested on
**Logic tested on the real project state and on a fake scratch copy. No real maker/critic subagent was launched by this skill yet;
the whole Sakura edit has not run through it.**

1. Real project `/Volumes/CLAUDE/3_Work/montage/sakura-20261121-israel` (2026-11-21 ~22:30, only project.json + sources.json):
```
game guard: no game running   |   urgency: ASK DUCK (urgent / overnight)
## DONE
- Сирий матеріал [raw]  (no critic in graph)
## READY TO START NOW  -> launch in parallel, one subagent each (they write disjoint folders)
- Слова [words]                maker=analyst   skill=eb-analyst (in-progress)  HEAVY
      then critics: none in graph
- Каталог кадрів [shots]       maker=analyst   skill=eb-analyst (in-progress)  HEAVY
      then critics: c_child(eb-child-guard), c_brand(eb-screen-critics), c_private(eb-screen-critics), c_quality(eb-screen-critics)
  parallel groups: analyst: words+shots
## BLOCKED
- Профіль відео [profile]      waits for: shots=missing, words=missing
- Нарізка (замок) [edl]        waits for: shots=missing, story=missing, words=missing
- Субтитри [subs]              waits for: voice=missing, words=missing, edl(lock)=missing
- Фінал [final]                waits for: blur=missing, color=missing, gfx=missing, ... voice=missing, edl(lock)=missing
note: graph says style is made by 'librarian', CONTRACTS.md says motion -> conductor uses motion
```
`find_model.py SAKURA israel` -> 00_raw 88 video files 13.7 GB (matches sources.json F01..F88), no 01_brief script, editor project found.

2. Fake copy `/Volumes/CLAUDE/3_Work/scratch/eb-conductor/sakura-fake` (`fake_stages.py` stage 2: story + 16-clip EDL, critics PASS, locked):
```
## READY TO START NOW
- Голос [voice] sound HEAVY · Колір [color] colorist · Стабілізація [stab] colorist HEAVY · Блюр лиць [blur] privacy HEAVY
- Оживлення в кадрі [vfx] motion HEAVY · Вставки [inserts] motion · Музика [music] sound · Обкладинка [cover] coverart
  parallel groups: sound: voice+music | colorist: color+stab | privacy: blur | motion: vfx+inserts | coverart: cover
## BLOCKED
- Кіно-вигляд [look] waits for: color · Субтитри [subs] waits for: voice · Графіка [gfx] waits for: blur, subs
- Звукові ефекти [sfx] waits for: gfx, vfx · Фінал [final] waits for: everything
```
   Stage 3 (all elements, c_onetext FAIL on Q005): `FAIL Q005 tl=12.3 fake: double text [r52] -> owner subber (eb-subber) fixes ONLY this atom`.

3. `--changed subs` -> REDO subs + final; FOLLOW gfx (placed against subs); RE-CHECK c_hl c_onetext c_split c_text + c_accent
   c_motion c_spatial c_stylec; UNTOUCHED: 17 pieces. `--changed subs --atom Q005` -> REDO cue Q005 only; gfx skipped (nothing
   anchored to Q005); re-check only the 4 subs critics; final gate.
4. `--changed edl --atom C014`:
```
## REDO (makers)
- Нарізка (замок) [edl] cutter only C014 -> edl row C014, edl critics on changed seams, proxy of that beat, re-LOCK
- Голос [voice] only C014: 30_elements/voice/C014.wav + voice.json row C014
- Колір [color] 30_elements/color/K014.json · Кіно-вигляд [look] L014.json · Блюр лиць [blur] B001.json · Стабілізація: none yet
- Фінал [final] one assembly pass from cache
## FOLLOW
- Субтитри cues Q027, Q028 (r12) · Графіка G01 · Музика M02 (r11: re-fit span) · Звукові ефекти X001
  (nothing anchored to the changed atom: vfx -> no re-check)
## RE-CHECK: c_sync STOP first, then edl/voice/color/stab/look/blur/subs/gfx/music/sfx critics scoped to those atoms; FINAL GATE
## RULES this change triggers (42): r11 r12 r30 r121 r132 r133 ...
## UNTOUCHED: raw, words, shots, profile, style, story, vfx, inserts, cover
```
5. `--changed edl` without atom after editing C003 + C014 in the fake EDL and re-locking: snapshot diff found exactly C003, C014;
   voice/color/look listed per clip; plan.py then showed voice/color/blur/look/stab STALE and gfx critics STALE(PASS).

Known limits: piece "made" = contract file exists (content not validated - use `ebio.py validate`); staleness is by file mtime;
per-clip "redo only if raw range changed" is a printed note, not computed; critic->skill map is this skill's assumption until
the critic skills exist; heavy limit of 2 is a conductor choice, not calibrated; `words`, `profile`, `style` have no critic in the
graph, so they pass on existence.
