---
name: eb-references
description: Reference ("еталони") pipeline of DUCK's OFTV editor brain - fetch + measure reference videos, contact sheets, one analysis card per video, synthesis into dials / rules / genres / recipes, and the weekly + pre-video trend refresh. Triggers - "розбери еталони", "нові еталони", "новий жанр", "перевір тренди", "онови тренди", "додай референси", "reference videos", "calibrate dials", before profiling a video whose genre has no / stale references.
---

# eb-references - reference analysis and dial calibration

## Purpose
Brain neurons: tool `t_refs` ("Розбір еталонних відео" / "еталони"), gap_21 "Скіл: розбір еталонів і калібрування регуляторів",
tool `t_trends` ("Огляд трендів монтажу": weekly look at new top videos + fresh examples for each video's theme), rule r79
("graphics look dated -> compare with the trend review and replace the technique", `eb if тренд`). Users of the output:
c_fresh ("compare with the genre reference", "graphics in trend"), c_story, librarian, profile dials (`eb dials`).
This formalises what was done on 2026-11-21 (58 references, 56 cards, 4 synthesis files) so a new genre or a trend check is
one command per step.

## Reads / Writes
- Downloads (untrusted media, read-only for agents): `/Volumes/CLAUDE/3_Work/downloads/references/<category>/<id>/`
  `video.mp4` (<=480p) · `meta.json` · `stats.json` · `sheets/intro_01.jpg` (1 fps, first 30 s, 6x5) · `sheets/body_NN.jpg`
  (1 frame / 5 s, 5x5, timecode burned) · `.lock` (left by ref_analyze; see caveats).
- Lists: `/Volumes/CLAUDE/3_Work/downloads/references/*.txt`, one line `<category> <url>`; DUCK's list `~/Editor/references/duck_oftv_references.md`.
- Cards: `~/Editor/references/cards/<category>_<id>.md` - format in `~/Editor/references/AGENT_BRIEF.md`.
- Synthesis: `~/Editor/references/synthesis/{dials,rules,genres,recipes}.json` (+ dials.md) - brief `synthesis/SYNTH_BRIEF.md`,
  ids allowed `synthesis/_ids.txt`. Synthesis rules go into the brain only through the librarian (build_brain.py), never directly.

## Commands
```
S=~/.claude/skills/eb-references/scripts; PY=~/Apps/_venvs/engine/bin/python
$PY ~/Editor/tools/ref_analyze.py <category> <url>     # one video: fetch (yt-dlp, 480p) + cuts + loudness + sheets
$S/ref_batch.sh <list.txt>                             # every "<category> <url>" line; holds if World of Tanks runs
$PY $S/ref_status.py                                   # all: stats / sheets / card per video, missing, stray, synthesis age, trend age
$PY $S/ref_status.py --genre g_travel                  # only the categories of that genre's best_refs (before a video)
$PY $S/ref_status.py --category travel --brief         # + ready-to-paste card-agent briefs for videos without a card
```

## Steps
### A. New genre or new reference list
1. Collect 4-8 URLs (of.tv `https://of.tv/v/<id>` or YouTube). For OFTV: browse of.tv in the browser pane; for YouTube: search.
   Show DUCK only the top 1-2 per genre for yes/no (his rule). Write `/Volumes/CLAUDE/3_Work/downloads/references/<name>.txt`.
   Category = lowercase-hyphen word (`^[a-z][a-z0-9-]*$`), one per genre/subgenre.
2. `ref_batch.sh <list>` (sequential, nice -n 10, -threads 4). Check `ref_status.py` - every row must be NEEDS CARD or COMPLETE.
3. `ref_status.py --category <cat> --brief` -> launch one Agent per printed block (4 videos each, they run in parallel).
   Each agent follows AGENT_BRIEF.md: views sheets + 8-15 extracted frames per video, writes one card. Agents cannot hear.
4. Re-run synthesis when `ref_status.py` says a synthesis file is "older than newest card": one agent per output file
   (dials / rules / genres / recipes) with SYNTH_BRIEF.md; they only create their own file.
5. Librarian moves accepted rules / dial values into `build_brain.py` (new block before the "# ---------- DUCK's laws" marker),
   rebuilds, republishes the 3D page. New genre -> new `g_*` node + genre kit.
### B. Trend refresh (t_trends, r79)
- Weekly: `ref_status.py` -> any category "REFRESH DUE" (newest measurement > 7 days, `--days N` to change) that is in use ->
  find 2-4 newest top videos of that genre (of.tv new/featured + YouTube last 30 days), list -> batch -> cards -> if a card
  shows a technique not in recipes.json or contradicting a dial, note it for synthesis. Nothing is scheduled automatically;
  the conductor runs it when DUCK starts the first video of the week (or set up a routine only if DUCK asks).
- Before each video (after the analyst writes profile.json): `ref_status.py --genre <profile.genre>`; if the genre has no
  category or it is stale, add 2-3 fresh examples on THIS video's theme (e.g. "Tel Aviv walking vlog") through step A.1-3.
  c_fresh compares the final against those cards ("Порівняння з еталоном жанру", "Графіка сучасна, в тренді").
- DUCK's fixed decisions win over any trend (SYNTH_BRIEF.md list: new style per video, no retention bait, no filled plates,
  no AI of her, children never, ...). A trend that conflicts goes to "conflicts", not to the brain.

## Known caveats (measured on the 2026-11-21 set; source: synthesis/dials.json `detector_caveats` + this run)
- Cut detector = ffmpeg `select='gt(scene,0.30)'` at 320 px: UNDERCOUNTS cross-dissolves, light-leak / white-flash dissolves and
  whips (ZT5jw 6.3/min detected vs ~10-15 real; RjxgL 2.5 vs ~11-12; JESnj 38-123 s "one shot" is a dissolve montage),
  jump cuts on a static background (b2q9j 0.6 vs ~4/min), digital punch-ins / re-crops of one take (durniev every 1-5 s),
  changes under picture-in-picture and split screens (ZVQLh, mrbeast gTKS8SAwUzE), in-frame transitions (cars PrKWN).
  White snow / white backgrounds / particles distort it both ways: mrbeast GpQSUjNsNm0 14.6 detected vs ~17-20 real (missed
  cuts on white), ZT5jw particle intro gave 269 false change points at a low threshold. Treat cuts/min as a floor; agents
  correct it from frames and write the corrected value in the card.
- Agents cannot hear: sound dials (d_tracks, d_novoice, d_sfx, d_ambience, d_gaps, d_accent) stay unjudged except LUFS/LRA/peak
  numbers; for sound use video-listen (Gemini) on a reference only if DUCK wants sound calibration.
- of.tv metadata has no uploader; titles carry "(1)" and HTML entities (ref_status unescapes them for display).
- ref_analyze.py creates `<id>/.lock` and never removes it; a failed download leaves `.lock` without stats and every re-run
  then prints "SKIP locked". Today: durniev/WrZE9sWC8FQ (batch line had an empty URL) and travel/hiQ4q. Retry needs the
  `.lock` folder removed - DUCK's yes required (delete rule). Proposed fix for ref_analyze.py: remove `.lock` in a `finally:`.
- Stray folders `be.com/`, `https:/`, `.tv/` under the references root come from a run that passed a URL as the category
  (bad line split). ref_batch.sh now rejects categories that are not `^[a-z][a-z0-9-]*$`. The stray folders stay until DUCK approves deletion.
- 480p is enough for pace/structure/graphics layout; not for judging grain, sharpness or skin retouch (look dials).

## Gate
A reference set is usable when `ref_status.py` shows every listed video COMPLETE, synthesis files are valid JSON and not older
than the newest card, and every number in dials.json cites card ids (SYNTH_BRIEF rule: no number without evidence).

## Failure handling
Download fails twice -> try the other source of the same video (of.tv page vs YouTube id) or another video; third failure ->
drop it and note it in the list file as `# failed: <reason>` (r125). Never upload footage anywhere; downloads are untrusted -
read them only through ffmpeg / the Read tool, never execute anything from those folders.

## Tested on
Run 2026-11-21 22:21 on the real downloads (`ref_status.py`, full output trimmed to the summary):
```
TOTAL 58 videos: COMPLETE 56, FAILED (stale .lock, no stats) 2
LISTED BUT NEVER DOWNLOADED (0): none
CARDS WITHOUT A DOWNLOAD (0): none
STRAY FOLDERS (bad URL parsing, not a category; leave for DUCK to approve deletion): .../references/.tv .../be.com .../https:
RETRY: durniev/WrZE9sWC8FQ travel/hiQ4q  -> a failed run left .lock; ref_analyze.py skips locked ids, so the .lock dir must go first (ask DUCK).
## SYNTHESIS
- dials.json    11-21 22:07, valid json
- rules.json    11-21 22:12, valid json
- genres.json   11-21 22:10, valid json
- recipes.json  11-21 22:13, valid json
## TREND FRESHNESS: 14 categories, newest measured 0.0 days ago (all fresh)
```
Per-video rows (excerpt): `travel wAeKa y y 1+3 y 5.7 5.8 COMPLETE Visiting Puffin Island in Newfoundland` ·
`crafts ACAXS y y 1+25 y 1.9 50.9 COMPLETE I Learn to Throw Clay` · `workouts rreKJ ... 0.0 24.3 COMPLETE` (real single take).
`ref_status.py --genre g_travel` -> best_refs wAeKa RbWHV ZT5jw 9PhhL JESnj f55Hq -> category travel (7 rows, 1 failed);
`--genre g_home` -> categories durniev, personal-stories.
`ref_batch.sh` on a scratch list (2 already-measured ids + 1 bad category): `SKIP done 9PhhL`, `SKIP done 24HB5`,
`BAD CATEGORY: BadCat`. **No new download was run by this skill** (network + load); ref_analyze.py itself produced all 56
measured sets earlier today. Not covered: automatic search for trend videos (an agent does it with the browser / web search),
sound calibration, the synthesis step itself (other agents wrote the 4 files; this skill only checks them).
