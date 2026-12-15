---
name: eb-sub-critics
description: Three subtitle critics of DUCK's OFTV editor brain (gap "критики субтитрів") - c_text "Редактор тексту" (the agent reads the WHOLE subtitle text sentence by sentence for grammar and SENSE in context, names dictionary OFTV/OnlyFans/Jaffa/shakshuka/knafeh, prices with currency, words checked against a second independent transcription, r106 corrections = correct English, her meaning, close to her words, no invention), c_split "Розбивка і темп" (torn names / article+noun / number+unit, reading speed, min duration, orphan words, word shown before it is spoken, every phrase subtitled, one position, readable at 480p, no plate) and c_hl "Підсвітка" (highlight changes colour; highlight in time with the spoken word, measured per word in ms against audio onsets). They measure the RENDERED overlay pixels and RAW audio, not the maker's numbers. Triggers - "критики субтитрів", "перевір субтитри", "граматика субтитрів", "зміст субтитрів", "субтитри зарано", "розірвано Tel Aviv", "підсвітка не в такт", "c_text", "c_split", "c_hl", after eb-subber renders and on every subtitle fix.
---

# eb-sub-critics (c_text, c_split, c_hl)

## Purpose
DUCK found: words recognised wrong and nobody checked the logic of sentences ("met"), "73" without currency, "Tel / Aviv"
torn, subtitles too fast, "she" appearing too early, highlight not changing colour. Maker != critic: nothing here imports
eb-subber code; the critics read what the maker claims (subs.json, style.json, render.json boxes) and MEASURE the
overlay video and the RAW audio themselves.

## Reads
`30_elements/subs/subs.json`, `style.json`, `render.json` (file, band, per-token boxes), `subs.mov` (pixels),
`20_plan/edl.json` + `10_analysis/words.json` (timeline via `ebio.Project.timeline(write=False)`), `10_analysis/sources.json`
+ RAW audio, `names.json` (this skill; THE single names dictionary for subtitles AND graphics - merged 2026-11-22 with
eb-gfx-critics/names.txt; canonical spellings + known wrong forms + currency / price words; eb-subber reads the same file).

## Writes
`40_checks/c_text__subs.json`, `c_split__subs.json`, `c_hl__subs.json` (CONTRACTS v2 names; check/1 via `ebio.Project.check`), `40_checks/c_text_dump.json`,
`c_text_review.todo.json` (template), the agent's `c_text_review.json`, evidence `40_checks/evidence_c_split/` (480p crops
over white / grey), `40_checks/evidence_c_hl/spectro_sample.png`; cache `50_build/cache/eb-sub-critics/` (timeline
audio, onsets, 2nd-ASR texts).

## Steps
1. `eb critic c_text`, `eb critic c_split`, `eb critic c_hl` (all listed checks appear in the outputs; ids k_text_0..4,
   k_text_y0, k_ref_28 / k_split_0..4, k_ref_25, k_ref_26, k_ref_27 / k_hl_0, k_hl_1).
2. `c_split.py <P>` and `c_hl.py <P>` (automatic). LOOK at `evidence_c_split/*_480_*.png` (readable at 480p? contour?
   plate?) and `evidence_c_hl/spectro_sample.png` (is the lime "onset" line really where her word starts? if the critic's
   onset is wrong, say so instead of failing the maker).
3. `c_text.py dump <P>` -> read EVERY sentence as a viewer: SAID (as heard) / SUBTITLE / 2ND ASR + flags. Fill the
   template: for each sentence `meaning` (your paraphrase - if you cannot paraphrase it, sense is bad), grammar, sense,
   close (corrected sentences: still her words?), invention; answer every RESOLVE flag (start the answer with "fix" if the
   subtitle is wrong; write "doubt" when you keep something uncertain - it is flagged for DUCK). When a word is in doubt,
   get a third opinion (mlx large-v3 on that span, command below). Save as `c_text_review.json` -> `c_text.py verdict <P>`.
   The agent writing the review must NOT be the one who wrote corrections.json.
4. Hand the FAIL items (atom = cue id, tl) to eb-subber (`subs_patch.py`) and re-run.

## Commands
```
C=~/.claude/skills/eb-sub-critics/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
nice -n 10 $PY $C/c_split.py $P
nice -n 10 $PY $C/c_hl.py $P
nice -n 10 $PY $C/c_text.py dump $P        # read, fill 40_checks/c_text_review.todo.json -> c_text_review.json
nice -n 10 $PY $C/c_text.py verdict $P
# 3rd opinion on one span (raw file, seconds):
$PY -c "import mlx_whisper,subprocess,numpy as np;f,s,e='<raw>',9.6,11.6;x=np.frombuffer(subprocess.run(['ffmpeg','-v','error','-ss',str(s),'-t',str(e-s),'-i',f,'-ac','1','-ar','16000','-f','f32le','-'],capture_output=True).stdout,np.float32);print(mlx_whisper.transcribe(x,path_or_hf_repo='mlx-community/whisper-large-v3-mlx',language='en')['text'])"
```

## Measuring methods and thresholds (sources)
- On-screen cue spans: overlay band decoded at 1/4 resolution; runs of identical glyph masks (alpha > 128) = one cue on
  screen. Count must equal the number of cues (extra = leftover/ghost, fewer = missing).
- Audio onset (critic's own, critlib.Proj.onsets): RAW source around each word, mel-band energy (80-5000 Hz); only
  words that follow a pause >= 150 ms (stop-consonant closures inside words last 50-120 ms) get a time: first frame
  >= floor + 15 dB after the pause, backtracked to floor + 8 dB. Others = "unclear", not measured (count reported).
  (2026-11-22) A BREATH before the word is skipped: segment unvoiced (mel >= 2 kHz >= mel < 900 Hz), >= 12 dB weaker than
  what follows, ended by >= 50 ms below floor + 8 -> onset = the next rise ('Thank' F88: inhale 5.02-5.28, word 5.40).
  Onsets are mapped to the timeline through the CLIP (raw in-point), not the Whisper start - a word whose Whisper start
  lies before the clip in-point was clamped and every onset of it was early by the difference (Thank: 180 ms).
  A spectral-flux onset picker was tried first and rejected after looking at spectrograms (it landed on consonant
  bursts inside words, 200-400 ms late).
- c_split: 42 chars x 2 lines, 17 / 21 cps, 0.8 s min, 6 s max (old engine caption_qa.py; Netflix English TTSG);
  early = cue appears > 0.20 s before its first word's onset (= the old engine's own maximum pre-roll), warn > 0.10;
  first words without a clear onset fall back to the Whisper start (Whisper is early -> lenient, said in the evidence);
  bottom edge spread > half the font size = position jump; 480p: line height >= 3.5 % of H (first value: the Sakura
  4.6 % pack passes, small "RbWHV-like" caps would fail - calibrate), dark halo / fill ratio >= 0.15, plate = alpha
  >= 250 over > 60 % of the text box (shadow alpha stays below 250).
- c_hl: token box colour = mean of the bright opaque glyph core; highlight state = closer to style.highlight than to
  style.colour; both states must be seen and differ >= 40 RGB. Timing thresholds ITU-R BT.1359: median offset must lie
  within detectability (-125 ms early / +45 ms late); a word outside acceptability (-185 / +90) is an item; FAIL if > 20 %
  of measured words are outside.
- c_text: 2nd independent ASR = faster-whisper medium int8 CPU on each cue's timeline audio span (different model family
  from the analyst's mlx large-v3-turbo); content-word disagreements must be resolved by the agent; names: wrong forms
  from names.json = FAIL, flagged name/place/brand words not in names.json = resolve; price = a number in a cue with a
  price word ("cost", "paid"...) or a price-flagged word and no currency word/symbol = FAIL; corrections (text != said):
  numbers not said = FAIL, similarity < 0.6 or content words not said = resolve; stale review (subs text changed) = FAIL.

## Gate
All three PASS (warns looked at) before eb-acceptance; c_text's `doubt` items go into delivery notes for DUCK.

## Failure handling
A critic method that disagrees with what the agent sees on the spectrogram / frame is reported as a critic doubt, not as a
maker failure. Same check failing twice on one cue -> eb-subber changes method (r125). Two identical tool failures -> stop
and ask (x_8).

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
Reports are `c_text__subs`, `c_split__subs`, `c_hl__subs` (ebio.check). Re-ran c_split on a slice copy: PASS, same numbers.

## Tested on (2026-11-22)
- Sakura test slice (49 s, 15 cues): c_split PASS (max 12.9 cps, shortest 2.05 s, appear vs onset median +7 ms, worst 47 ms
  early, 102/102 words covered, bottom spread 24 px, line height 3.8 % H, plate coverage 0.38); c_hl PASS (102/102 tokens
  change colour; 13 measurable words: median -12 ms, mean |err| 61 ms, p90 130 ms, worst -372 ms; 2 warns are real maker
  misses confirmed on the spectrogram); c_text PASS after the agent read 9 sentences and resolved 11 flags (2nd ASR
  hallucinated "welcome to my channel" and "weeds" - refuted by a 3rd ASR; "goat's" kept as DOUBT).
- Planted defects in a scratch copy (`/Volumes/CLAUDE/3_Work/scratch/eb-sub-critics/planted`): wrong-sense word "Right now
  we met the little street cafe" -> c_text FAIL (2nd ASR "are at" + "not her word" automatically, sense bad by the
  reader); cue Q013 shifted 0.4 s early -> c_split k_split_4 FAIL (measured 325 ms before the onset) and c_hl FAIL (-325 /
  -355 ms); torn name "to Tel" | "Aviv." -> c_split k_split_0 FAIL (name split) + k_split_3 FAIL (single-word cue). All 3 caught.
- r106 grammar test (scratch grammar_test, 73-shekel takes F16/F19): c_text PASS with k_text_y0 similarity 0.95/0.95/0.75;
  "...cost me 73." (currency removed) -> k_text_4 FAIL.
- Runtime on the slice: c_split ~60 s, c_hl ~70 s, c_text dump 1-3 min (medium model load), under load 3-19.
- NOT covered: only ~13 % of words are measurable for highlight timing (pause-preceded); words in running speech are not
  timed by the critic. Grammar/sense is the agent's judgement (no grammar engine installed). Q&A check untested (no Q&A
  cues). Composite readability over the real picture is the agent's look at subs_preview sheets, not automated here;
  ghosts / card over subtitles in the FINAL = eb-screen-critics c_onetext.
- Fix round 2026-11-22 (sakura-e2e): c_hl FAIL -> PASS. Critic side: breath skip + clip-based timeline mapping (above);
  maker side ('else', 'For' breath) in eb-subber. c_split PASS, c_text PASS after the re-render. names.json schema
  names_dict/2: +17 names from the gfx list (LISA/Mona/VICKY/QUEENVICKY/MALIKA/Lana/Megan, Yafo as its own name - no longer a
  wrong form of Jaffa, Tel Aviv-Yafo, Jaffa Clock Tower, Old City, Dizengoff Square, Sarona, Shuk, Shabbat, Shalom, White City).
  Onset cache file renamed onsets_v3_* (old caches ignored).

