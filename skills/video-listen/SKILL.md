---
name: video-listen
description: Listen to (and watch) a finished video with Gemini through the Antigravity CLI and get defects with timecodes - clipped word endings, clicks, repeated phrases, music louder than voice, harsh or over-compressed voice, abrupt cuts, subtitle mismatches. Use whenever sound has to be judged by ear, not only by meters - "послухай відео", "перевір звук на слух", "чи не обривається", "є дублі фраз", before delivering any edit. Claude cannot hear; this skill is its ears.
---

Talk to the user in Ukrainian.

# video-listen - ears for Claude

Claude measures loudness but cannot hear. Gemini can. This skill sends a small proxy of the video (640 px, mono, in 5-minute parts) to Gemini via the Antigravity CLI (`agy`, DUCK's Google subscription - a quota, not free) and returns what it heard and saw.

Run with the Bash tool (timeout 600000; about 80 s per 4 minutes of video):

```bash
PYTHONIOENCODING=utf-8 ~/Apps/_venvs/engine/bin/python ~/.claude/skills/video-listen/listen.py "<video.mp4>"
```

Output: JSON with `score` (1-10), `must_fix` and `nice` lists (`t` = m:ss in the full video, `what`, `fix`), saved to `<video>_listen/listen.json`.

## Rules

1. Gemini's notes are a second opinion, not ground truth - it has been wrong before (said "Only Fans" when the file had "OnlyFans"). Check every `must_fix` against the transcript, the EDL or the frames before changing the edit, and tell the user which notes were confirmed and which were not.
2. Never claim "I listened" - say that Gemini listened and Claude verified the notes.
3. Allowed content: DUCK allowed sending models' OFTV videos to Gemini for this (2026-11-12). Never send passwords, diaries or finances.
4. If `agy` answers "Individual quota reached" - report it and fall back to meters (oftv-check) plus a re-transcription of the final mix with faster-whisper to catch clipped or repeated words.
5. For a specific question ("is the word cut at 1:28?") cut that 10-20 s piece with ffmpeg first and run the script on the piece - cheaper and more precise.
6. The code lives in the OFTV Edit Engine (`engine/gemini_critic.py`); this skill only calls it, it does not run the engine's montage.
