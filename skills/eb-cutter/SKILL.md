---
name: eb-cutter
description: Cutter stage of DUCK's OFTV editor brain (role `cutter`, piece `edl` = THE LOCK, gap skill "нарізка-замок із прив'язкою до слів"). Turns 20_plan/story.json + words + shots into 20_plan/edl.json - A clips bounded by WORD IDS with pads (never timeline seconds), B-roll anchored to a word, cuts snapped to the real speech edge on RAW audio, consecutive phrases of one take joined, talking-head jump cuts hidden by punch-cuts or B-roll, static talk <= 12 s, transitions with a reason per section change, then a fast 540p review proxy for the critics and the lock. Triggers - "нарізка", "різальник", "зроби EDL", "склей по словах", "сховай стрибки", "замкни нарізку", "edl.json", "cutter", "eb-cutter", after eb-story and before sound/colour/subs/gfx.
---

# eb-cutter  (role cutter, piece edl)

## Purpose
The EDL is the first lock: voice, colour, stab, blur, subs, gfx, music and sfx all hang on its clip ids and word ids.
So it must be exact (cuts in real silences, never inside a word, never the same audio twice), stable (word-anchored so a
trim moves everyone downstream without remaking them) and reviewed by critics before the lock. The AGENT makes the edit
decisions (which take, which B-roll, which transition, where a punch goes) looking at frames; the scripts measure,
validate, render the review proxy and keep history.

## Reads
- `20_plan/story.json` (beats, phrases, shots, order), `10_analysis/words.json` (words + phrases + take_of + quality +
  flags), `10_analysis/shots.json` (kind, people, lips_visible, look, usable, child flags), `10_analysis/sources.json`
  (fps, vertical, rotation_tag_wrong, proxy), `10_analysis/profile.json` (dials d_pace, d_motion, d_trans, d_gaps).
- RAW audio (16 kHz mono; reuses `50_build/cache/analyst/wav/F##.wav` if present) - never the proxy audio for cut points.
- 1080p proxies `50_build/cache/proxy/F##.mp4` (pictures, face position, review proxy).
- `40_checks/c_seam.json`, `c_dup.json`, `c_picword.json`, `c_contin.json`, `c_story.json` (critic findings to fix).

## Writes (only these)
- `20_plan/edl.json` (schema edl/1, made_by eb-cutter), `20_plan/edl.lock`.
- `20_plan/word_times.json` (word_times/1, CONTRACTS v2): refined RAW start (`s`) / end (`e`) of every clip-edge word cut_refine
  measured (`method` energy-v1, `clip`); everyone reads it through `ebio.Project.word_start()/word_end()`.
- own cache `50_build/cache/cutter/`: `refine.json` (per-cut report), `wav/`, `vad/`, `history/` (every save),
  `snapshots/` (locked + named), `proxy_parts/`, `review.mp4` + `review.ass` (critics only, NEVER shown to DUCK), `cuts/` (frame pairs).

## Steps
0. `eb stage cutter`, `eb piece edl`, `eb genre <genre>`, `eb numbers`, `eb if склейк|дубл|стрибок|вертикальн|прискор|перехід`;
   read `~/Editor/cards/lessons.md`. Check `edl.lock` (locked -> `edl_tools.py unlock` is a conscious step, re-lock after).
1. Best take per phrase (r39, r99, r100): among `phrases[].take_of` groups take the livelier one if its speech is clean
   (clarity, clean, not drop). **Grammar is NOT a reason to drop or rank** (DUCK 2026-11-22, r106 changed: subtitles are
   corrected instead). Only unintelligible / ruined-voice (r120) / foreign-speech phrases are cut. Voice of one take +
   picture of another only where lips are not visible (`audio_from`, see proposals).
2. Build A clips from story order: `edl_tools.py add` (word ids, pads), silent clips by `--s/--e` raw time. Hard stops
   are validated: child shot -> error (r1, never blur); vertical source needs `vertical` handling (r40/r119:
   vt_frame|vt_outpaint|vt_multi|vt_crop, never black bars / blurred sides); no speed/ramp on speech (r95).
3. `cut_refine.py` - snap every cut to the real speech edge; JOIN consecutive phrases of one take (pause < 1.0 s kept
   whole, both cuts in the middle of the pause -> picture runs on, no jump cut). Read the table: `no_silence` /
   `tight_head` / `tight_tail` = the audio gives no breath there (another phrase runs into it) - listen or change the cut.
4. B-roll (r38, rs12, rs31): `edl_tools.py cover <A clip> --at <word> --dur|--to <word> --f F.. --s ..` - picture of what
   she says, never over something she shows to the camera herself, never a brand head-on (r4), private/child shots
   are refused by validation. In travel: show the place first, then talk (rs12); explanation not >4 s on a static face if
   the footage exists (rs31).
5. `edl_tools.py hide-jumps` - every visible jump cut in talk (same take, time removed, her face in both frames, cut not
   under B-roll) gets a punch-cut (alternate 1.0 <-> 1.25, crop centred on her face via Apple Vision); continuous clips
   inherit the framing (except a deliberate `framing_change` placed by fix-static).
5b. `edl_tools.py fix-static` (e2e 2026-11-22) - breaks every same-framing talk stretch > 12 s BY ITSELF (eb numbers
   glob_refs max_static_talk_s 12, pace_3). A stretch = consecutive visible A pieces of one raw file with speech, punch scale
   ratio < 1.25 (1.0 -> 1.2 read as "barely visible"), no B-roll, no full-screen graphic (overlay graphics do not change the
   framing). Methods, alternating (`--first broll|punch`, default broll): (1) B-roll from shots.json whose desc/place shares a
   word (with a small synonym list: flew -> plane, food -> knafeh/shakshuka...) with a word she says in the stretch; the cutaway
   lands ON that word, 2.5 s (ends on the cut if < 0.5 s of the A clip would be left), never over a graphic placed on her,
   never an already used shot, a child/child_like/stranger-face/brand/private/vertical shot, or a span flagged in
   `40_checks/c_child__shots.json` (+-1 s); both leftover pieces must be <= 12 s. (2) static punch-CUT 1.25 (PUNCH_MAX 1.30 on a
   4K output from a 4K source) at the existing clip boundary or phrase start nearest the stretch middle (>= 3 s from both ends);
   a phrase start inside a clip SPLITS the clip in the middle of the pause (B clips on the second half follow); every clip from
   there to the stretch end flips its own scale 1.0 <-> 1.25. Loops until no stretch > 12 s; prints what is left `unfixed`.
   The cutaway still needs the independent c_picword look (picword_review.json) before the lock.
   Prefer B-roll over a punch when the profile says calm (Sakura d_motion "no punch-ins on her words" means no animated
   zooms - a static punch-CUT is a change of shot size, not a zoom; say so if DUCK disagrees).
6. Transitions (r92, r93, rs16, dv_<genre>_trans): every beat change gets `transition_in` (tr_cut|tr_motion|tr_gfx|tr_mask)
   AND `transition_why`; effects (`fx`) only on section changes, <= sections+2, never over her speech.
7. `proxy_render.py --frames` -> LOOK at `cuts/*.jpg` (both sides of every cut) and at the review proxy around B clips.
8. Hand to critics (maker != critic: a different agent runs `eb-cut-critics`; c_story by eb-story's critic). Fix each finding
   with ONE element change (`retire`, `swap`, `trim`, `punch`, `cover`) -> re-run cut_refine for that clip -> re-render
   (parts cache: only the changed clip renders) -> critics again. r125: same fix fails twice -> another method.
9. `edl_tools.py lock` (refuses with validation errors). After any later change: `unlock` -> change -> `diff` (shows what
   moved without remake and what must be remade) -> `lock`.

## Commands
```
S=~/.claude/skills/eb-cutter/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
$PY $S/edl_tools.py $P show | validate
$PY $S/edl_tools.py $P add --after C003 --f F84 --w-in W01426 --w-out W01432 --beat S01
nice -n 10 $PY $S/cut_refine.py $P [--dry] [--only C005] [--margin 0.20] [--join-gap 1.0]
$PY $S/edl_tools.py $P cover C003 --at W01436 --dur 3.0 --f F30 --s 2.0 --shot R0045
$PY $S/edl_tools.py $P hide-jumps [--dry]          # or: punch C002 [--scale 1.25]
$PY $S/edl_tools.py $P unlock; $PY $S/edl_tools.py $P fix-static [--dry] [--first broll|punch]; (cut critics); $PY $S/edl_tools.py $P lock
$PY $S/edl_tools.py $P set C004 transition_in=tr_gfx "transition_why=place change: location pin covers the cut"
$PY $S/edl_tools.py $P trim C005 --in +1 | swap C011 --f F42 --s 1 --e 4 | move C005 --after C002 | retire C011
nice -n 10 $PY $S/proxy_render.py $P --frames      # 540p review proxy + frame pairs per cut
$PY $S/edl_tools.py $P lock | unlock | snapshot NAME | diff [--against FILE]
```

## Numbers (where each threshold comes from)
- breath margin 0.20 s preferred / 0.10 s minimum around a word: cutting-rhythm skill (normal vlog target gap 0.4-0.6 s,
  half on each side) + filler-removal skill ("never cut closer than 0.1 s to a word").
- join gap 1.0 s: cutting-rhythm "min-gap" for normal talking head (pauses under it are not tightened).
- quiet = within 6 dB of the local noise floor (10th percentile over +-3 s); silence run >= 60 ms (shorter = stop-consonant
  closure inside a word); voiced = floor + 50 % of (97th pct - floor). Measured to work on Sakura home + street clips.
- Whisper phrase starts 0.1-0.3 s early (eb-analyst verify_timing) -> start search biased +0.10 s, window -0.25..+0.35 s.
- static talk max 12 s: `eb numbers` dv_home_pace + Sakura profile d_pace. Punch 1.20: dv_home_motion (120-140 %), lowest
  value because the source is 4K -> 4K output (1.2 = 3200 px upscaled; measure softness if DUCK complains).

## Gate
c_seam, c_dup, c_picword, c_contin (eb-cut-critics, run by another agent) + c_story (eb-story critic) must PASS or have
each FAIL item answered before `lock`. Downstream after lock: c_sync (voice), c_child (child guard on raw >= 2 fps).

## Failure handling
r125 / lesson x_8: the same cut fails a critic twice -> change method (B-roll instead of punch, another take, drop the
phrase if the story holds - r14/r71), third time remove + report. Never patch a rendered file (x_0); the review proxy is
re-joined in one pass from cached per-clip parts (x_1: no stream-copy concat).

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
- All proposals below were ACCEPTED into CONTRACTS v2 (punch, transition_why, fx, refined, audio_from, phrase, edl["retired"];
  the ebio word-placement bug is fixed). Static punch-CUT on speech is allowed; animated zoom on speech only if the profile allows.
- cut_refine.py now writes `20_plan/word_times.json` and guarantees that consecutive A clips of one raw file never repeat a
  source frame (the earlier clip's pad_out is set so its last whole frame ends at the next clip's first frame);
  `edl_tools.py validate` reports any remaining overlap as ERROR. Re-ran on a copy of the slice
  (`/Volumes/CLAUDE/3_Work/scratch/crystallise/cutter_slice`): 18 cuts, 2 joins, 15 refined words, joins C002|C003 and
  C006|C007 gap 0.0 ms (no overlap), validate OK, lock OK; a planted 83 ms overlap was reduced to 0.0 ms by the guard math.
  The live hand-made test slice EDL still has the 83 ms C002|C003 overlap -> validate ERROR until cut_refine runs there.

## Proposals for CONTRACTS.md (history - accepted in v2)
- edl clip fields used: `punch {scale,cx,cy}` (static reframe of an A clip), `transition_why`, `fx {type,frames}`,
  `refined` ("energy-v1"), `audio_from {f,w_in,w_out}` (voice from another take, r100), `phrase` (kept from story).
- retired clips go to `edl["retired"]` (ids never reused) - ebio.timeline() does not know a "retired" flag.
- **ebio.timeline() bug**: a word is placed only if its Whisper start >= the clip's raw start. When cut_refine puts the cut
  AFTER an early Whisper start (true onset later), that word vanishes from `timeline.words` (on the slice: "Right" in C004,
  "Thank" in C008) -> subs/gfx anchored to it break. Fix: place every word with w_in <= id <= w_out, clamp to the clip.
  eb-cut-critics already do this themselves (Ctx.clip_words).
- B clip: ebio derives its raw range from `s` + over.dur; keep `e` informative only.

## Tested on
**fix-static, e2e 2026-11-22 on `/Volumes/CLAUDE/3_Work/montage/sakura-e2e`:** the FINAL had 0:08.90-0:23.22 = 14.3 s of F84 home
talk (C001 1.0, C027 1.0, C002/C003 1.2 - the 1.2 punch read as no change) with only C021 at 0:23. `unlock -> fix-static ->
validate OK -> lock 4a2244fd2714`: B-roll C030 = R0005 (F03 plane takeoff, wing through the window) on W01427 "flew"
("I flew to Israel to Tel Aviv"), 0:19.63-0:21.87, ending on the C002|C003 cut (the first try C029 left a 3-frame sliver of
C002 -> k_seam_3 FAIL -> retired, frame-exact end added). Longest stretch now 10.7 s. Dry runs: `--first punch` = punch C027
1.25 (C002/C003 1.2 -> 1.0) -> longest 6.1 s; split path tested in memory (C001+C027 merged -> split before W01417, punch 1.25,
validate OK). EDL diff: +C030 only, nothing moved. c_picword PENDING on C030 (independent look). NOT tested: punch softness at
4K (no c_quality punch check), a stretch with no matching B-roll and no phrase start (prints `unfixed`).

Hand-made Sakura test slice copied to `/Volumes/CLAUDE/3_Work/scratch/eb-cutter/slice` (49.9 s, 9 A + 2 B clips, F84 F85 F88
home talk, F42 F45 Jaffa, B-roll F30 F09), 2026-11-22:
- cut_refine on 18 cuts: |correction| median 124 ms, max 327 ms (C005 in -327, C008 in +237, C004 in +238, C008 out +273,
  C001 out +150 ...). Every cut checked on an energy plot (`/Volumes/CLAUDE/3_Work/scratch/eb-cutter/cuts.png`). Two joins
  (C002|C003 pause 0.46 s, C006|C007 0.34 s) removed the hand-made 83 ms double-played audio at C002|C003.
  First version clamped cuts to the silence-run start and cut off a breath (C008); fixed by bounding on the neighbour's
  last voiced frame.
- hide-jumps: punch-cuts at C001|C002 (4.13 s removed) and C008|C009 (5.52 s removed), C003 inherited 1.2. Frames
  looked at: the punch reads as a closer shot, joins are invisible.
- critics' loop: c_picword (independent agent) rejected C011 (Benedict breakfast table with logo head-on over "we are at
  the little street cafe and we bought something like this" while she holds up the pastry) -> retired. Final: c_dup PASS,
  c_picword PASS, c_contin PASS, c_seam FAIL on one real item: C001|C002 has 70 ms before "I flew" - P185 "...a little
  crazy" runs into it, the audio gives no breath (cutter flagged it as tight_head too). Not fixed - needs a listen or another cut.
- review proxy: 49.9 s in 10 s wall (all parts), 6 s with cache. Lock, one-word trim of C005, refine, diff: C005 remade
  (voice, stab, blur range), C006-C009 moved -0.900 s, not remade; 1 word cut (W00497).
- NOT tested: vertical clips (validation only), speed ramps, audio_from, real story.json with take choice (the slice has no
  duplicate takes), music-beat cuts (r31/r104 - no music yet), whole video. No listening check (video-listen quota out until
  ~25 Nov): every cut was judged by energy + frames only. Punch softness at 4K not measured.
