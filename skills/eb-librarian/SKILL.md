---
name: eb-librarian
description: Editor-brain librarian (role `librarian`, law "Правка стає правилом", rules r35 r36 r128) - turns a DUCK note or a new editing decision into a permanent check under the right critic and/or a new if-then rule in ~/Editor/build_brain.py, rebuilds the brain, verifies it and logs it to memory. Triggers - "запиши правку в мозок", "зроби з цього правило", "додай перевірку критику", "бібліотекар", after every DUCK note closed by eb-acceptance (k_accept_y2), and whenever `eb if` finds no rule for a situation that was just decided.
---

# eb-librarian - a note becomes a rule

## Purpose
Law `l_rule`: every DUCK remark becomes a permanent check, so the same mistake never reaches him again (r128, r35).
Same defect type twice -> the check becomes a stop for good (r36, see Steps 5). Gap neuron `gap_20` is this skill.

## Reads
`~/Editor/brain.json` (validation), `~/Editor/build_brain.py` (source of truth), a note from
`<project>/40_checks/duck_notes.json` (fields `text`, `check`, `critic`, `new_check`) written by eb-acceptance.

## Writes
- `~/Editor/build_brain.py`: ONE block inserted right before `# ---------- DUCK's laws`, version patch digit bumped
  (0.20 -> 0.20.1 -> 0.20.2). Backup first: `build_brain.py.bak-<YYYYMMDD-HHMMSS>` next to it (never deleted by the skill).
- rebuilt `brain.json`, `brain3d.html`, `cards/` (by `python3 build_brain.py`).
- one line appended to `/Users/lest/.claude/projects/-Volumes-DUCK-SSD-U-Claude-Brain/memory/editor-brain-project.md`.
- with `--project/--note-id`: `new_check` of that note in `duck_notes.json` (through `eb-acceptance/scripts/notes.py set`).

## Steps
1. `eb stage librarian` - re-read the role, its rules (r34 r35 r36 r65 r128).
2. Take the note. Is it already covered? `eb if <2-3 words of the note>` and `eb critic <critic from the note>`.
   - Check with the same meaning exists -> only attach the note: `add_check.py <critic> "<exact existing label>" --note "<note>"`.
   - Not covered -> new check under the critic that owns the defect: `add_check.py <critic> "<label>" --note "<note>"`.
     Label = what must be TRUE in a good video, Ukrainian, short ("Ціни з валютою", not "перевірити ціни").
   - The fix itself is a new decision (what to DO when it happens) -> `add_rule.py "<if>" "<then>" --trig .. --react <role> --recheck <critic/check>`.
3. Run with `--dry-run` first, read the printed block, then run without it.
4. Verify (the scripts do it, read their output): build OK, no dangling links, `eb if <label words>` shows the new rule,
   `eb critic <id>` lists the new check. On any failure the script restores the backup and rebuilds by itself.
5. r36: if `eb critic <id>` shows the check now has TWO DUCK notes (`<- правка DUCK: A; B`), tell the orchestrator in one line:
   "тип помилки повторився двічі - пропоную зробити цю перевірку стоп-краном" (turning a critic into a stop is a structural
   change of build_brain.py: do it only with DUCK's yes).
6. If the note was misclassified by eb-acceptance, add DUCK's words to `~/.claude/skills/eb-acceptance/scripts/defect_keywords.json`
   under the right check id.
7. After a live change: the orchestrator republishes the 3D page (README: artifact HEi6E4TLrW2zsS3PAPc4ny).
r34 (free AI out of quota -> fallback) and r65 (missing graphic preset -> find/make and store in `library/`) are library
chores of the same role, not automated here.

## Commands
```bash
S=~/.claude/skills/eb-librarian/scripts
python3 $S/add_check.py c_text "Ціни з валютою" --note "«73» без валюти" --project <proj> --note-id N11 --dry-run
python3 $S/add_check.py c_child "Нема розмитої постаті на місці дитини" --note "Дитину розмили замість вирізати" --why "Sakura N36"
python3 $S/add_rule.py "Стара правка просить розмити дитину" "Не розмивати: кадр геть (закон «Дітей різати завжди»)." \
    --trig c_child k_child_1 --react cutter --recheck c_child k_child_4 --why "Sakura N36" [--dry-run]
# options: --brain-dir <copy of ~/Editor> (tests), --memory-file <path> (tests)
```
Validation (refuses with a list): unknown ids; `--react` not a role; `--recheck` not a critic/check; empty text; Russian-only
letters (ы э ъ ё); a rule label that already exists; a check label used by ANOTHER critic (K[label] would collide); a check
that exists with no `--note`. Ids: rule = max(r### in brain.json and source)+1; check = `k_<critic>_y<next>`; note = `n_<next>`.
build_brain.py changed between read and write -> abort.

## Gate
Its output is checked by c_accept `k_accept_y2` ("Правка стала перевіркою в мозку": every DUCK note has `new_check` that exists in brain.json).

## Failure handling
Build or verification fails -> automatic restore from the backup + rebuild, exit 1, nothing logged. Twice the same failure ->
stop and ask (stop-after-two-failures). r125 does not apply (no media).

## Tested on (2026-11-21)
- Copy of the brain in `/Volumes/CLAUDE/3_Work/scratch/eb-librarian/brain_copy` (build_brain.py v0.20 + brain.json + eb +
  template + references/synthesis). Live `~/Editor/build_brain.py` NOT touched (md5 checked before/after).
- Dry-runs (sandbox `scratch/eb-librarian/dryrun-*`): add_rule -> r209, add_check -> k_child_y0 + n_56, note-only on existing
  k_text_4 -> n_56; each built (82 cards), no dangling links, `eb if` / `eb critic` found the new ids. ~9 s per run.
- Real runs on the copy: r209 (v0.20 -> 0.20.1) then k_child_y0 + n_56 (-> 0.20.2); backups written; `eb if розмити дитину`
  returns r209; `eb critic c_child` lists the new check with the note; 2 lines appended to a TEST memory file
  (`scratch/eb-librarian/memory_test.md`), real memory untouched. Inputs came from a real finding: the closure frame of
  DUCK note N36 shows the v20 render still has a blurred full-body child figure at 10:35 instead of a cut.
- Refusals tested: unknown id / wrong groups, existing check without --note, label of another critic's check, Russian letters.
- **Known risk**: the REFERENCE SYNTHESIS block auto-numbers its rules (`_n0 = max(...)`) before our insertion point. If
  `references/synthesis/rules.json` grows, its rules will take the ids librarian already used (r209...) and the build fails on
  duplicate ids. The scripts print a WARNING. Fix belongs to the synthesis block (stable ids / own range).
- Not covered: deciding WHICH critic owns a brand-new kind of defect is a judgement (step 2); rule wording quality is not checked.
