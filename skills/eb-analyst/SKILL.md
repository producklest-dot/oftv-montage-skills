---
name: eb-analyst
description: Analyst stage of DUCK's OFTV editor brain (role `analyst`, pieces raw -> words, shots, profile; gap skill "розбір матеріалу й профіль відео"). Turns a folder of raw clips into 10_analysis/words.json (word-level transcript in raw time, phrases, duplicate takes, flags incl. foreign speech and grammar errors), shots.json (every raw shot described, people/child/brand/private flags, measured shake/sharpness/exposure, usable or dropped with reason) and profile.json (genre, energy, measured speech tempo, mood, humour, material strength, genre kit plan, dial values). Triggers - "розбери матеріал", "аналітик", "зроби розшифровку", "каталог кадрів", "профіль відео", "eb-analyst", first step after `new-project` and before story/cutter work.
---

# eb-analyst  (role analyst: words, shots, profile)

## Purpose
Everything after this stage (story, cutter, subtitles, graphics, sound, critics) works only from the three files this skill
writes. So they must be complete (every clip, every word, every shot), honest (measured where possible, agent-judged where
not, and labelled which is which) and paranoid about hard stops (children, private items, foreign speech, grammar errors).
Scripts do the measuring; the AGENT does the looking and the reading - grammar/sense of phrases and everything visual are
judged by the agent reading the dump and looking at contact sheets, never guessed by a script.

## Reads
- `project.json`, `10_analysis/sources.json` (F01.. raw ids, `path` -> 00_source symlink, `proxy` -> 50_build/cache/proxy/F##.mp4, `vertical`, `dur`)
- raw clips (audio for ASR, always RAW - never the proxy audio) and 1080p proxies (pictures)
- optional: eb-child-guard raw report `40_checks/c_child__shots.json` (CONTRACTS v2; v1 `c_child_raw.json` still read) (flagged spans force child_like on overlapping shots)
- optional: `~/Editor/references/synthesis/dials.json` (genre dial defaults); the old script / DUCK orders for context only

## Writes (only these)
- `10_analysis/words.json`, `10_analysis/shots.json`, `10_analysis/profile.json`
- own cache `50_build/cache/analyst/` (wav/, asr/, metrics/, frames/, sheets*/, phrase_review.json, visual_notes.json,
  profile_notes.json, timing_check.json). Temp: `/Volumes/CLAUDE/3_Work/scratch/eb-analyst/`.
- NOT style_pack.json (motion skill) - this skill only proposes the genre kit in profile.json.

## Steps
0. `eb stage analyst`, `eb piece words|shots|profile`, `eb genre <genre>`; read `~/Editor/cards/lessons.md`.
   r72: find the model folder + script yourself; DUCK's wishes go to profile.duck_wishes. r129: an ambiguous order -> one
   short question, then work.
1. `transcribe.py` (GPU, minutes) - word-level ASR per raw clip, per-segment language id (see script header).
2. `metrics.py` (CPU) - shake / sharpness / luma / clipping / faces per second + hard-cut hints per clip.
3. `sheets.py --every 2` (min 1 frame per 2 s; add `--every 1 --tag dense --only <clips>` for every clip with
   people other than the model, crowds, planes, squares, markets - wherever a child could be).
4. `words_build.py --dump` -> READ every phrase. Write `phrase_review.json`: grammar_ok (DUCK r106: a phrase with a grammar
   mistake is always cut - so be strict: wrong tense/article/agreement/word order that a native viewer notices = false),
   clarity, note, take_of corrections (r99 duplicate takes), extra flags (edge, name, place, brand), word fixes (`fix` =
   spelling/name only, never meaning: r13). Foreign phrases: note what is said if it matters (e.g. she comments in Russian
   - the voice must be muted there). Then `words_build.py` (no flag) writes words.json.
5. `verify_timing.py --n 12` - word timing vs raw audio (energy edges + cut-and-re-listen with another model). Report numbers.
6. LOOK at every sheet (Read tool). For each clip write `visual_notes.json` shots: s/e (split where the content changes:
   talk -> b-roll, camera turned, she walks out), kind, desc, place, people (model/friend/strangers count/
   stranger_faces_clear/child/child_like), lips_visible, brands (name + head_on), private (plate/address/screen/
   religion_politics), model_looks, reads_from_screen, look (outfit/hair/daypart), defects with seconds (finger on lens,
   flare, she adjusts the camera, whip pan, black/blur frames), offtake (r: live moments outside the take - keep if she looks
   good), usable + drop_reason, dup_of. CHILDREN: any child, baby, child-sized/low figure, kid on a poster, blurred small
   body -> child_like true (hard stop, shot dropped, never blurred). If the 2 s sheet shows people you cannot read -> dense
   sheet or full-size frame (`frame.py`) and look again. Unsure = child_like. Sakura lesson: babies in strollers on a
   cafe walkway (F16) were invisible on the 2 s sheet and obvious on a full-size crop - every clip with a walkway,
   crowd, plane cabin or square gets a full-size look at several times, AND eb-child-guard raw mode before the EDL lock.
7. `shots_build.py` -> shots.json (exits 2 and names clips that were not looked at).
8. Write `profile_notes.json` (genre + secondary, energy, mood, humour, strength + why, strongest moments, weak spots,
   genre kit plan per `eb genre`, dial values with reasons, story notes) -> `profile_build.py` -> profile.json.
9. `ebio.py validate <project>`; report counts.

## Commands
```
S=~/.claude/skills/eb-analyst/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
nice -n 10 $PY -u $S/transcribe.py $P            # [--only F01,F02] [--force] [--reclean]; NO --prompt by default (it leaks, see below)
nice -n 10 $PY $S/metrics.py $P --proxy-only
nice -n 10 $PY $S/sheets.py $P --every 2         # dense: --every 1 --tag dense --only F05,F07 ; close look: $S/frame.py $P F16 5.5 6.5 [--crop x,y,w,h]
$PY $S/words_build.py $P --dump > /Volumes/CLAUDE/3_Work/scratch/eb-analyst/phrases.txt   # READ it, write the review (step 4)
$PY $S/words_build.py $P
nice -n 10 $PY $S/verify_timing.py $P --n 16 ; nice -n 10 $PY $S/verify_timing.py $P --n 16 --any
$PY $S/notes_compile.py $P <your_notes_src.py> --sampling "what you sampled"   # compact S(...) notes -> visual_notes.json
$PY $S/sources_patch.py $P --rotation-wrong F39,F40   # only if sheets show sideways pictures in "vertical" clips
$PY $S/shots_build.py $P                          # exit 2 = clips not looked at
$PY $S/profile_build.py $P                        # after profile_notes.json; attaches dials.json genre defaults
$PY ~/Editor/tools/ebio.py validate $P
```
Review file shape (step 4): `50_build/cache/analyst/phrase_review.json` = {"phrases": {"F05@12.34": {"grammar_ok": false,
"note": "...", "take_of": "F05@3.10"|null, "clarity": 0.6, "flags": ["edge"], "drop": true, "hallucination": true}},
"words": {"F05@12.34": {"fix": "Jaffa"}}, "lexicon": {"place": [...], "brand": [...], "name": [...]}}. Keys tolerate a
re-run of ASR (nearest start within 1 s in the same clip). The Sakura review generator is kept as an example:
`/Volumes/CLAUDE/3_Work/montage/sakura-20261121-israel/50_build/cache/analyst/phrase_review_src.py` (+ phrases_dump.txt it maps ids from) and `visual_notes_src.py` (compact visual notes).

## Gate
Analyst output is checked by (maker != critic): c_child (eb-child-guard, hard stop), c_private + c_face (eb-privacy),
c_brand, c_quality (frame quality), c_text (grammar/spelling in words), c_story (take choice). The analyst flags are their
INPUT, not their verdict. Before handing over: every clip has notes (shots_build exit 0), every phrase reviewed
(words.json notes.phrases_reviewed_by_agent = n/n), timing check run.

## Failure handling
r125: same step fails twice -> change method (e.g. ASR: mlx-whisper -> faster-whisper large-v3 CPU; frames: one ffmpeg per
clip instead of per-frame seeks), third failure -> leave the clip out, say so in the report. Never invent words or shots.

## Calibration (measured on Sakura Israel, 2026-11-21)
- shake_pct (metrics.py): tripod talks 0.02-0.15, handheld selfie 0.3-1.0, walking 1-2.5, very shaky 3-9 % of width.
  All 7 shots the agent called "shaky" by eye measured >= 2.0 (SHAKE_FULL = 3.0 -> shake >= 0.66). False positives:
  fast subject motion (courier passing F08, legs F33, whip pans) also scores high - the metric is camera+subject motion.
- lapvar (sharpness): content-dependent (sky/clouds 18-30 while sharp, graffiti 2000+). Weak signal - use only together
  with the agent's look. SHARP_LO/HI 25/400 are a rough map, not a defect threshold.
- histogram "cuts": iPhone clips had no real cuts; every detected cut was a whip pan or exposure jump -> hints only.
- ASR: language-id alone mislabels accented English as Russian (p_en 0.04-0.39 on clean English sentences, e.g. F15,
  F19). Fix used: decode both ways, higher average log-prob wins (accented English kept 6/6 checked; real Russian
  table talk F12 still detected). initial_prompt with place names LEAKED into noise ("shekels, hummus, knafeh") -> removed.
  Silero VAD misses soft words: trimming single words outside VAD punched holes in sentences -> segment-level gate only.
- Word timing (verify_timing.py): vs an independent aligner (faster-whisper small) inside running speech: median
  |start| 40 ms, |end| 20 ms (n=15), 3/15 outliers 360-1000 ms (Whisper stretches a word over a following pause or an
  elongated vowel). Segment-initial isolated words: start median 170 ms EARLY (absorbs leading silence), ends 20 ms.
  Energy-edge method agrees on isolated words only (median 180/245 ms, half of them window-clamped = unreliable in
  street noise); cut-exactly-and-relisten recovered 8/10 isolated and 8/16 running-speech words.
  -> cutter: never trust a stated start blindly at a phrase start; pad and check energy / listen (video-listen).

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
shots_build.py reads the child guard's raw report via `ebio.Project.load_check("c_child","shots")` (`c_child__shots.json`, v1
`c_child_raw.json` still read) - read path checked on the live project (15 flagged files); shots_build itself NOT re-run (it would
rewrite the live shots.json). OPEN for the live Sakura project: 8 flagged child spans (F02 F08 F18 F23 F30 F48 F50 F56) are not
yet dropped in shots.json - re-run shots_build (spans +-1 s) and look again. New critics on your output: c_words, c_profile
(`~/Editor/tools/c_basic.py`); c_profile currently FAILs on dial d_edge without value/why.

## Tested on
Sakura Israel, whole project `/Volumes/CLAUDE/3_Work/montage/sakura-20261121-israel` (88 raw clips, 31.0 min), 2026-11-21/22:
- transcribe.py on all 88 clips (F83 has no audio stream): 3327 s wall on a heavily loaded Mac (load 11-21, shared
  sparsebundle at ~10 MB/s; Python imports alone took 5-10 min per start). Result: 1671 words, 217 phrases
  (161 English, 56 foreign in 21 clips), 7 hallucinated phrases removed ("Good morning" loop, "visit fema.gov",
  "Субтитры сделал DimaTorzok", ...), 6 duplicate takes, 6 word fixes.
- Agent read all 217 phrases: 72 English phrases grammar-clean, 81 with a grammar mistake (cut by r106), rest fragments /
  noise / fillers. Measured tempo 106 wpm (clip p25-p75 94-119).
- metrics.py + sheets.py on all 88 proxies: 974 frames (1 per 2 s) in 49 sheets, every sheet opened by the agent;
  close looks at F05, F07, F16. shots.json: 136 shots, 96 usable, 40 dropped (33 offtake/whip/lens covered, 6 child,
  1 shaky vertical). Children found by eye that the 2 s sheet alone would have missed: F16 baby + strollers (seen only on
  a full-size crop) -> 2 s sampling is NOT enough for crowd/terrace clips; the child detector is mandatory.
- profile.json with dials.json (travel) defaults attached to every dial.
- FAILED / NOT DONE: the automatic child detector run (eb-child-guard child_scan raw, into the analyst cache) was stopped
  after 30 min still loading models (I/O-starved machine) - child flags are the agent's eyes only. Dense 1 fps sheets for
  people-heavy clips were not made for all of them. Brand / plate / screen detection is by eye only (no OCR here -
  eb-privacy does OCR). Speaker separation (her vs the person filming) is not done - foreign lines are flagged, not
  attributed. Lips_visible is set from shot kind, not measured.
