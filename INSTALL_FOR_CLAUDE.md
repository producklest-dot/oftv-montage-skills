# INSTALL_FOR_CLAUDE — set up DUCK's OFTV montage kit on a new machine

You are a Claude Code agent. Follow these steps in order on macOS (Apple Silicon). Talk to the user in Ukrainian, short.
Do not install anything not listed here without asking. Never put API keys into a repo; keys go to `~/.secrets/`.

## 1. Base tools
```bash
brew install ffmpeg git gh python@3.11 node
```
Check: `ffmpeg -version`, `python3.11 --version`, `node -v`.

## 2. This repo's skills (own skills, the core)
```bash
gh repo clone producklest-dot/oftv-montage-skills ~/oftv-montage-skills
mkdir -p ~/.claude/skills
cp -R ~/oftv-montage-skills/skills/* ~/.claude/skills/
```
That installs 32 skills:
- conductor + brain: `editor-brain`, `eb-conductor`
- makers: `eb-analyst`, `eb-story`, `eb-cutter`, `eb-sound`, `eb-colorist`, `eb-motion`, `eb-vfx`, `eb-subber`, `eb-privacy`, `eb-assembler`, `eb-librarian`, `eb-references`
- critics: `eb-child-guard`, `eb-sync`, `eb-cut-critics`, `eb-sub-critics`, `eb-screen-critics`, `eb-gfx-critics`, `eb-acceptance`
- director: `montage-director`
- OFTV gates: `oftv-sound`, `oftv-color`, `oftv-audio-fix`, `oftv-check`, `oftv-drop-ready`, `oftv-cover`
- review: `video-critic`, `video-listen`, `gemini-delegate`, **`vladik-oftv-overseer`** (Владік)

## 3. Editor-brain data (the `eb` query tool)
The `editor-brain` / `eb-*` skills read `~/Editor` (laws, rules, critics graph, `tools/`).
```bash
gh repo clone producklest-dot/editor-brain ~/Editor
```
(private repo — the owner must add the GitHub user as a collaborator first). Then read `~/Editor/README.md` and put the `eb` tool on PATH as it says.
Without `~/Editor`, the skills still work as written checklists, but `eb ...` and `plan.py` will not run.

## 4. Python venvs
```bash
python3.11 -m venv ~/venvs/audio
~/venvs/audio/bin/pip install deepfilternet pedalboard pyloudnorm "audio-separator[cpu]" demucs ffmpeg-normalize speechmos soundfile numpy
python3.11 -m venv ~/venvs/engine
~/venvs/engine/bin/pip install openai-whisper opencv-python ultralytics open_clip_torch pillow numpy scipy
```
Sources: DeepFilterNet https://github.com/Rikorose/DeepFilterNet · audio-separator https://github.com/nomadkaraoke/python-audio-separator ·
Demucs https://github.com/facebookresearch/demucs · ffmpeg-normalize https://github.com/slhck/ffmpeg-normalize · pedalboard https://github.com/spotify/pedalboard.
If a skill names another path for a venv, symlink it rather than editing the skill.

## 5. Third-party skills (optional but used)
```bash
cd ~/.claude/skills
git clone https://github.com/blader/humanizer humanizer
git clone https://github.com/kajisho5/ffmpeg-skill ffmpeg-skill
git clone https://github.com/anthropics/skills /tmp/anthropic-skills && cp -R /tmp/anthropic-skills/skills/frontend-design .
```
Editing helpers (clone into `~/Projects/MONTAGE/_resources/`, read their README before use):
- video-use https://github.com/browser-use/video-use
- agent-video-editor https://github.com/kmilo93sd/agent-video-editor (CC0 music/SFX rules)
- HyperFrames https://github.com/heygen-com/hyperframes (`npx hyperframes`)
- Remotion skills https://github.com/remotion-dev/skills
- DaVinci Resolve MCP https://github.com/samuelgursky/davinci-resolve-mcp (needs Resolve Studio for outside control)

## 6. Outside services the skills call
- Gemini via Antigravity CLI `agy` (for `video-listen`, `gemini-delegate`) — the user signs in himself.
- Grok Imagine and Google Flow in the browser (for `oftv-cover`, pictures) — the user signs in himself.
- Google Drive (finals) and Craft (scripts) connectors in Claude.
Never type passwords; ask the user to sign in.

## 7. Check
1. In a new Claude Code session run `/skills` (or ask "які скіли є") — `editor-brain` and `vladik-oftv-overseer` must be listed.
2. `ffmpeg -hide_banner -f lavfi -i sine=d=1 -f null -` runs without error.
3. `~/venvs/audio/bin/python -c "import df, pedalboard, pyloudnorm"` passes.
4. Tell the user what is installed and what is not (one line each).

## 8. How to work after install
Read `МОНТАЖ_ІНСТРУКЦІЯ.md` in this repo. Every edit: `editor-brain` → `eb-conductor` → `montage-director` plan → user's OK → makers + critics → `vladik-oftv-overseer` until PASS → only then show the user.
