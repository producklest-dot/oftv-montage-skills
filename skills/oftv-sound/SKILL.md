---
name: oftv-sound
description: MASTER sound skill for OFTV edits - voice chain (DeepFilterNet3 de-noise, EQ, de-ess, soft comp), music ducking, loudness to -14 LUFS with peaks in DUCK's -6 corridor, and measurable PASS/FAIL checks (LUFS, true peak, LRA, short-term, DNSMOS). Use for any sound work on an OFTV video - "звук", "почисти голос", "гучність", "LUFS", "музика заглушує", "виправ звук", before delivery. Supersedes ad-hoc use of audio-editing / ffmpeg-noise-reduction / ffmpeg-audio-processing; oftv-audio-fix stays as the Demucs stem-split tool.
---
Talk to DUCK in Ukrainian; notes in English. Python: `~/Apps/_venvs/engine/bin/python` (S=`~/.claude/skills/oftv-sound/scripts`).

## Targets (gates)
| metric | target | tool |
|---|---|---|
| Integrated | -14 LUFS ±1 | `sound_check.py` |
| True peak | <= -5 dBTP (house corridor: peaks -6..-7) | `sound_check.py` |
| LRA | <= 11 LU | `sound_check.py` |
| Short-term p95 | <= -6 LUFS | `sound_check.py` |
| Voice DNSMOS OVRL | >= 2.8 on voice stem; on a finished mix must NOT drop > 0.1 vs before | `oftv-montage/scripts/dnsmos_eval.py` |
| By ear | no clipped word ends, clicks, music over voice | `video-listen` |

## Which mode
1. **In the montage (voice stem exists)** - full chain on the VOICE only, then mix:
   `$S/sound_master.py voice.wav --dfn -o voice_m.wav` (DFN3 atten 12 dB -> HPF80 -> -2.5dB@250 -> +2dB@3.5k -> deesser i=0.4 -> comp 3:1 -> pre-limit + makeup to -14).
   Ducking music under voice (ffmpeg):
   `[music]volume=-20dB[m];[m][voice]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300:knee=4[d];[d][voice]amix=inputs=2:weights='1 1':normalize=0`
   (or the tested `oftv-montage/scripts/mix_v4.py`). Then `sound_master.py mix.wav --level-only`.
2. **Finished mix / someone else's edit** - ONLY `--level-only` (gain + limiter). Tested 2026-11-20: full EQ/comp on a mix drops DNSMOS 0.3 (music counts as noise); level-only keeps it within 0.07.
   `$S/sound_master.py final.mp4 --level-only` -> `final_SOUND.mp4` (video stream copied).
3. Music must be split from voice first -> `oftv-audio-fix --keep-stems` (Demucs), then mode 1.

Hard noise: `--dfn` first; still bad -> ClearerVoice MossFormer2_SE_48K (venv audio). Never: dynaudnorm on voice, gates, Pedalboard Limiter, Resemble Enhance (invents detail).

## Check (always, before showing DUCK)
`$S/sound_check.py out.mp4` -> JSON + PASS/FAIL (exit 1 on FAIL). Then `video-listen` for the ear check, then `video-critic`.
Report to DUCK in one line: `I -14.0 LUFS · TP -5.6 · DNSMOS 2.49 (було 2.51) · PASS`.
