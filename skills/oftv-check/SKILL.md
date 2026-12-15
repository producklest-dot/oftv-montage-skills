---
name: oftv-check
description: Technical check of a video file against OFTV requirements before submission - resolution, 16:9 orientation, duration, size, audio levels (clipping/silence/LUFS/EBU R128), music vs dialogue, bitrate, lighting, black frames and freezes, subtitles, frames for visual review. Triggers - "перевір відео", "oftv check", "чи готове відео до здачі", "перевір перед аплоадом", a video file path with a request to check. Accepts one file or a folder.
---

Talk to the user in Ukrainian; internal notes in English.

# oftv-check - checking video for OFTV

Run the ready-made program via the Bash tool:

```bash
~/oftv-checker/venv/bin/python ~/oftv-checker/oftv-check.py "/Users/lest/U/01_OFTV/Моделі/<MODEL>/<YYYY-MM-DD_slug>/03_final/video.mp4"
```

For a folder with several videos - same call with the folder path.

Useful options: `--quick` (metadata and audio only, fastest), `--no-frames`,
`--md` (report to file), `--xlsx` (error table), `--require-subs` (missing
English subtitles = fail).

## Rules

1. If the user gave no file path - ask for the path (or suggest checking a folder).
2. Pass paths as is, in double quotes (Cyrillic and spaces are fine). The program
   lives in `~/oftv-checker` on the Mac.
3. The program is slow on large files (full audio + video pass) - set
   timeout 600000. If speed is needed - `--quick`.
4. Show the user the report IN FULL as is (it is already in Ukrainian, with ✅/⚠️/❌/👀,
   verdict and list of fixes) - do not retell or shorten. Especially do not lose:
   timecodes of problem segments, the numbered list of fixes for the editor and the
   «Перевірити очима» block.
5. If the verdict is НА ДОРОБКУ - separately duplicate the fix list as a ready message
   for the team chat (can be copied right away).
6. **After the run, you must look at the frames yourself.** The program honestly marks
   with 👀 what it cannot check. Read via the Read tool the contact sheet
   `<назва>_OFTV_analysis/_contact_sheet.png`, and if needed individual frames, and
   add your own observations to the report: beginning-middle-end structure, brands
   and signs in frame, guests, potential NSFW, first and last frame.
   Do not write "SFW OK" without such a review.
7. Always leave music copyright marked "not checked" («не перевірено»).
8. If ffmpeg/ffprobe is not found - check `which ffmpeg` (should be `/opt/homebrew/bin/ffmpeg` from `brew install ffmpeg-full`).
9. If the user wants a drag-and-drop window instead of chat - tell them to run
   `/Users/lest/oftv-checker/OFTV Checker.command`.

Exit code 1 with verdict НА ДОРОБКУ is normal, do not treat it as a failure.

## If asked to fix audio

The program itself prints the selected ffmpeg chain. Target is `TP=-8.0`, and peak is measured
on the final mp4 after AAC. Do not use the streaming `I=-14:TP=-1.5` - it is guaranteed
to fail the peak check. Copy the video stream without re-encoding (`-c:v copy`).
