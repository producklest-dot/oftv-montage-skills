---
name: oftv-audio-fix
description: Automatically level a video file's audio to OFTV requirements - raise/lower level, remove dropouts, duck music under speech, bring peaks into the -16...-6 dB corridor, no video re-encode. Triggers - "вирівняй звук", "поправ аудіо", "нормалізуй звук", "зроби звук під OFTV", "audio fix", "звук тихий/гучний у відео", a video path with a request to fix sound. Accepts one file or a folder.
---

Talk to the user in Ukrainian; internal notes in English.

# oftv-audio-fix - leveling audio for OFTV

Run the ready-made program via the Bash tool:

```bash
~/oftv-audio-fix/venv/bin/python ~/oftv-audio-fix/oftv-audio-fix.py "/Users/lest/U/01_OFTV/Моделі/<MODEL>/<YYYY-MM-DD_slug>/03_final/video.mp4"
```

For a folder - same call with the folder path. Result is `<назва>_OFTV_MIX.mp4`
next to the input (or `--out-dir`). After processing the program itself runs
`oftv-check --quick` and prints a "before -> after" report.

Useful options: `--mode simple` (no Demucs, seconds - when music is already mixed in or absent),
`--keep-stems` (WAV stems for the editor), `--no-check`, `--out-dir`, `--voice/--music/--duck/--ceil`,
`--denoise dfn` (neural denoiser DeepFilterNet3 instead of the regular one: voice cleaner, noise in pauses
~12 dB quieter; `--dfn-atten 24` - stronger, for clearly noisy recordings; works only with Demucs).
The default denoiser is still the regular one (`afftdn`) - add `--denoise dfn` when DUCK asks for cleaner sound
or the video has audible noise/hiss.

## Rules

1. No path - ask (or suggest a folder).
2. Pass paths as is, in double quotes (Cyrillic and spaces are fine).
3. Demucs on GPU: ~1 min per 5 min of video; set timeout 600000. For long files (>15 min)
   warn the user that it takes several minutes.
4. Show the user the full report (the `━━━ назва ━━━` block with the before->after table and verdict,
   and the oftv-check output) - do not retell or shorten timecodes.
5. If the report has "провали S<-16" and "музики у файлі фактично немає" - explain that these are pauses
   between phrases without music, the program does not fill them; advice - lay music under them in the edit.
6. Exit code 1 = "failed" by the numbers, not a program crash. Exit code 2 = error (read the text).
7. If Demucs fails or is too slow - suggest `--mode simple` or `--device cpu`. This Mac has no CUDA (never pass `--device cuda`).
8. Drag-and-drop window instead of chat: `/Users/lest/oftv-audio-fix/OFTV Audio Fix.command`.
