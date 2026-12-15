---
name: eb-story
description: Story editor stage of DUCK's OFTV editor brain (role `storyed`, piece `story`, beats teaser / greeting(OFTV) / sections / fan_thanks / final(OnlyFans), gap skill "історія й баланс") plus its critic c_story "Критик історії". Turns the analyst's words/shots/profile into 20_plan/story.json + missing_parts.md - the agent decides the story from what was really shot (footage leads, script gives the mandatory beats and the main idea), scripts prepare the view and validate (phrase/shot ids, hard stops, mandatory beats with their words, genre kit mapped or explained, continuity inside a section, length per beat, balance, sense read-through). c_story is run by a DIFFERENT agent. Triggers - "збери історію", "сценарист", "структура відео", "story.json", "які частини", "баланс розділів", "критик історії", "c_story", "чи є тизер/привітання/подяка/фінал", after eb-analyst and before the cutter.
---

# eb-story  (role storyed: story.json, missing_parts.md; critic c_story)

## Purpose
Decide WHICH of her real moments make the video and in what order, so the cutter only has to cut. Story is judgement, not an
algorithm: scripts here never choose phrases; they show the material compactly, measure, and refuse plans that break DUCK's
rules. DUCK's rules (brain): r50 footage leads over the script (mandatory beats + main idea come from the script); mandatory
teaser, greeting with OFTV, fan thanks, final with OnlyFans - present and accented (l_parts, r27/r28, r70); r59 order = more
interesting as long as logic holds; r121 inside a section outfit/hair/daypart must not jump (between sections it may);
r106 (changed by DUCK 2026-11-22) grammar slips are KEPT - subtitles write correct English close to her words; cut a phrase
only if it cannot be understood, if the voice is ruined, if it is foreign, sensitive (r110) or a weaker take; a gap in
meaning is closed with neighbouring phrases, a title or graphics (r14, r77 never AI voice); r69 no editor retention bait;
r94 length = what holds attention; r71 shorten weakest first, then repeats; r81 first 30 s impress with picture AND hook with
story; r83 the genre kit is planned into the story before cutting; r51 weak material -> best possible + honest report,
never "reshoot".

## Reads
- `10_analysis/words.json` (phrases: id, f, s, e, lang, text, flags, take_of, quality.grammar_ok/clarity, note, drop),
  `shots.json` (id, f, s, e, kind, place, people.model/child/child_like, private, look.outfit/hair/daypart, usable,
  drop_reason, desc), `profile.json` (genre, dials d_len/d_teaser/d_pace, genre_kit plan, strongest, weak, story_notes),
  `project.json`. Optional `20_plan/edl.json` (critic uses real beat lengths via ebio.timeline).
- brain.json: `tpl_<genre>`, `cov_<genre>`, genre kit (`gk_*` linked to the genre), openings `op_*`, endings `en_*`,
  c_story checks. `eb stage storyed`, `eb piece story`, `eb critic c_story`, `eb genre <g>`, `eb if тизер|фраза|розділ|довжина`.

## Writes (only these)
- `20_plan/story.json`, `20_plan/missing_parts.md` (maker)
- `40_checks/c_story__story.json` (before the EDL) / `40_checks/c_story__edl.json` (with an EDL) - CONTRACTS v2 names (critic;
  `--out DIR` writes elsewhere, e.g. for test projects)
- own cache `50_build/cache/story/`: view.md/json, validate.json, readthrough.md, c_story_readthrough.md,
  c_story_manual(.TEMPLATE).json. Temp: `/Volumes/CLAUDE/3_Work/scratch/eb-story/`.

## story.json (CONTRACTS story/1 + fields this skill adds - see "Proposed CONTRACTS changes")
```
{"beats":[{"id":"S04","role":"teaser|greeting|title|section|fan_thanks|final","name":"..","goal":"..","order":4,
  "phrases":["P145","P132"],"shots":["R0001","R0003"],"target_s":72,"place":"..","genre_kit":["gk_t_map"],
  "voice":"her|her (voice-over)|none","carried_by":["map ..","insert ..","music"],
  "trims":{"P142":{"w_out":"W00976","why":".."}},                       # cut points at word boundaries for the cutter
  "gap_cover":[{"after":"P140","by":"insert|title|gfx|none","text":".."}],
  "recap":true, "contin_exempt":"reason", "attempt|goal_marker":.., "result_shown_by":.., "process":true}],
 "dropped":[{"phrase":"P141","why":"sensitive (r110)"}],
 "main_idea":"..","script_beats":"..","opening":"op_flash_reset","ending":["rs3 recap (S17)","en_handle_over_live"],
 "peak":null|{"beat":"S07","shots":[..],"what":".."},"title_promise":null|{"action":"..","beats":[..]},"result":null|{"shots":[..]}}
```
Ids S## are never renumbered: a removed beat retires its id; `order` must be unique (gaps allowed).

## Steps (maker)
1. `eb stage storyed`, `eb critic c_story`, `eb genre <genre>`, `eb if тизер|фраза|розділ|довжина`; read `~/Editor/cards/lessons.md`
   (x_13 the script is not law).
2. `story_build.py <P>` -> READ the whole `view.md` (profile, speech budget, genre template/coverage/kit, openings/endings,
   story rules, every clip: usable shots with look, every phrase USE / CUT:reason + warnings like needs_sub_fix).
3. Find the strongest moments (profile.strongest + your read). Pick the opening (op_*) and ending (en_* + rs3 recap or rs4 ring).
4. Lay out beats: teaser (7-15 shots of THIS video, no voice, before the greeting, ends on her strongest reaction), title or
   location burst, greeting with OFTV by 0:35, sections = stops / themes (order by interest + logic, not capture order), atmosphere
   breaths 6-15 s, fan thanks at a calm point (middle or before final), recap montage ~10-12 s, final with OnlyFans last on a live
   frame. One look per beat (split a beat when the outfit or daypart changes). Talks with an unflattering picture can be
   voice-over on b-roll (lips not seen).
5. Choose phrases per beat; every usable English phrase > 3 words is either used or listed in `dropped` with a why (unintelligible,
   weaker take, repeat, sensitive r110, rambling, shortened r71). Grammar slips are fine (subtitler fixes them: needs_sub_fix).
6. Map EVERY genre-kit id to a beat (`genre_kit`) or write it in missing_parts.md with a graphic/stock/AI/insert fallback.
7. Write missing_parts.md: speech budget, what is missing, the fallback for each, weak spots honestly, length reasoning.
8. `story_check.py <P>` until exit 0; then read `readthrough.md` yourself (each beat alone - does it make sense?) and fix holes
   with gap_cover / trims / neighbouring phrases.
9. Hand to a DIFFERENT agent for c_story (below). Apply its findings as patches (only the beats it names), re-run 8, and send the
   same critic back (the manual review is tied to story.json's sha1). Max 2 loops on the same finding, then ask DUCK (r125).

## Critic c_story (run by another agent; maker != critic)
1. `c_story.py <P> --prepare` -> read `c_story_readthrough.md`: kept phrases per beat as PLAIN TEXT in order, then what was cut
   between kept phrases, then estimated lengths.
2. Manual procedure "sense did not break after cleaning" (k_story_7): for every voiced beat read only its kept text, alone, in
   order. Would a viewer follow it without the cut lines? `ok` true/false + note naming the phrase ids that break it. Grammar is
   not judged here (r106), meaning is. Then judge dead_start (k_story_5: first beat + first 30 s give picture AND hook; with an
   EDL/render also look at frames of the first 3 s - a nod or waiting face = FAIL, DUCK note), boring (k_story_6: beats that drag,
   repeats), weak_minutes (k_story_y0: parts kept only for length, what to cut first by r71).
3. Save `c_story_manual.json` (copy `story_sha1`, `beat_sha1`, `structure_sha1`, `first_beat` from the template), then `c_story.py <P>`.
   **Per-beat validity (e2e 2026-11-22; the whole-story sha1 forced 6 full re-reviews):** a beat whose hash changed (its dict:
   phrases, trims, shots, gap_cover, role... + its kept text; `order`/`target_s`/`attempt` ignored) loses ONLY its `sense`
   answer; dead_start stays while the first beat (id + hash) is the same; boring / weak_minutes stay while the story SHAPE
   (beat ids, roles, recap flags, order) is the same. `--prepare` pre-fills every still-valid answer and lists `_to_review`
   (only those need a new read). A legacy manual file without beat hashes is accepted while `story_sha1` matches (hashes are
   then written into it); otherwise it is stale as before.
Automated checks: k_story_0 teaser (exists, 7-15 usable shots, before greeting, ends <= 0:20), k_story_1 greeting says OFTV
(ASR spellings AFTV/OFTB accepted with a "listen" note) and starts <= 0:35, k_story_2 thanks addressed to fans, k_story_3 final
says OnlyFans and is the last beat, k_story_4 balance (section > 3x median = heuristic; > 3 min needs a marker rs60), k_story_5/6
structural parts (opening role, talk-without-words first shot, voiceless > 15 s without a plan, > 45 s talk on one shot),
k_story_7 holes without gap_cover listed for the reader, k_genrekit, k_story_y0 (duplicate takes both used, disallowed phrases),
k_ref_9..14 from story fields peak / title_promise / result / ending+recap+final live shot / attempt|goal_marker / process (NA
with a reason when the video has no such element), extra x_hard (child/unusable shots, foreign/dropped phrases), x_r69 bait
words, x_r121 continuity. Manual checks without the manual file = FAIL.

## Commands
```
S=~/.claude/skills/eb-story/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
$PY $S/story_build.py $P                 # -> 50_build/cache/story/view.md (read it all)
# agent writes 20_plan/story.json (+ missing_parts.md), e.g. via a small generator script using ebio.Project.save(schema="story/1")
$PY $S/story_check.py $P                 # maker validator; exit 1 = errors; readthrough.md + validate.json
# --- critic agent (different agent):
$PY $S/c_story.py $P --prepare           # readthrough + manual template
$PY $S/c_story.py $P                     # -> 40_checks/c_story.json ; tests: --out <scratch dir> (also holds the manual file)
```
Pure Python stdlib + `~/Editor/tools/ebio.py`; runs in < 2 s. No heavy work.

## Gate
c_story PASS (this skill's critic, another agent), then c_accent (accents of the mandatory beats), c_contin (continuity on the
cut), c_dup, c_fresh, c_oftv. Thresholds used: rs8 teaser 7-15 shots; tpl_g_travel teaser <= 0:20, greeting <= 0:35;
cov_g_travel breath 6-15 s; rs60 marker every 1.5-3 min; rs50/k_ref_14 10 s per station; PAD 0.3 s per phrase from the CONTRACTS
edl pads. Heuristics of this skill (not from references, label them as such): balance 3x median, static talk 45 s (FAIL). The brain's
12 s static-talk limit (dv_home_pace / profile d_pace) belongs to the EDL: here a beat with > 12 s of talk on one shot and no
`carried_by` is only a WARN item for the cutter (punch-cut or B-roll, r136); c_seam k_cut_static fails it on the cut and
eb-cutter `fix-static` repairs it.

## Failure handling
r125: the same finding fails twice -> change approach (other phrases, voice-over, graphics), third time -> ask DUCK with the
concrete choice. Missing mandatory beat with material -> build it from other material (r27); without material -> graphic
fallback + honest note (r28, r77 never AI voice). Never invent words.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
Grammar rule = keep speech, correct subtitles (`needs_sub_fix`; corrections in `30_elements/subs/corrections.json` by the subber).
Story beat fields voice, carried_by, trims, gap_cover, recap, contin_exempt, attempt/goal_marker, result_shown_by, process and
top-level opening, ending, peak, title_promise, result, main_idea are in CONTRACTS v2. Re-ran `story_check.py` (0 errors, 25
warnings) and `c_story.py --out /Volumes/CLAUDE/3_Work/scratch/crystallise/story_check` on the scratch story v2: PASS as before,
now `c_story__story.json`, with 3 new WARN items (S03, S18, S19: 20-21 s of talk on one shot -> cutter breaks them).

## Tested on
**Per-beat review hashes, e2e 2026-11-22 `/Volumes/CLAUDE/3_Work/montage/sakura-e2e`:** the legacy manual (story_sha1
9349377af37de573, current) was adopted (7 beat hashes written); c_story --piece story PASS, --piece edl PASS (also after the
fix-static EDL change). Test copy (`/Volumes/CLAUDE/3_Work/scratch/e2e/story_perbeat_test`, story with S03 renamed): only S03
pending ("changed since the last review: S03"), dead_start / boring / weak_minutes and S01/S02/S04/S07 kept; `--prepare`
`_to_review` = ["S03"]. Before the fix the same edit invalidated all 5 beats + 3 whole-story answers.

Sakura Tel Aviv vlog, real analysis copied into `/Volumes/CLAUDE/3_Work/scratch/eb-story/proj` (live project untouched), 2026-11-22:
- story_build.py: 161 English phrases, 829 s. OLD r106 (cut every grammar slip): 72 phrases / 3:38.8 usable. NEW r106 (DUCK
  2026-11-22): 153 phrases / 13:42.5 usable (13:14 without repeated takes); 81 phrases (10:04) now usable as `needs_sub_fix`.
  56 foreign phrases (1:15) stay muted.
- Story v1 (agent): 19 beats, ~11:32, 90 phrases / 8:25 of her voice, all 12 g_travel kit items mapped, 0 errors. Under the old
  rule the same story would have kept only ~3:12 of voice: "Why I flew" 0 s, "First look" 4.7 s, "Last night" 9 s (main idea
  P180 lost) - written in missing_parts.md.
- c_story by a separate subagent on v1: FAIL - sense broken in S04 (unintelligible tail of P142), boring S11/S12/S05 + two
  breaths in a row, ~1-1.5 min weak minutes. Patched only those beats (trim P142 at W00976, S05 -2 lines, S11 to 3 lines, S12 pastry
  to 1 line, one breath removed): v2 18 beats ~10:23, 80 phrases / 7:35 voice. Same critic re-read v2 (story_sha1 aeb92479512a0ca7): PASS (14 PASS, 5 NA, 0 FAIL)
  (`proj/40_checks/c_story.json`). Subtitle notes it raised: AFTV->OFTV, "God's milk"=goat's milk, "Thoma"=shawarma, "invitation"=invention.
- Deliberately flawed test slice (`sakura-test-slice`, no teaser): c_story FAIL on k_story_0 (no teaser), k_story_5 (opens with
  greeting), k_genrekit (0/12 kit), k_ref_12 (no recap/ring, final without live shot) + manual checks missing. Report in
  `/Volumes/CLAUDE/3_Work/scratch/eb-story/slice_check/c_story.json`; nothing written into the slice.
- NOT covered: no EDL of the real story exists yet, so the frame look of the first 3 s (dead start) and EDL-length balance ran only
  on the test slice's hand EDL; "accented" beats are c_accent's job; peak/title/result/attempt/process checks were NA on this
  travel video (code paths not exercised on real data); OFTV in the greeting is an ASR spelling "AFTV" - needs a listen.
