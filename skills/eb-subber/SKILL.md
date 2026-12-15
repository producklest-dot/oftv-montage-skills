---
name: eb-subber
description: Subtitler stage of DUCK's OFTV editor brain (role `subber`, piece `subs`, gap "субтитри як окремий шар"). Builds burned-in English subtitles as their own transparent overlay layer for the assembler - cues made of WORD IDS (no seconds stored; timing derived from the EDL timeline at render time), corrected English per r106 (her grammar mistakes stay in the voice, the subtitle is correct English as close to her words as possible, original kept as `said`), cue/line splitting by meaning in code (never a torn name / article+noun / number+unit, 2 lines x 42 chars, reading speed, no orphan word), one fixed position, outline + shadow (never a plate), word highlight on the real spoken word times (Whisper starts refined on RAW audio), one-cue patch that re-renders one chunk. Triggers - "субтитри", "субтитрувальник", "зроби субтитри", "виправ субтитр", "підсвітка слів", "subs.json", "eb-subber", after the EDL lock (+ voice) and before graphics.
---

# eb-subber (role subber, piece subs)

## Purpose
DUCK's rules: subtitles burned in only (r52, no .srt deliverable), correct English (r13, r106), ONE position for the whole
video, no filled plates (G6; outline/shadow, rs74), highlight / emphasis / case / emoji by video profile (d_subs), they
stay when a big card is shown (r64/r21: the card moves, never the subtitles), once started they run on every phrase to the
end (rs73), readable on a TV and at 480p (rs74). History this skill exists to prevent: subtitles checked "by sound, not by
sense" (a wrong word "met"), leftover old subtitles under new ones (one overlay, regenerated as a whole file), words
appearing early (cue starts at the refined onset of its first word, never before).

## Reads
- `20_plan/edl.json` + `10_analysis/words.json` via `ebio.Project.timeline(write=False)` (never writes timeline.json)
- `10_analysis/style_pack.json` (`subs` block, palette), `10_analysis/profile.json` (`dials.d_subs`)
- `10_analysis/sources.json` + RAW audio (`00_source/`) for onset refinement; `20_plan/word_times.json` or word `s_ref`
  (cutter's refined starts) are used first when present
- `~/.claude/skills/eb-sub-critics/names.json` = THE single names dictionary (subtitles AND graphics; merged 2026-11-22 with
  the gfx critics' old names.txt; multi-word names never split). Edit only that file.
- `library/fonts/` (font file from the style pack, variable weight)

## Writes (only `30_elements/subs/`)
- `subs.json` (subs/1): cues `{id, w[spoken word ids], said, text, lines, emph, tok[{t, a(anchor word), e}], phrase, corrected, clip}`
  + `retired`, `rules`, `edl_sha1`. NO seconds.
- `style.json` (subs_style/1): font, weight/emph_weight, size_pct_h, baseline_y_pct, colour, highlight, outline, shadow,
  plate null, case, hl_mode, emph_flags, emoji, max_lines/chars, `position{y0,y1,y0_px,y1_px,baseline_px,size_px}`
  (eb-motion / eb-screen-critics read `position.y0/y1` as the subtitle band).
- `corrections.json` (subs_corrections/1, written by the AGENT): `phrases{P041:{text,why}}` (sentence-level r106
  corrections; key may be a word span "W00194-W00203") and `words{W00501:{t,why,evidence}}` (recognition fixes).
- `onsets.json` (raw-time refined word starts + method; raw time is allowed by CONTRACTS).
- `subs.mov` = THE OVERLAY: full frame at edl size/fps (3840x2160 60 fps for Sakura), QuickTime Animation (qtrle, argb,
  lossless straight alpha), frames == timeline frames. Assembler: overlay at 0:00 on top of everything, no scaling.
- `render.json` (subs_render/1): file, codec, frames + frames_ok, band, chunk list, per-token boxes (px) and DERIVED cue /
  highlight frames (build artefact for critics, invalid when `source_hash` changes).
- caches `_states/` (one PNG per visual state, band only) and `_chunks/` (one intra-coded chunk per cue / blank gap).

## Steps
1. `eb stage subber`, `eb piece subs`, `eb if субтитр`, `eb genre <genre>` (d_subs value), `eb recipes субтитр`.
2. `subs_build.py <P> --dump` -> READ every used sentence (SAID, grammar flag, analyst note, low-confidence words).
   Write `corrections.json`: every phrase with grammar_ok=false gets a corrected sentence (r106: correct English, her
   meaning, as close to her words as possible, no invented facts; keep her words where they are correct - e.g.
   "national Israel money" -> "Israel's national money", not "...currency"); recognition errors get a word fix WITH
   evidence (2nd ASR, sense). Unsure word -> second opinion: faster-whisper medium / mlx large-v3 on that span (see
   eb-sub-critics) + sense; still unsure -> keep and mark it for DUCK. `subs_build.py` exits 3 while a grammar_ok=false
   phrase has no correction.
3. `subs_build.py <P>` -> subs.json + style.json + onsets.json; prints cues with derived times and cps.
4. `subs_render.py <P>` -> subs.mov + render.json (reuses unchanged chunks).
5. `subs_preview.py <P>` -> quick 1080p60 composite from proxies (scratch) + frames before/at the highlight switch of 12+
   words, 1080 and 480p sheets. LOOK: right word coloured at that frame? readable at 480p on bright and busy shots?
   bottom line at the same height everywhere? nothing on her face? (agent's manual check, write a one-line verdict).
6. Hand over to eb-sub-critics (c_text, c_split, c_hl - a DIFFERENT agent judges c_text) and eb-screen-critics c_onetext.
7. Fix = `subs_patch.py <P> Q008 --text "..." --why "..."` (one cue, one chunk re-encoded), then re-run the critics.

## Commands
```
S=~/.claude/skills/eb-subber/scripts; PY=~/Apps/_venvs/engine/bin/python; P=<project>
nice -n 10 $PY $S/subs_build.py $P --dump          # read, then write 30_elements/subs/corrections.json
nice -n 10 $PY $S/subs_build.py $P [--restyle] [--allow-uncorrected]
nice -n 10 $PY $S/subs_render.py $P [--codec qtrle|prores] [--expect Q008] [--out test.mov]
nice -n 10 $PY $S/subs_preview.py $P [--n 12] [--out DIR] [--no-render]
nice -n 10 $PY $S/subs_patch.py $P Q008 --text "It's ice cream with goat's milk" [--lines "a|b"] [--why "..."]
```
Test hook (planting defects for critic tests only): cue field `test_shift_s` shifts a cue; subs_render refuses it unless
`EB_SUBS_TEST=1`.

## How it works (rules in code, numbers and where they come from)
- Used words = A-clip words inside w_in..w_out, timeline order; English only; filler/foreign words never subtitled.
- Text: per phrase, correction (if whole phrase used) else words with subber fix > analyst fix > ASR, with punctuation.
  Corrected tokens are aligned to spoken words (difflib): equal -> 1:1; replaced -> proportional; inserted -> previous
  word; a moved word ("Israel's") takes the time of its own spoken word (stem match), so it is never highlighted before
  she says it; dropped spoken words ("for" in "cost for me") extend the previous highlight.
- Splitting (`subs_build.split_run`, DP per clip): max 2 lines x 42 chars, 17 cps wanted / 21 hard, min 0.8 s, max 6 s
  (old engine caption_qa.py + Netflix English TTSG); every cue costs 12 (fuller cues), 2 lines +10, > 4 s +8/s
  (karaoke cues longer than ~4 s are hard to follow - chosen on this test), single-word cue +80, < 20 chars +10;
  breaks: protected pair = forbidden (names dict multi-word, consecutive capitalised name/place/brand words, determiner
  + next word, number + unit/currency); line ending on a function word +30; sentence end -20, comma -8, before
  and/but/because/pronoun -4, inside a phrase +20 ("street | cafe", "city | streets"); pause >= 0.55 s -15 (old engine PAUSE).
- Timing (render time, `sublib.cue_timing`): cue start = refined onset of its earliest word; end = max(last word end +
  0.3, start + 0.8), <= start + 6, cut at a picture cut once its words are over, gap < 0.2 s to the next cue closed.
  Highlight: each spoken word lights from its onset to the next word's onset (voice order), last word until end + 0.15 s,
  every word >= 4 frames (MIN_HL 67 ms). Frames = round(t * fps).
- Onset refinement (`sublib.energy_onsets`, RAW audio, band 150-4000 Hz RMS, 5 ms hop): a) start in silence -> first
  rise; b) start in the decaying tail / running-on sound of the previous word, then a >= 120 ms pause within 250 ms ->
  rise after it (Whisper stretched the word over the pause); c) start inside sound but a rise from silence <= 200 ms
  earlier -> that rise (Whisper late); d) (2026-11-22) span glued to the previous word (prev end == this start, span
  >= 0.45 s) holding more voiced segments (runs >= thr split by >= 90 ms below thr) than the word's syllables -> start of
  the last n_syll segments ('else' 13.44 -> 13.79, Whisper put the tail of 'something' on it; acronyms = 1 syllable per
  letter); e) (2026-11-22) BREATH skip: the found start opens an unvoiced (2-7 kHz >= 150-900 Hz) segment >= 12 dB weaker
  than what follows and ending in >= 50 ms silence -> the next rise ('For' 7.08 -> 7.515, F85 'Thank' 7.78 -> 8.335).
  Each case verified on spectrograms / band envelopes of this slice. onsets.json version ONSET_V = 7.
- Render: Pillow (variable-font weight via axes, Gaussian shadow, per-word colour, stroke contour) -> one PNG per
  state; ffmpeg builds each cue chunk from a frame-exact symlink sequence, pads to full frame; chunks joined with concat
  -c copy (intra-coded codec, frame count verified with ffprobe).
- Engine choice: libass (ass filter) was rejected without a render test because it cannot select a weight instance of a
  variable font (Rubik[wght]) and quantises to centiseconds; Pillow states give exact weights and frame-exact switches.
  Codec measured on this slice: ProRes 4444 = 1430 MB / 270 s for 49 s (load 19); qtrle = 176 MB / 39 s (states cached)
  -> qtrle is the default (lossless, 8x smaller). `--codec prores` stays available.

## Gate (maker != critic)
c_text, c_split, c_hl (eb-sub-critics), c_onetext (eb-screen-critics: ghosts, one position, card over subs), c_stylec
(one subtitle font for the video), c_accent (rs72 hook words if used). Graphics must avoid `style.position` band (r21, r64).

## Failure handling
r125: a cue failing the same critic twice -> other method (re-split by hand with `--lines`, shorten per r24, re-check the
word by a 3rd ASR); third failure -> report to DUCK with the timecode. Two identical tool failures -> stop and ask (x_8).
Never edit subs.mov by hand; never store seconds in subs.json.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
All proposals accepted: cue fields said/tok/corrected, corrections.json (mandatory for needs_sub_fix phrases), subs.mov + render.json
as THE overlay, style.json position{y0,y1} = subtitle band, `20_plan/word_times.json` (now written by eb-cutter cut_refine; read
first by sublib.word_times). eb-assembler now uses subs.mov when current (verified with `assemble.py --explain` on the slice).
Not re-run (no code change in this skill).

## Tested on (2026-11-22, Mac mini M4 shared with other agents, load 3-19)
- Sakura hand-made test slice `/Volumes/CLAUDE/3_Work/montage/sakura-test-slice` (49 s, 9 A clips + 2 B clips, 102 used
  words): 15 cues (1 two-line), 2 corrected (AFTV->OFTV brand fix; "God's milk"->"goat's milk" recognition fix - DOUBT:
  2 of 3 ASRs hear "God's", kept by sense, for DUCK to confirm at ~0:24), punctuation correction of P187. Max 12.9 cps,
  shortest cue 2.05 s. Overlay 2934/2934 frames, 3840x2160 60 fps, 177 MB.
- Onsets: 63 of 102 Whisper starts moved (rise 19, after_pause 10, earlier 34). Measured by c_hl (independent pause-aware
  onset, 13 measurable words): highlight - onset median -12 ms, mean |err| 61 ms, p90 130 ms; 11 of 13 within BT.1359
  acceptability; 2 misses remain ("else." -372 ms, "this." +144 ms - two refinements tried, not fixed). Raw Whisper starts
  on the same words: median -100 ms, mean |err| 195 ms. Cue appearance vs first-word onset (c_split): median +7 ms, worst
  47 ms early.
- Looked at frames before/at the switch for 12 words (sheet_1080/480): correct word coloured on the switch frame,
  position constant, readable at 480p. Weak spot seen: the accent blue (#747ff8) is low-contrast on white/bright
  backgrounds (menu shot 0:16.7) - outline keeps it legible but a brighter highlight tint would read better.
- r106 test on real grammar-mistake phrases (scratch `/Volumes/CLAUDE/3_Work/scratch/eb-subber/grammar_test`, F16 P035 +
  F19 P041/P042, the 73-shekel takes): "cost for me 73 shekels" -> "cost me 73 shekels" (highlight of "cost" covers the
  dropped "for"), "It's national Israel money" -> "It's Israel's national money" ("Israel's" lit at the spoken "Israel",
  after "national"). c_text PASS with k_text_y0 similarity 0.95/0.95/0.75.
- subs_patch: one cue changed -> 1 chunk re-encoded, 20 reused (6-16 s); monotonic fix re-rendered only 2 chunks.
- NOT covered / not tested: kinetic hook words (rs72), dim-previous-line stack (rs75), emoji, upper-case profile, vertical
  clips, speed-ramped clips, a full 10-min video (estimate from this slice: ~15-25 MB and ~1-2 s render per second of
  subtitles), the assembler actually compositing subs.mov, Q&A question cues (no data).

## Fix round 2026-11-22 (e2e task 6, sakura-e2e)
- c_hl was FAIL ('else' +372 ms late onset kept at Whisper; 'Thank' critic error). Maker: onset cases d) and e) above;
  subs_build + subs_render re-rendered 6 chunks (Q002 Q003 Q005 Q006 Q009 Q010). After: c_hl PASS (17 timed words, median
  -12 ms, p90 154 ms; 'else' -22 ms, 'For' -8 ms, 'Thank' +83 ms), c_split PASS (worst early 47 ms; was Q003 441 ms after
  the critic fix exposed the 'For' breath), c_text PASS (text unchanged, review sha matches).
- W00495: analyst `fix: knafeh` sits on 'called' (the dish is W00496). Overridden in `corrections.json` words{} (t 'called') in
  sakura-e2e and in the live project sakura-20261121-israel (its corrections.json created with only that entry). The
  analyst's words.json still carries the wrong fix (owner eb-analyst).
- Still doubtful (needs ears): Q007 'street' -345 ms and 'called' -217 ms (warn) - Whisper 'called' is 60 ms long inside
  "that's called"; DUCK rule kept: the phrase is not cut for grammar, the subtitle carries the corrected English.

