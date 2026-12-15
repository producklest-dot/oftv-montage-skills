---
name: montage-director
description: Montage director ("режисер монтажу") for DUCK's OFTV edits - BEFORE any cutting or rendering it watches all raws, compares them with the script and writes the full storyboard as a second-by-second NODE PLAN (every piece, trim, zoom, insert, graphic, transition, sound, and every change to the script), plus the lists of inserts, pictures (stock / Claude / Google Flow / Grok), ready graphic presets and per-video edit rules, so the edit comes out dynamic, dense and tasty. Triggers - "режисер монтажу", "розкадровка", "нод-план", "план монтажу", "посекундний план", "віддивись матеріал і розпиши монтаж", start of every new edit after the raws are collected. No render and no edit happen in this skill; it ends with DUCK's OK on the plan.
---

# montage-director - the director's storyboard before the edit

DUCK, 2026-12-15 (voice, SAKURA Israel remake): the director "має зробити повністю розкадровку: де зум, що поміняти до сценарію,
що додати, які візуальні вставки, щоб це було динамічно, плотненько і вкусненько". Order he fixed (memory
`edit-process-director-order`): watch ALL raws -> structure -> node plan -> lists of inserts / rules / graphics / pictures ->
his OK on each step -> only then the edit. This skill is steps 1-4. It makes files, never video.

Reply to DUCK in Ukrainian, short; files in the job folder may be Ukrainian where he reads them (plans, reports), code and notes English.
Load `editor-brain` first (`eb start`, `eb genre <g>`, `eb if <situation>`); its laws and hard stops apply here.

## Inputs (job folder `~/Projects/MONTAGE/work/<model>-<date>-<topic>/`)
- `00_raw/video/*` all raws, `01_script/SCRIPT.md` the script, `10_analysis/` = per clip: `asr/<clip>.json` (whisper words),
  `sheets/<clip>.jpg` (contact sheet), `probe.tsv`. Made by `work/_cache/analyze_job.sh <job> <lang>` (one heavy job, sequential).
- DUCK's old notes on this model / video (memory, postmortems, Vladik reports) - read them before planning.

## Step 1 - watch everything (no skipping)
- Look at EVERY contact sheet with your own eyes and read EVERY transcript. One row per clip in `05_scenes/КАТАЛОГ.md`
  (+ `clips.json`): scene, seconds, what is in frame, what she says (short), quality (focus, shake, light, framing, head cut),
  people / children / brands / private data / religious-political items, usable ranges, best moments (smile, gesture, action).
- Child check on RAW before anything is planned (skill `eb-child-guard`): a shot with a child is dropped, never blurred.
- Clips that need a closer look than a sheet gives (action, B-roll, anything doubtful): pull frames at 1-2 fps for that clip only.

## Step 2 - structure: script vs footage
- `ЗВІТ_сценарій_vs_відзняте.md`: scene by scene - shot / partly / missing / extra; mandatory beats (teaser, greeting with OFTV,
  thanks to fans, final with OnlyFans); facts she states that need checking; what to ask the model to reshoot or voice (only if really needed -
  weak material is adapted, never "reshoot").
- Decide the story from what was really shot: order of sections, what is cut, what moves, what the teaser is, where the peak is.
  Every change to the script is written down with its reason.

## Step 3 - the node plan (second by second)
Files: `20_plan/НОД-ПЛАН.md` (DUCK reads this) + `20_plan/nodes.json` (the machine copy; regenerate the .md from data, never by hand -
reference generator: `work/rin-20261214-xmas-card/20_plan/build_nodes.py`).
- Base node = one piece of the final picture: `id` N01.., scene, `t0`, `dur`, picture (clip + raw seconds, or insert id),
  audio (her words in the original language + EN subtitle line, or music only).
- Nested nodes hang on a base node and on HER WORD, with their own seconds: `Z` zoom / punch-in (from-to %, slow or hard),
  `B` her own cutaway, `P` picture card, `ST` stock video, `GX` graphic (title, lower third, counter, map, price tag...),
  `TX` lettering, `TR` transition, `M` music change, `FX` sound, `CUT` trim inside the take (stumble, pause, repeat), `BLUR` brand / face.
- Header of the plan: total length, node counts by type, length per scene, the style in one paragraph, legend.
- Seconds are computed from piece lengths; at assembly every node is anchored to a word or a clip, not to a second.

Density and taste (the point of this skill):
- Something happens every few seconds: aim at an event every 1.5-3 s in talk, never an empty stretch over ~8 s without a reason.
- Relevance first (`edit-relevance-first`): every insert, zoom, card, sound sits on the word it illustrates. Nothing "for pace".
  A picture shows what she really says or shows, not the script word.
- Zooms: on a joke, a number, a name, a turn of thought; skip when her head is near the frame edge; no in-out ping-pong.
- Same-take jumps are hidden (cutaway, punch-in with headroom, or a soft blend), never left open; cuts only between phrases.
- Each video gets its OWN look: palette, lettering, transitions, music, ending - written next to the device lists of the last
  videos of other models with zero overlap (`graphics-unique-per-video`, `series-each-video-own-identity`).
- All on-screen text and the cover = custom lettering made for this video, no stock fonts (`cover-custom-lettering-only`).
- No filled plates under text, no cartoon Lottie icons, no code-drawn graphics by default, no paper / swish rustle SFX,
  never hide the lav mic, no whoosh on frame 0, one text graphic on screen at a time, nothing on her face.
- OFTV: no call to comment (OFTV has no comments), no brands / logos (plan the blur or the crop as a node), no children anywhere,
  no politics / religious dispute, private data hidden.

## Step 4 - lists that follow from the plan (filled with real, downloaded assets, not descriptions)
- `20_plan/ВСТАВКИ_список.md`: every P / ST / B / GX / TX node -> one row: id, node, what exactly, source, licence, status.
  Picture sources DUCK named: free stock (Pexels / Pixabay / Openverse / Commons, Mixkit video) · Claude-made (image tools /
  artifacts) · Google Flow · Grok (covers; her photo only as an edit of a real photo, never generated from scratch).
  Model herself is never AI-generated or "animated" from a photo.
- Graphics: for each GX / TX - draw new (who / what tool) or take a ready preset (LottieFiles, Mixkit, someone's free pack - write
  whose and the licence). Ready presets are welcome when they fit the video's own look.
- `20_plan/ПРАВИЛА_цього_відео.md`: the edit rules of THIS video - look, fonts / lettering, palette, zoom rules, subtitle style,
  music + sound rules, what is forbidden here, DUCK's old notes for this model turned into checks.
- `БАЧЕННЯ_монтажу.md`: one page - the idea, the look, the teaser, the peak, the ending, what will make it feel expensive.

## Step 5 - check before DUCK sees the plan
- A separate agent (not the one that wrote the plan) reads plan + catalogue and answers: every script beat placed or explained?
  every node's raw seconds exist and are usable per the catalogue? any insert not on its word? empty stretches? repeated devices?
  anything against the per-video rules or DUCK's old notes? Fix, then show.
- Show DUCK: total length, the look in two lines, 3-5 decisions that are really his (max 10), link to НОД-ПЛАН.md. One question.
- Nothing is RENDERED before his OK. But the plan he sees must already hold the REAL assets (DUCK 2026-12-15): every stock
  clip / picture picked and downloaded into 30_assets with licence, Flow / Grok pictures generated, music chosen per section
  (stock AND generated - Google Flow Music / flowmusic.app, Lyria), sfx picked, with a contact sheet + one music preview file.
  A plan with placeholders ("ST03 stock: city at night", "M2 calm") is NOT finished. Collect assets in parallel with writing
  the plan, not after it.

## Worked example
`work/rin-20261214-xmas-card/`: 05_scenes/КАТАЛОГ.md, 20_plan/НОД-ПЛАН.md + nodes.json (64 base nodes, 5:08),
ВСТАВКИ_список.md, БАЧЕННЯ_монтажу.md, 30_assets with SOURCES.md.

## Status
Written 2026-12-15 from the Rin prep + DUCK's dictation. First run as a skill: SAKURA Israel remake (`work/sakura-20261215-israel`).
Not yet proven end to end; update this section after DUCK's verdict on the Sakura plan.
