---
name: eb-sound
description: Sound stage of DUCK's OFTV editor brain (role `sound`, pieces voice / music / sfx, critics c_purity c_balance c_sfx, gap "бібліотека музики й звуків по жанрах"). Per EDL clip a studio-clean, radio-even voice file with a sample-exact zero-offset proof after every step (DeepFilterNet3, BS-Roformer separation when the background is loud or foreign speech is present, zero-phase EQ, level rider, zero-latency limiter); foreign speech muted or sent to the cutter; a licence-clean CC0 music library with beat grids and a vocals check; a synthetic + CC0 SFX library with a calibrated anti-hiss gate; mixer with ducking, silences, SFX anchored to graphics/cuts, stems + master in the OFTV corridor; the three critics. Triggers - "звукар", "почисти голос", "музика під відео", "звуки до графіки", "баланс звуку", "чистота голосу", "критик ефектів", "бібліотека музики", "eb-sound", after the EDL lock (voice) and after graphics (sfx).
---

# eb-sound (role `sound`: voice, music, sfx)

Talk to DUCK in Ukrainian; everything written here in English. Python: `PY=~/Apps/_venvs/engine/bin/python`,
`S=~/.claude/skills/eb-sound/scripts`. Heavy commands `nice -n 10`, ffmpeg `-threads 4 -nostdin`. Scratch:
`/Volumes/CLAUDE/3_Work/scratch/eb-sound/`.

## v2 (2026-11-22, e2e fixes) - READ FIRST, overrides older lines below where they differ
- **Adaptive voice chain** (`voice_chain.py`): measured cause of the e2e failure (C002 DNSMOS 2.81 -> 2.32): level rider +
  compressor + EQ lift the noise floor (BAK 3.14 -> 2.15); DFN itself was neutral. Now: wordless A clips skip the chain
  (voice file = silence, raw place sound -> `C###_amb.wav` at -26 LUFS, kind "ambience"); voiced clips in RUNS (same raw,
  gap < 1 s) get a measured ladder denoise {none, dfn6, dfn12, dfn100, dfn+dry30 when DFN costs SIG, sep / sep+dfn12 only for
  hard noise} x post {full = EQ+rider+comp+floor keep, light = de-ess+floor keep, none}; score DNSMOS SIG+OVRL per clip after
  gain+limiter; a candidate is eligible only if no clip drops > 0.02 below its input (input always eligible -> never worse).
  Choice + full ladder per run in `voice.json.runs`, per clip `treatment` {denoise, post, score_in, score_out, delta}.
  Run time 17.7 min -> 1.5 min. On Sakura e2e every run chose post "light" (full always measured worse).
- **Edges**: fades 3-10 ms in / 10-30 ms out ending on a zero crossing, none on sample-contiguous (joined) edges; mix.py lays
  room tone (each clip's own quietest 0.4 s between words, power-complementary to the fades) under every real cut.
- **Master**: TP ceiling DECISION <= -6.5 dBTP (ffmpeg ebur128), I -14 +-1. Limiter -7.0 internal, lowered in 0.3 dB steps
  until ffmpeg agrees; asserted lag 0 vs pre-master, length = frames/fps*48k, voice stem vs master lag 0. Limiter 1/25 ms is
  the least damaging measured (3/120 ms: voice-in-master DNSMOS 2.33 vs 2.54). COST: her voice as heard in the master drops
  to DNSMOS ~2.5 (limiter GR p95 ~11.7 dB) - PLR of speech (~16 dB) cannot fit -14 LUFS / -6.5 dBTP without limiting. DUCK to know.
- **Ear substitutes** (`ear.py`, used by critics): LPC-residual click detector on the master, self-calibrated by injecting 16
  audible clicks into the same master (recall 1.0 speech / 1.0 pauses on Sakura), SFX/music-explained candidates dropped,
  HF-burst test at every cut; mlx-whisper large-v3-turbo transcription of the FINAL master vs planned words with a DRY timeline
  control (lost in mix = FAIL, missing in both = doubt); language ID per phrase with dry re-check (C002-area "fr"/"de" flag =
  false alarm: dry p_en 0.79, all planned words heard); word-aware clipped-edge test; speech-band voice-over-music margin
  per phrase (>= 12 dB) and music spread (<= 4 dB); per-phrase DNSMOS on `music/voice_in_master.wav`.
- Music pick by mood (style_pack.mood else profile.mood) + natural ending (`lib_music.py endings`: decay|button|loop); last span
  back-timed so the track's own ending lands on the video end (`end: track_end`). Music levelled under her voice, +9 dB in
  voiceless stretches >= 2.5 s. SFX levelled vs her speech (-8 LU near voice, -4 LU voiceless), <= 8/min, each tied to a
  graphic entry or section-change cut (critic k_sfx_x1).
- Still unverifiable without ears: whether the cleaned voices sound natural, click candidates listed by k_purity_3, tone
  jumps home/street, music/SFX taste. Gemini video-listen out until ~2026-11-25. Open (task 5 refinements): SFX taste per
  event, accents, music mood by ear, k_balance_4 (music gain step 7.6 dB at the long-gap lift) and k_balance_x0 (voice spread
  6.8 LU with post "light" - rider not chosen).

## Purpose
DUCK's rules this skill enforces (brain rules in brackets):
- Voice studio-clean and fully even, "radio-like" (r15, r61); only HER voice: foreign speech near her voice is separated /
  muted and the place sound rebuilt from the separated ambience (r17, r18); a phrase whose voice cannot be saved is CUT -
  reported to the cutter in `voice.json.for_cutter`, never kept (r120, r16). No AI voice of the model, ever.
- Music instrumental only (r60), strictly CC0/PD with source + licence URL recorded (r78), changes with mood only at a
  section boundary with a crossfade (r101), accents on jokes/facts/wow (r102, `accents` pause/lift), moments of silence for a
  strong phrase or a beautiful place sound (r103, `silences`), music rises in voiceless scenes (r30, ducking lift), cuts on
  the beat in montages (r31/r104 - beat grids are in the library for the cutter).
- SFX wherever it fits - graphics appearing, section transitions, actions in frame, jokes (r22, r62) - in ONE family per
  video (style_pack.sfx_family), never hissy "spray can" whooshes, not on every cut; own sounds "in the spirit of" a meme,
  never copied (r76).
- Ambience of the place by profile (dial d_ambience): travel keeps it, talk at home does not.
- Loudness in the OFTV corridor (-14 LUFS +-1, true peak <= -5 dBTP, from oftv-sound); never above 0 dBTP (53 reference
  videos: 11 had TP >= 0, MrBeast +2.9/+3.4).
- Lesson x_2 / memory level-only-desync: every audio step can shift sync -> here EVERY step asserts same sample count and
  cross-correlation lag 0 against its input, plus an end-to-end check against the RAW clip audio.
- Lesson x_7: Claude cannot hear. Numbers decide what numbers can decide; the rest goes to a listening pass (video-listen /
  Gemini via Antigravity when its quota allows, else DUCK) and the critic keeps that check FAIL / "needs listening".

## Reads
`10_analysis/sources.json` (raw paths), `10_analysis/words.json` (word times; flag `foreign` = foreign speech; whole phrases
for per-phrase DNSMOS), `20_plan/edl.json` (A clips, w_in/w_out/pads; `beat` for sections; via `ebio.Project.clip_raw_range`
and `ebio.timeline(write=False)`), `10_analysis/profile.json` (genre, dials d_tracks / d_ambience), `10_analysis/style_pack.json`
(`sfx_family`), `30_elements/gfx/G*/spec.json` (`recipe`, `anchor.word`, `anchor.offset`, `dur`), library indexes in
`~/Editor/library/music/index.json`, `~/Editor/library/sfx/index.json`.

## Writes (only these)
- `30_elements/voice/C###.wav` (48 kHz mono 24-bit, exactly the clip's raw samples) + `C###_amb.wav` (ambience bed: separated
  instrumental or the DeepFilterNet residual, sample-aligned) + `voice/voice.json` (contract fields + per clip `before`/after
  LUFS/TP/DNSMOS/SNR, `offset_check.lags_samples`, `ltas`, `plr_db`, `speech_st_p10_p90`; per raw `steps` with every step's
  lags; `tone_continuity`; `for_cutter`).
- `30_elements/music/music.json` (contract + `fade_in/fade_out`, `track_title`, `artist`, `accents`), `30_elements/sfx/sfx.json`
  (contract + `type`, `anchor.kind` = gfx|sticker|section).
- Stems for the assembler: `voice/stem_voice.wav`, `voice/stem_amb.wav`, `music/stem_music.wav`, `sfx/stem_sfx.wav`, master
  `music/mix_master.wav`, report `music/mix.json` (positions, gains, `stem_gain_db_to_master`, sync assertion).
- `40_checks/c_purity.json`, `c_balance.json`, `c_sfx.json` (critics, run separately - maker != critic).
- Library: `~/Editor/library/music/*` (+ `*.beats.json`, `index.json`), `~/Editor/library/sfx/*` (+ `index.json`).
- Cache: `50_build/cache/eb-sound/` (raw 48k extracts, separation, DFN outputs).

## Steps (start with `eb stage sound`; `eb critic c_purity|c_balance|c_sfx`; `eb if голос|музика|звук`)
1. Voice, after `edl.lock` exists: `nice -n 10 $PY $S/voice_chain.py <project>` (or `--clips C014` to redo ONE clip - one fix =
   one element). Per raw file: extract 48k -> candidate routes raw / DeepFilterNet3 (`-m DeepFilterNet3`, 12 dB; also 24 dB
   when SNR < 15) / BS-Roformer separation (+DFN) when SNR < 18 dB or foreign speech -> the route with the best DNSMOS on her
   speech wins (a simpler one within 0.03 wins) -> mute foreign speech that does not overlap her kept words (r18) ->
   zero-phase EQ (HPF 80, -2.5 dB@250, +2 dB@3.5k) + split-band de-esser -> level rider (short-term speech loudness to -20,
   +10/-12 dB max, gain held in pauses) -> compressor 2:1 @-20 -> per-clip gain to -18 LUFS -> zero-latency limiter -2 dBTP
   -> 5 ms edge fades -> slice. Any step with a length change or lag != 0 raises and stops (nothing is written
   for that clip). Read `for_cutter` and pass it to the cutter (r120).
2. Music: library must have usable tracks for the genre (`$PY $S/lib_music.py list --genre g_travel --ok-only`). Plan:
   `$PY $S/plan_sound.py <project> [--tracks one|per_section] [--pick mu_009] [--silence W00123:1.2:"strong phrase"]
   [--accent W00200:pause]`. Silences and accents are editorial decisions: choose them from story.json (jokes, facts, wow,
   strong phrases), do not leave them empty on a full video.
3. SFX: `plan_sound.py` also writes sfx.json: every graphic gets a sound by its recipe (sticker -> pop, card/pin/title ->
   soft whoosh, price -> click, counter -> tick), one transition sound per section boundary, family from style_pack. Add
   in-frame actions by hand (`anchor: {"clip": "C007", "at": "start", "offset": 1.2}` or `{"word": "W00321"}`), foley type
   from `kenney_impact_sounds`.
4. Mix: `nice -n 10 $PY $S/mix.py <project>` -> stems + master + mix.json (ducking: music under voice = voice LUFS + duck_db
   (-14), +lift (4 dB) in gaps >= 0.8 s, look-ahead attack 150 ms, release 600 ms; SFX peak aligned on the anchor).
5. Critics (separate agent/turn): `nice -n 10 $PY $S/critics.py <project> all` -> 40_checks. Then the ear: video-listen on
   the assembled proxy (optional while agy quota is out) and list every check that says "needs listening pass".

## Commands (library)
- `lib_music.py add-archive <archive.org item> <file.mp3> --genres g_travel --mood happy` (licence read from the item's
  `licenseurl`, CC0/PD only) · `add-oga <opengameart slug> ...` (page licence list must be exactly ["CC0"]) ·
  `add-commons "File:..."` (Wikimedia; their file server rate-limits scripts hard - prefer archive.org mirrors) ·
  `analyze` (duration, LUFS/TP, bpm + beats + downbeat guess -> `*.beats.json`, 1-s energy curve, vocals check) · `list`.
- `sfx_lib.py synth` (regenerates the synthetic `soft` family) · `add-kenney <unzipped pack> --pack interface-sounds --pick
  "drop_002.ogg:pop,..."` · `check [--file x.wav --type whoosh-soft]` (hiss gate) · `list`.
- `langid.py audio.wav` (foreign-language finder, mlx whisper large-v3-turbo local) · `sep.py in.wav outdir`.
- Shared helpers `snd.py`: `assert_aligned`, `xcorr_lag`, `limiter`, `level_rider`, `compressor`, `eq_voice`, `dnsmos`,
  `hiss_metrics`, `ebur_ffmpeg`.

## Gate
Voice is done when c_purity PASS (and c_sync from eb-sync PASS on the assembled file). Music/SFX are done when c_balance
and c_sfx PASS, and the listening pass confirmed the ear items below. The final master goes through oftv-sound
`sound_check.py` (same corridor) in the acceptance step.

Thresholds (origin): DNSMOS OVRL >= 2.8 per clip (oftv-sound) · per phrase >= 2.5 (own) · SNR >= 20 dB and DNSMOS BAK >= 3.5
after cleaning (own; raw Sakura street/cafe 6-10 dB / BAK 2.3-2.5, cleaned 23-31 dB / BAK 3.7-3.9) · edge level <= speech-20
dB (own) · PLR >= 8 dB (own) · music under her voice median <= -10 LU and p95 of 400-ms windows <= -6 LU (contract duck_db -14
with margin) · neighbouring clips' speech within 2 LU (own, ~JND) · no unplanned hole >= 0.8 s below I-20 LU (DUCK note
"тихі місця провалюються") · I -14+-1, TP <= -5, LRA <= 11 (oftv-sound; brain k_ref_40/41/42) · applied music gain step
<= 6 dB / 200 ms outside planned silences/accents/span fades (own) · vocals gate: vocal stem median <= -15 dB under the mix
and <= 20 % active frames (controls in "Tested on") · voice 1-s spread p90-p10 <= 6 LU (own) · SFX >= 1 s apart (memory
edit-style-sfx-depth) and on <= 50 % of cuts (own). "Own" numbers are first guesses: recalibrate after DUCK listens.

Hiss gate calibration (2026-11-21): the whoosh DUCK called "шипіння / балончик" at 2:17 of SAKURA v28 was identified by
cross-correlating the old library against the final (`sfx_whoosh_rd2_sfx100v2_air_01`, nc 0.43): energy share above 6 kHz
0.59. All 26 clean whooshes of the old library: 0.000-0.08 (one at 0.20); the sword/air family 0.46-0.91. Rule: whoosh-like
types reject at hf_share > 0.15; any type rejects when hf_share > 0.35 AND 4-16 kHz flatness > 0.25 AND loud part > 0.12 s
(paper/scroll/shutter noise). Short bright ticks (< 0.12 s) pass.

## Failure handling (r125)
- A step fails the sample-offset assertion -> nothing is written for that clip; fix the step (never "shift back"), rerun only
  that clip. Two same failures -> stop and report (memory stop-after-two-same-failures).
- Voice still dirty after DFN 24 dB + separation -> third method: ClearerVoice MossFormer2_SE_48K (`~/Apps/_venvs/audio`,
  not wired in yet) -> still bad -> phrase to `for_cutter` (cut, r120) - never keep a spoiled phrase.
- Foreign speech overlapping her words: cannot be separated (both are voices; BS-Roformer puts both in "vocals") -> cutter.
- No usable track for the genre -> add from archive.org / OpenGameArt CC0 with `lib_music.py`, never use an unclear licence.
- Free AI listening quota exhausted (r34) -> next free listener; if none, the ear checks stay open and DUCK is told which.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22)
- mix.py: every stem and the master are now EXACTLY `frames/fps*48000` samples (`ebio.Project.audio_samples`; the 1 s placement
  tail is cut with a 20 ms fade); clip positions come from timeline FRAMES (`ebio.clip_samples`), not ms-rounded `tl_s` (that
  rounding made the old assert fail by 16 samples on C001); mix.json gets `samples` and spans[].`tl_beats` (derived, for c_fresh).
- critics.py writes `c_purity__voice.json`, `c_balance__music.json`, `c_sfx__sfx.json`.
- Re-ran on a copy (`/Volumes/CLAUDE/3_Work/scratch/crystallise/sound_testproj`): voice_chain (4 clips, lags 0), mix (master -14.15 LUFS,
  TP -5.38, all 5 wavs 1857600 samples = contract, voice-in-master lag 0, 68 tl_beats), critics c_purity FAIL (same k_purity_2/3 as
  before), c_balance PASS, c_sfx PASS. Still open: `audio_from` (voice from another take) is not implemented.

## Tested on (2026-11-21/22, real Sakura raw clips, scratch project - NOT the live project)
Scratch project `/Volumes/CLAUDE/3_Work/scratch/eb-sound/testproj` (00_source symlinks to the real raws F84 F38 F14 F15).
words.json / edl.json / gfx specs there were made by TEST helpers (`../make_testproj.py`, `../make_edl.py`), not by
eb-analyst / eb-cutter / eb-motion. EDL = 4 A clips, 38.7 s.

Voice chain (per clip, before -> after; lag = end-to-end cross-correlation vs the RAW clip audio, samples):
| clip | raw / place | route chosen | LUFS | TP dBTP | DNSMOS OVRL | BAK | SNR dB | lag |
|---|---|---|---|---|---|---|---|---|
| C001 | F84 home, lav | dfn12 | -31.0 -> -18.0 | -13.5 -> -2.0 | 3.30 -> 3.30 | 3.92 -> 3.94 | 25 -> 30 | 0, 0 |
| C002 | F38 street | dfn24 | -22.5 -> -18.0 | -5.4 -> -2.0 | 2.46 -> 3.12 | 2.49 -> 3.74 | 8.5 -> 22.9 | 0 |
| C003 | F14 noisy cafe | separation | -13.8 -> -18.0 | +3.1 -> -2.0 | 2.43 -> 3.14 | 2.34 -> 3.91 | 7.2 -> 22.7 | 0 |
| C004 | F15 cafe + Russian aside | separation + mute | -14.0 -> -18.0 | +1.9 -> -2.0 | 2.30 -> 2.95 | 2.27 -> 3.86 | 10.4 -> (muted) | 0, 0, 0 |
Every step (separation vocals, ambience vs raw-minus-vocals, route, mute, EQ, rider, compressor, clip gain, limiter,
fades) logged lag 0 and equal length in voice.json. A deliberate 48-sample shift was caught by `assert_aligned`.
Bugs the assertion caught during the build: pedalboard IIR EQ = -2 samples (-> zero-phase EQ); DFN output renamed
`*_DeepFilterNet3.wav`; a window in a muted region gave a fake -9600 lag (-> windows must be loud in both signals).
Measured lessons: separation + DFN 24 dB on the clean home lav LOWERED DNSMOS (3.30 -> 3.15) -> routes are now judged by
DNSMOS; the old -16 LUFS / -4 dBTP limiting cost 0.17 DNSMOS -> voice stem now -18 LUFS / -2 dBTP, compressor 2:1.
Foreign speech: whisper auto-language TRANSLATED her English into Russian (useless); chunk-level language ID found the
Russian aside at F15 5.62-7.02 s (P(ru) 0.83) and 10.74-18.1 s (0.67); both muted (r18), nothing overlapped her words,
for_cutter empty; c_purity re-ran language ID on the cleaned clips: 0 foreign spans.
Tone continuity (8-band LTAS, 125 Hz-4 kHz): C001->C002 max band diff 18.9 dB (home lav vs street phone mic),
C002->C003 13.6, C003->C004 5.7. Reported only - NO automatic tone matching yet (needs a listening decision).

Demo mix (38.7 s): `testproj/30_elements/music/mix_master.wav` + stems; music mu_002 "Chill lofi inspired" (CC0) ducked
-14 under voice, +4 dB in gaps, one planned 1.0 s silence after "...a little crazy", 3 SFX (soft whoosh on the G01 card,
soft pop on the G02 sticker, low swoosh on the S01->S02 cut). Master: -14.15 LUFS, TP -5.41 dBTP, LRA 6.2.
COST OF THE CORRIDOR: voice stem DNSMOS 2.99 -> 2.61 as heard in the master (limiter GR p95 7.1 dB). With a -1.5 dBTP ceiling
the same master hits -14.0 LUFS with no limiting (DNSMOS 2.98). The TP <= -5 rule (oftv-sound, k_ref_41) is a DUCK decision.
Critics on the demo: c_purity FAIL (k_purity_2: word edges loud at C001 end, C003 start, C004 start/end - test EDL pads from
whisper timestamps, owner cutter; k_purity_3: needs listening), c_balance PASS (music under voice median -18.0 / p95 -11.4 LU,
clip-to-clip speech 0.2 LU, I -14.1, TP -5.4, LRA 6.2), c_sfx PASS.
Negative tests: music at duck -3 -> k_balance_0 FAIL (median -7.0 LU); adding the old hissy whoosh + a click 0.3 s after a
sound -> k_sfx_0 FAIL (not in library), k_sfx_1 FAIL (hf 0.62), k_sfx_2 FAIL (67 % of cuts, 0.30 s spacing).
Vocals check controls: her speech mixed into a CC0 track at 0 / -10 / -20 LU -> caught / caught / missed (-20 LU is barely
audible). Library (18 tracks): 17 measure -31..-111 dB / share <= 0.09 -> usable; mu_015 "Tea with Granma" -17.6 dB /
share 0.40 -> marked has_vocals, usable:false (could be a voice-like lead instrument - only an ear can clear it).

NOT covered / known limits:
- Claude cannot hear. Not confirmed by ear: clicks (detector recall 3/12 on injected clicks), whether the cleaned voices
  sound natural (DNSMOS SIG dropped 0.02-0.16 on every clip), tone jumps between home and street clips, whether the
  silence sounds intended, style fit of the soft SFX family, the sticker pop. video-listen (Gemini via agy) was NOT run
  (quota exhausted until ~2026-11-25).
- A foreign SPEAKER talking English is not detected (no diarisation); foreign speech exactly on top of her words cannot be
  separated (both go to "vocals") - such phrases must be cut (for_cutter); on the test material this case did not occur.
- No automatic tone (EQ) matching between clips; no ClearerVoice third method wired; accents (pause/lift) implemented but
  not exercised; ambience level is a fixed dial (-6 dB mid), not measured per place.
- Music moods/genre keys were assigned by title/description, not by listening. Separation-based vocals check uses three
  20-s excerpts per track.
- The live project has no words/edl yet, so nothing was written into sakura-20261121-israel.

## Round 2 (2026-11-22)
- mix.py: applied music gain is slew-limited to 4.5 dB per 200 ms (only lowers the curve; ducking still lands before speech).
- mix.py: phrase_level() = one static gain per phrase (gaps < 0.20 s bridged) toward the median phrase loudness, +-4 dB, 60 ms ramps in pauses. Not a rider/compressor.
- mix.py: an SFX whose peak lands inside one of her words sits >= 14 LU under her voice.
- critics k_balance_4: a span with end track_end (musical ending) is exempt from the 0.8 s fade-out minimum. k_ref_41 label = brain v0.40 (-6.5 dBTP master).
