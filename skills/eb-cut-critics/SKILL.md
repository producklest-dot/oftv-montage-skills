---
name: eb-cut-critics
description: Four critics of the cut (EDL) in DUCK's OFTV editor brain, gap skill "критики нарізки (склейки, дублі, картинка = слова)" - c_seam "Критик склейок" (clipped word at a cut, no breath pause, jump cuts hidden or not, 1-3 frame flashes, too-short pieces, zoom in-out ping-pong, transitions with a reason, speed on speech, take seams, effect-transition rules, plus static talk > 12 s and pace per minute vs dials), c_dup "Критик дублів" (phrase twice, same take twice, same cutaway twice, word doubled at a seam, best take), c_picword "Картинка = слова" (B-roll shows what she says - judged by a separate looking agent from per-clip sheets) and c_contin "Критик безперервності" (outfit/hair/daypart/light inside a section). Each writes 40_checks/<critic>.json with atoms and timeline positions. Triggers - "критики нарізки", "перевір склейки", "перевір дублі", "картинка = слова", "безперервність", "c_seam", "c_dup", "c_picword", "c_contin", after eb-cutter and before the EDL lock; again on the final for c_seam/c_contin.
---

# eb-cut-critics  (c_seam, c_dup, c_picword, c_contin)

## Purpose
Catch every cut defect DUCK has already complained about (clipped word on a transition, "street -> home seam is clumsy",
panorama flashing for an instant, zooms back and forth on the pancakes, "vibes" said twice, a worse take in the video,
a shakshuka sticker over salad talk) BEFORE the EDL is locked. Maker != critic: these scripts share no code with
eb-cutter (own energy measure on RAW audio, own frame grabs and crops, own word placement), and picture-vs-words is
judged by a DIFFERENT agent than the one who cut.

## Reads
`20_plan/edl.json` + `ebio.timeline()` (frame-accurate clip positions), `10_analysis/words.json` (words, phrases,
take_of, quality, flags), `shots.json` (kind, people.model, lips_visible, look), `sources.json`, `profile.json` (d_pace),
`20_plan/story.json`, RAW audio (own 16 kHz cache), 1080p proxies, `30_elements/gfx|inserts` (if they exist).

## Writes (only these)
`40_checks/c_seam__edl.json`, `c_dup__edl.json`, `c_picword__edl.json`, `c_contin__edl.json` (CONTRACTS v2 names; check/1 via `ebio.check`; items carry `atom`,
`tl`, `problem`, `rule`; `doubt: true` = an agent must look/listen). Own cache `50_build/cache/cut-critics/`: `wav/`,
`seam/` (frame pair per cut + `cuts.json` with all measurements), `picword/` (sheets), `picword_review.json` (verdicts of
the looking agent), `contin/` (her frame per visible clip).

## Steps
0. `eb critic c_seam|c_dup|c_picword|c_contin`, `eb numbers`, `eb genre <genre>`.
1. `c_picword.py <p> --sheets-only` -> give the sheets to a DIFFERENT agent (not the cutter). It opens every
   `picword/C###.jpg` (3 frames + the exact words said under the B clip + shot descriptions) and `explain_C###.jpg`, then
   fills `picword_review.json`: clips.<id> = {match, organic, why}; explain.<A clip> = {ok, why}. Rules it judges by:
   shows what she says (r38), does not hide what she is showing herself, organic (same place/day/mood), brand head-on
   = note r4. A B clip without a verdict is a FAIL ("nobody looked").
2. `run_all.sh <p>` (or each script). Read every FAIL and every `x_doubt` item.
3. LOOK: open `seam/cutNN_*_a.jpg` / `_b.jpg` for every cut flagged or near a threshold (face ratio 1.1-1.25), and
   `contin/` per section. Listening is needed for `x_doubt` audio items (video-listen) - say so if it was not done.
4. Hand findings to the cutter (one element per fix); re-run after the fix. On the final render re-run c_seam (tr_gfx,
   effect transitions) and c_contin.

## Checks implemented (all ids from `eb critic`)
c_seam - k_seam_0 clipped word: RAW energy in the 30 ms inside each cut vs voiced level (floor + 50 % of floor..peak)
+ word-span rule (Whisper word END > 0.10 s after the cut, or first word over before the clip starts); joins skipped
(contiguous audio). k_seam_1 breath: silence from the cut to her last/first voiced frame >= 80 ms each side and >= 250 ms
in total. k_seam_2 / k_seam_x0 jump: her face in both frames (Apple Vision), same take or colour-histogram corr > 0.80,
face size ratio within 1/1.15..1.15 and centre shift < 10 % width -> jump; hidden if a B clip covers the cut
(k_seam_x0 FAIL only for uncovered ones). k_seam_3 flash: visible piece (A cut by B) <= 3 frames. k_seam_4 piece < 0.35 s.
k_seam_5 ping-pong: punch held < 3 s between two lower scales of the same take. k_seam_6: transition_in in the
allowed set; tr_gfx without a graphic -> doubt (re-run on final). k_seam_y0: every section change has transition_in +
transition_why. k_seam_y1: speed/ramp only without speech; ramp step > x8 per second = jerky. k_seam_y2: cut between two
takes of one phrase must be covered; audio_from over visible lips. k_ref_30..33: effects only at section changes,
<= sections + 2, same effect <= 4, never over speech (+-0.3 s), dissolve <= 6 frames. HARD k_cut_static (e2e
2026-11-22, replaces x_static_talk; not yet in brain.json - librarian adds it): longest stretch of the SAME FRAMING while
she talks: consecutive visible A pieces of one raw file with speech (shot with the model, or no shot = assumed her),
punch scale ratio < 1.25 (PUNCH_VISIBLE: 1.0 -> 1.2 read as "barely visible"), no B-roll, no full-screen graphic
(gfx spec layer full / fullscreen / pos.zone full; graphics are placed from 30_elements/gfx/G##/spec.json anchors, read-only).
Overlay graphics (name tag, fact card) do NOT change the framing. > 12 s = FAIL, route eb-cutter `fix-static`. x_events (WARN):
visual events (B-roll start, framing change, graphic start) per minute vs glob_refs 2-4/min; a talk gap > 30 s without any
event = warn item. Items with severity warn / doubt no longer fail a check (WARN = PASS + warn:true). x_pace (picture changes per minute vs profile d_pace; < half target =
FAIL; rs11 same pace +-15 % for 4 minutes; rs2 last minute >= half median; dv_travel_len last 2 min >= 8/min - the last
three need >= 2-4 min of video).
c_dup - k_dup_0 same phrase id / take_of root twice, or >= 4 identical words covering >= 80 % of the shorter clip;
k_dup_1 overlapping raw ranges of one take (> 1.5 source frames); k_dup_2 same B footage twice (file+range or shot), or
B repeating an A range; k_dup_3 last word of outgoing == first word of incoming, or the next word leaking into the pad;
k_dup_4 an unused take of a used phrase is clean and >= 0.10 clearer (grammar ignored: DUCK 2026-11-22);
k_dup_y0 audio_from over visible lips.
c_picword - k_picword_0 / k_picword_3 agent verdicts per B clip (manual: agent looks at the sheet); k_picword_1 same
footage in neighbouring inserts within 5 s; k_picword_2 sticker text vs words (needs gfx); k_picword_y0 AI insert
depicts_model; k_ref_20 uncovered talk > 4 s whose words match usable b-roll descriptions -> agent decides from an
explain sheet; k_ref_21 numbers on graphics need facts[]; k_ref_22 first appearance of a dish/animal needs a name card
(handoff list for motion until gfx exist); k_ref_23 stock/AI insert confirmed by the agent; k_ref_24 uncovered talk
> 40 s; k_ref_62 exhibition/cars only.
c_contin - per section, clips with her in frame: shots.look outfit/hair (free text: equal, contained or >= 60 % word
overlap) and daypart must match; measured luma of the central 60 % of a mid frame, jump > 0.15 = light jump;
k_contin_2 any look change must sit on a section boundary. Missing look text = doubt (agent looks at `contin/`).

## Commands
```
S=~/.claude/skills/eb-cut-critics/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
nice -n 10 $PY $S/c_picword.py $P --sheets-only     # then a DIFFERENT agent fills picword_review.json
$S/run_all.sh $P                                    # c_seam, c_dup, c_picword, c_contin
nice -n 10 $PY $S/c_seam.py $P                      # single critic
```

## Numbers (sources)
3-frame flash: brain k_seam_3 label. 0.35 s: rs13 (shortest sanctioned piece). 80 ms / 250 ms: filler-removal (0.1 s,
minus 20 ms for frame quantisation) and cutting-rhythm (snappiest target gap 0.25 s). Punch 1.15: dv_home_motion punches
are 120-140 % - a face change under 15 % reads as the same shot. 3 s punch hold: rs1. 12 s static talk: glob_refs max_static_talk_s,
pace_3, dv_home_pace + profile d_pace; 1.25 visible punch: e2e looking agent judged 1.2 invisible; 30 s event gap: 2/min evenly. 4 s / 40 s: k_ref_20 / k_ref_24. Luma 0.15: measured on this slice (same room / same day takes vary up
to 0.10) - not calibrated on a real daypart jump. Histogram corr 0.80: on the slice same-room cuts measured 0.91-0.98,
home vs Jaffa 0.10-0.11.

## Gate
These four ARE the gate for the EDL lock (with c_story). A FAIL goes back to eb-cutter; a `doubt` item needs an agent
look or listen before the lock.

## Failure handling
Vision/ffmpeg error on a cut -> that cut is reported as FAIL with the error as evidence (never silently skipped). r125:
a check that crashes twice -> run it by the manual procedure (frames from `seam/`, the agent's eyes) and say so.

## Tested on
**k_cut_static, e2e 2026-11-22 `/Volumes/CLAUDE/3_Work/montage/sakura-e2e`:** old x_static_talk PASSed the cut (longest 10.5 s:
it broke the run at the 1.2 punch). New check: FAIL "same framing 14.3 s (0:08.90-0:23.22) C001,C027,C002,C003" = exactly the
looking agent's finding (0:09-0:23). After eb-cutter fix-static (+C030 plane B-roll on "flew"): PASS, longest 10.7 s;
x_events 19 events / 60 s, longest talk gap 9.3 s. Full run after the fix: c_seam PASS, c_dup PASS, c_contin PASS,
c_picword FAIL = C030 not looked at yet (needs the independent agent; sheet `picword/C030.jpg`).

Same slice as eb-cutter (`/Volumes/CLAUDE/3_Work/scratch/eb-cutter/slice`, 49.9 s, 8 cuts), 2026-11-22:
- Hand-made EDL: c_dup caught C002|C003 playing F84 13.667-13.750 twice (83 ms). Refined EDL: independent measurements
  agree with the cutter: C001|C002 head 70 ms (k_seam_1 FAIL - real, unfixed), other cuts tail 210-355 ms / head 120-745 ms;
  jump test: punch-cuts measured face x1.23 / x1.22 (hidden), joins x1.01 / x1.02 continuous, C004|C005 (two Jaffa shops,
  same wall) x0.82 + 15 % shift = a real change of shot, not a jump; C007|C008 x0.78.
- c_picword: separate agent judged C010 match (Jaffa streets under "the city, streets"), C011 no match (Benedict table,
  logo head-on, over the street-cafe line while she shows the pastry) -> cutter retired C011; C004/C005 talk on her face
  judged ok (she shows the food herself). c_contin PASS (S01-S04 consistent; luma 0.34-0.49).
- Planted defects in a copy (`slice_neg`): caught clipped word (energy at C006 end; word-span rule at C004 end, added
  after the first run missed it - energy alone found only "no breath"), missing breath, jump cut C009|C012, 3-frame flash
  C013, ping-pong punch 2.2 s, phrase twice + same take twice. Not planted / untested: same cutaway twice, word doubled at
  a seam, effect transitions (no fx field anywhere yet), speed ramps, audio_from, stickers/inserts/numbers (no gfx yet),
  pace waves (needs >= 4 min).
- Speed: c_seam 1-2+ min on the loaded Mac (RAW audio extraction from 4K MOVs dominates the first run; Apple Vision per
  cut); the others 10-40 s.
- Limits: no listening (video-listen quota out) - "clipped word" is energy + Whisper ends; low-SNR street audio can hide a
  soft consonant. Jump test needs a detectable face (profile/back-of-head shots fall back to "no faces" = not tested;
  see `cuts.json` faces count). The visual parts of c_picword are agent judgement by design.
