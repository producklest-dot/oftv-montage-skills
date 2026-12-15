---
name: gemini-delegate
description: Hand routine or bulk work to Gemini via the Antigravity CLI (agy, Google AI Pro subscription with a quota - not free) to save Claude tokens - summaries of long text/transcripts/logs, translation, draft descriptions and titles, mass variant generation, large-file analysis. Triggers - "віддай гемінаю", "через gemini", "зекономь токени", "delegate to gemini", large files to summarize. Not for final decisions, passwords, diaries, finances, or final scripts.
---

Talk to the user in Ukrainian; internal notes in English.

# Gemini delegate (via Antigravity CLI)

The old `gemini` CLI does not work: Google closed Google-account login on 18.06.2026. Replacement - Antigravity CLI `agy` (installed 11.11.2026, DUCK's account, Google AI Pro plan). It runs on a subscription with a usage quota, not a free tier - do not burn it on trivia.

- Binary: `/opt/homebrew/bin/agy` (Homebrew cask `antigravity-cli`, installed on the Mac 2026-11-17).
- If it answers `Individual quota reached` (429) - stop, tell DUCK when it resets, and do the task with Claude instead.
- If `agy -p "hi"` asks for login - tell DUCK: open a terminal, run `agy`, choose Google OAuth. Claude never types passwords or codes.
- Do NOT wrap agy in an MCP server; call it directly from the shell.

## How to delegate

`agy` does NOT read stdin. To pass a file: put (or copy) it into a working folder in the scratchpad, cd there and name the file in the prompt.

```bash
cd "<тека з копією файлу>"
agy -p "Read the file input.txt in the current directory and <ЗАВДАННЯ>. Output only the result, do not create or edit any files." --model gemini-3.8-flash-low --print-timeout 120s > out.txt
```

- Short text can be pasted straight into the prompt.
- Models (`agy models`): routine - `gemini-3.8-flash-low`; harder - `gemini-4-argon-medium`.
- Long tasks - in the background, with `--print-timeout`.
- The result is a draft. Claude checks it and brings it to final.

## Careful: agy is an agent

- It can edit files and run commands. By default run it only in a separate folder in the scratchpad with a copy of the input file, not in project folders and not in `/Users/lest/U/Claude Brain`.
- Exception (allowed by DUCK): working on project code through agy in its own git worktree (an isolated copy), never in the live project tree.
- Never add `--dangerously-skip-permissions`.
- Do not use `--mode plan`: it writes a plan instead of an answer.
- Do not take Claude and GPT models from the `agy models` list - the skill exists to save tokens specifically via Gemini.

## What NOT to delegate

- Passwords, diaries, finances, and other private personal data (model personal data in general - exception below).
- Final OFTV scripts and decisions - drafts/variants only.
- Allowed by DUCK: model videos/frames for the OFTV Engine critic (video review), and project code via agy worktrees (see above).
