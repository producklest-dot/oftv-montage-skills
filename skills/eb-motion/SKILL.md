---
name: eb-motion
description: Motion stage of DUCK's OFTV editor brain (role `motion` "Графік", pieces gfx / inserts / style, law "Графіка - моя фішка", gap "бібліотека графіки й пресетів"). Makes a NEW style pack for every video from its own footage colours (palette, 2 OFL fonts, motion character, sfx family, recipe subset), renders every card / title / counter / route / name / final card as its own ProRes 4444 alpha layer at the project size (3840x2160 60 fps for Sakura) from 30_elements/gfx/G##/spec.json with the pure-code engine gfxkit (motion blur, true 3D yaw, free-zone placement away from face/body/subtitles, "behind the model" via person matte), registers stock/archive/AI/map inserts with licence and people flags, draws licence-clean route maps, keeps templates + fonts in ~/Editor/library with an index. Triggers - "графіка", "титри", "картки", "стиль-пак", "стиль відео", "пін локації", "маршрут", "лічильник", "фінальна картка", "ім'я на привітанні", "сердечка", "вставки", "сток", "мапа маршруту", "eb-motion", after the EDL lock + subs + blur.
---

# eb-motion - graphics, style pack, inserts

## HARD RULES (DUCK - never break; the engine refuses where it can)
- No filled plates / boxes / pills under text (G6). Legibility comes from placement, ink, a feathered local shade, an outline.
- **No brand logo, mark, icon or badge anywhere** (no OnlyFans logo, no dot/mark next to the word) and **no @handle** -
  her handle is unknown, never invent one. The final card is plain text: the word "OnlyFans" + her name ("Sakura") in the
  video's own type (DUCK 2026-11-22). `render_gfx.brand_guard` refuses `@` in any text and logo/icon/brand_mark/badge fields.
- No emoji over faces; no subscribe cards; no "coming up" text; graphics never cover her face; one accent idea per graphic.
- Text may sit BEHIND her (person matte) only if every letter stays >= 70 % visible over the whole hold.
- She is never AI-generated or animated.

## Round 3 engine guarantees (2026-11-22)
- **Legibility on rendered pixels** (`legibility.py`, the SAME code the critic imports): graphic composited over the real
  plate (plate-match floor, matte) at 5 hold frames; ink = the line's own glyph pixels, ring = composite 0.35 line-height
  around them (includes the graphic's own shade). Limit 4.5:1 small, 3:1 display (cap >= 34 px @1080), worst-frame p10.
  Fix ladder per line: re-ink with a pack ink -> feathered glyph-shaped shade (<= 0.62) -> tight outline -> next zone ->
  **REFUSED** (no render) unless `spec.allow_low_contrast` with a reason. The blanket scrim is gone (it blocked dark ink on
  white walls). Seen: SAKURA on the white wall 1.7 -> 4.1 (dark ink); final card refused on wall+door split -> moved to the door.
- **pos.zone honoured** (was ignored unless safe:false); replaced only when it hits her face or > 30 % body; a zone that
  touches her padded face is clipped sideways first. `render.json.zone_note` says what happened.
- **Tracking**: eb-vfx `surface.py` round 3 = reference-anchored KLT (no chained drift), similarity model for points, on the
  RAW clip (native fps, 4K detail), patch grows 160 -> 320 -> 480 px on textureless walls, point kept off her matte / Vision
  boxes, H **interpolated to the render fps** (round 2 stepped every other 60 fps frame = the 1.5 px "tremble"); a static
  plate (< 0.6 px range) is LOCKED (no track).
- **Palette**: the plate cast is scaled so no saturated pack colour turns > 6 deg hue (critic tolerance 8); floor <= 0.10.
- **Title behind her**: `title-behind-person.fit_letters` searches scale x baseline x position against the per-frame matte
  stack; every letter >= 70 % visible on every hold frame, else behind mode is dropped (`render.json.layout`).
- **Hearts**: designed burst from her hand, stratified fan away from the face, 3 depth tiers, far tier behind her only where
  >= 75 % of its path is visible, power3 single settle.
- **Final card**: plain text, kicker loses a trailing "on/at" (no line ends on a function word), name as a hand-font signature.
- **Section marker** = `chapter-word` (one device for every section), first shot of each section, best-legibility zone,
  tracked; `pos.quad` paints it onto a surface (plane_rect). Planner still manual: one per story section, 2-4 gfx/min evenly.
- **Route**: loops/detours removed + Chaikin smoothing; map eases in (no 1-frame pop).
- `style_pack.sfx_family` is now a library id (kenney_interface_sounds / soft / kenney_impact_sounds), prose in `sfx_family_desc`.
- zones.py / matte_fallback / style_pack use the shared `~/Editor/tools/ebvision.py`; subtitle band from subs/style.json y0.
- Speed: motion-blur buffers = swept bbox only, u8 conversion and matte multiply on the bbox only, held frames reused.

## Purpose
Graphics are DUCK's signature: 2-4 per minute, evenly spread, film level, never template-looking, a new style per video
(r91), no filled plates (G6), graphics live in the space of the shot (behind her, on surfaces, with shadow and
perspective, r80), every graphic declares a sound cue (G5/r22), nothing over her face/body or the subtitles (r19-r21, r64),
editor facts need two sources (r49), numbers only from her words (r88). This skill turns those laws into files.

## Reads
- `project.json`, `10_analysis/sources.json` (proxies `50_build/cache/proxy/F##.mp4` = raw time), `profile.json` (genre,
  model_energy, mood - optional), `words.json` (anchor word -> raw file + second), `20_plan/edl.json` (anchor clip).
- `~/Editor/library/graphics/RECIPES.md` + `references/synthesis/recipes.json` (recipe ids, timings, sound, critics).
- `~/Editor/library/fonts/index.json`, `~/Editor/library/graphics/index.json`.
- Person matte: `~/.claude/skills/eb-vfx/scripts/matte.py` when it exists (see "Matte interface").

## Writes (only these)
- `10_analysis/style_pack.json` (CONTRACTS style_pack/1 + extra keys `world`, `palette.paper`, `fonts.hand`, `palette_source`,
  `colours_sampled`, `recipes_ready`, `density`).
- `30_elements/gfx/G##/render.mov` (ProRes 4444, straight alpha, yuva444p10le) + `render.json` + `matte_<hash>/` (behind_model).
  `spec.json` is written by the agent/planner per CONTRACTS; this skill reads it.
- `30_elements/inserts/I##.json` (+ copied file with `--copy`).
- Library: `~/Editor/library/fonts/<id>/` + `index.json`, `~/Editor/library/graphics/templates/<recipe>/` + `index.json` (`used_in`).

## Steps
1. `eb stage motion` (rules, dials, critics), `eb genre <genre>`, `eb recipes`. Read the profile and story beats.
2. Style pack: `style_pack.py <project> --talk <talking raw ids> --world <world> --name ... --idea ...` - pick the world by
   looking at the footage (Tel Aviv = bauhaus "White City"); check the swatch sheet (`--sheet x.jpg`) with your eyes.
   Never reuse a previous video's pack (fonts already used by another video are penalised automatically).
3. Graphics list from the story (density 2-4/min, evenly spread, clusters only at real turning points, G2): mandatory beats
   first - name-tag + handle at the greeting, confetti-burst hearts at fan-thanks, final-card + OnlyFans at the end; travel kit:
   location-pin on every new place, event-caption on every price/rating she SAYS, progress-journey / route-line at stop changes,
   counter-roll on new stop/day, chapter-word on every section (one marker device for the whole video, r146).
4. For each graphic write `30_elements/gfx/G##/spec.json` (CONTRACTS gfx + template fields, see `template.json` of the recipe).
   Facts: `facts:[{claim, sources:[2 independent urls]}]` (fact template refuses otherwise). Numbers: `data.source` = word id.
5. Render: `render_gfx.py <project> G##` (cached by hash; `--force` to redo; `--preview` composites over the proxy and
   extracts in/hold/out jpgs). Read `render.json.self_check` (share of graphic pixels on face / body / subtitle band).
6. LOOK at f_in / f_hold / f_out of every graphic (manual check below). One fix = one graphic: change only that spec.
7. Inserts: `insert_add.py` per insert (licence, source, people flags); maps: `map_insert.py` + a `route-line` spec over it.
8. Hand off: `render.json.sfx_cues` to eb-sound (anchor `{"gfx":"G01","at":<t>}`), the gfx list to the critics below.

## Commands (python = `~/Apps/_venvs/engine/bin/python`, all heavy calls run `nice -n 10`, ffmpeg `-threads 4`)
```
python scripts/font_get.py "Bricolage Grotesque" ...          # Google Fonts repo (OFL/Apache only) -> library/fonts + index
python scripts/style_pack.py <project> --talk F84,F85 --world bauhaus --sheet /tmp/pack.jpg
python scripts/style_pack.py X --frames-from other.mp4 --talk-from other.mp4 --genre g_lifestyle --out pack.json --no-mark   # test pack
python scripts/render_gfx.py <project> G01 [--force] [--preview] [--size 1920x1080 --fps 30 for a draft]
python scripts/render_gfx.py --spec spec.json --style pack.json --out-dir DIR --proxy-dir <proxies> --preview   # outside a project
python scripts/zones.py VIDEO --start S --end E --debug zones.jpg   # free-zone finder alone
python scripts/insert_add.py <project> --kind map --file map.png --source "..." --licence "ODbL 1.0" --attribution "© OpenStreetMap contributors" --anchor-word W00300
python scripts/map_insert.py --style pack.json --stops "Jaffa:32.0553,34.7563" ... --out DIR [--source osm|ne|none] --coords-source "..."
python scripts/templates_index.py            # rebuild library/graphics/index.json
```

## Engine choice (measured 2026-11-21 on this Mac mini M4, shared with other agents, load 12-26)
Same test (swing card with photo + title, 3D yaw, motion blur, 3840x2160 60 fps, 4 s, ProRes 4444 alpha):
| engine | result |
|---|---|
| HyperFrames 0.9.30 (`npx hyperframes render --format mov --resolution 4k`) | **0 frames.** Run 1 hung 9.5 min (my comp also lacked GSAP). Run 2 (fixed, lint clean): 195 s "calibration-failed" -> 1 worker -> 0 frames after 245 s of capture, killed. A 1080p run hung at "Checking browser GPU". |
| Remotion 4.0.400 (`remotion render --codec=prores --prores-profile=4444 --scale=2`) | **0 frames.** npm install 2:00; own Chrome download 7.5 min then `spawn -88`; with HyperFrames' arm64 Chrome: "Timed out connecting to the browser" (6.5 min). |
| pure code (numpy + OpenCV + Pillow -> ffmpeg prores_ks) | **240 frames in 125.5 s** single process (8 blur samples). gfxkit with 6 forked workers: see "Tested on". |
Decision: **gfxkit** (`scripts/gfxkit.py`). Headless Chrome does not run reliably on this machine (2 engines, 5 attempts,
same symptom) - lesson x_8 "two failures -> change approach". gfxkit also covers every criterion: alpha ProRes 4444 / PNG
sequence (`out-dir/` ending in `/`), any size/fps, sub-frame motion blur (adaptive 8-48 samples, shutter from the style
pack), true perspective 3D yaw/pitch, JSON in / file out, fonts from files (variable axes by name), deterministic (pure
function of t), and the matte / zone work lives in the same process. Cost: design is written in Python, not CSS.
Gotchas fixed: pyobjc (Apple Vision) and an OpenCV thread pool in the parent deadlock forked workers -> Vision runs in
subprocesses (`zones.analyse_isolated`, `matte_fallback.py`) and `cv2.setNumThreads(1)`.

## Templates (ids as in RECIPES.md; `~/Editor/library/graphics/templates/<id>/template.py` + `template.json`)
location-pin · fact-in-empty-space · event-caption (price / rating) · progress-journey · route-line (+ map_insert) ·
counter-roll · chapter-word · swing-card · spec-number-behind (= the ONE device for every year/number fact) ·
title-behind-person (video title huge in the street, she is matted in front) · title-over-live · final-card (OnlyFans line =
hero) · name-tag (+ handle) · confetti-burst (variant hearts = fan-thanks). Each declares META: default dur, preferred zones,
hold_at, sfx, optional `track: False`; timing (in / hold / out, written to `render.json.timing`); sound cues. New template =
new folder with `META`, `build(spec, C)`, then `templates_index.py` (template.json "what"/"fields" mirror the docstring).

## Engine layers applied to EVERY graphic (round 2, render_gfx.py + platefx.py + world.py)
1. **World kit** (style pack `world_kit`, world.py): the video's own mark / rule / ornament / heart / texture drawn from the
   world (bauhaus: circle + half-circle, dot hairline, White City balcony quarter-arcs). Pins, end-signs, hearts, card icons
   all come from it -> one family. Never a map-app teardrop or emoji heart.
2. **Plate match** (default, PlateFX): blur matched to the plate (eb-vfx composite.match_blur_sigma), per-frame grain at the
   plate's noise sigma, 40 % of the plate's colour cast, black floor lifted to the plate's, light wrap 0.22 from the plate.
   Measured values land in `render.json.plate_fit`.
3. **Tracking** (eb-vfx surface.py): live plate -> `track: auto` point-tracks the zone centre; the point is moved OFF her
   matte automatically (she moves; the world does not). `pos.quad` [8 numbers TL TR BR BL] = plane track + the content is
   aspect-fitted into the quad (painted on the wall: ink colour, no shadow, no scrim). Rejected (logged, not applied) when
   step error p95 > 4 px, > 3 lost frames or a > 40 px jump. `spec.track {point, radius}` overrides; META `track: False` skips.
   `spec.camera {push, tilt}` = slow 3D push/tilt for inserts (maps).
4. **Line breaking by meaning** (gfxkit.break_lines, `C.lines`): never inside a name (names from the project's sources /
   style), no line ending on a function word, subject never torn from an auxiliary verb ("TEL AVIV / WAS"), no orphan,
   separators stripped, <= 12 % overflow allowed when meaning needs it.
5. **Readability guard**: WCAG contrast of each text sprite against the 480p plate (75th pct luminance); below 3:1 a soft
   backing (feathered, no edges) is added until it passes; cap height at 480p < 10 px is flagged (`render.json.readability`).
6. **Timing guard**: chars / 17 cps + 0.6 s + in/out must fit `dur`; `dur` is clamped to the reference span max x1.1
   (SPAN_MAX parsed from eb-gfx-critics/critics.py) -> `render.json.timing_guard`.
7. **Matte avoidance**: for behind_model the union of her matte over the whole span (`C.matte_union`) is known BEFORE layout:
   numbers / titles are placed where she covers the fewest glyphs; front sublines are fitted to the room she never enters.

## Placement / safe zone
`zones.py` (Apple Vision): faces (padded for hair/chin), bodies, hands over 5 frames of the span + edge-busyness + luma.
Zones scored: face x20, body x4, busy x0.8, +1.5 when on the face side; subtitle band from eb-subber style.json (else
y >= 0.80 H) is never used. `pos.zone` + `safe:false` forces a zone, `pos.rect` sets it by hand. NOTE: pos.zone "full" means
"anywhere in the frame" (hearts, title behind her) - it is NOT an opaque full-screen picture; that is `render.json.fullscreen`
(true only for inserts/maps), which eb-sync must use. Duplicate: eb-screen-critics `screen_critics.py zones` does the same
detection with other outputs -> proposal: one shared `~/Editor/lib/vision_zones.py` (detections + occ/lum/busy maps), both
skills keep their own choice logic.

## Matte interface ("behind the model")
`layer: behind_model` -> alpha x (1 - person matte) frame by frame (front layers - sublines, near hearts - are not cut), so
`render.mov` is laid OVER the clip. Matte: eb-vfx `matte.py VIDEO --start --end --fps --out DIR --scale 1920` ->
`DIR/alpha/*.png`; fallback `matte_fallback.py`. Tied to the plate range (in-point change = new hash = re-render).

## Inserts and maps
`insert_add.py` refuses: a child (hard stop), AI insert depicting her (r118), stock with clear faces (r123), missing
licence/source (r78). `map_insert.py`: OSM data via Overpass (3 public mirrors) = ODbL 1.0, attribution
"© OpenStreetMap contributors" burned into the map corner (required for produced works); Natural Earth = public domain;
`none` = drawn from coordinates only. No commercial tiles. Coordinates must come from a stated source.

## Gate (maker != critic)
c_spatial, c_stylec, c_motion, c_accent (+ c_picword for inserts / numbers, c_text for facts, c_child + c_private for
inserts, c_vfx for behind_model). eb-motion's own `self_check` numbers are evidence for them, not a verdict.

## Failure handling
r125: a graphic failing twice -> third attempt by another method (other recipe / other zone / next shot r20), else drop it
and say so in the report. Template crash -> fix the template once, re-render only that G##. Fork deadlock symptoms
(workers at 0 % CPU) -> make sure nothing ObjC / OpenCV-threaded ran in the parent; `workers=1` as a fallback.

## Manual check (the agent looks; no automation can judge "designed vs template")
For every G##: open f_in, f_hold, f_out (written by `--preview`) and answer: text on face/body/subs? readable at 480p?
does it sit IN the shot (shadow, perspective, behind her) or float? is the motion blur visible on f_in? one family with the
others? would it pass next to the Durniev card (references/cards/durniev_IvMRX51CTnE.md)? Write a one-line verdict.

## Tested on (2026-11-21/22, Sakura Tel Aviv proxies, machine shared with other agents, load 12-26)
- **Style pack** written to the project: `10_analysis/style_pack.json` "White City Field Notes" - world bauhaus, palette
  main #795e42 (Jaffa limestone, deepened) / accent #747ff8 (Jaffa shutter blue, from location clusters; her outfit is black,
  chroma 2-3, so the outfit rule fell back to location) / text #fcf5f2 / shadow #21170a; fonts Bricolage Grotesque (title) +
  Rubik (body, has Hebrew) + Caveat (hand); motion smooth (in 500 ms, out 300, overshoot 1.5 %). 83 frames sampled, 4 min.
  Second pack for a different video (MALIKA "Holly Golightly" final, --frames-from): olive #646540 / amber #ba7d42,
  Instrument Serif + Archivo, editorial, lively - clearly different. Swatch sheets: scratch `stylepack_sakura.jpg`, `stylepack_malika.jpg`.
- **13 graphics rendered** over real 4-7 s proxy excerpts (scratch `/Volumes/CLAUDE/3_Work/scratch/eb-motion/tests/`), drafts
  1920x1080 30 fps for all 13, finals 3840x2160 60 fps ProRes 4444 alpha for 9 (see the final table in the report /
  `tests/final/*/render.json`). Frames in/hold/out looked at for every one; bugs found by looking and fixed: counter window
  not clipping, word spaces lost (variable-font optical size mismatch), late-binding y in final-card, glow/core offset in
  route-line, scrim showing as a grey box, accent melting into blue sky (contrast rule added), number subline crossing her body.
- behind_model tested with **eb-vfx/scripts/matte.py** (vision backend) on F59 (spec-number-behind) and F85 (hearts):
  hair edge clean at 200 % on F59; first draft ran on the Apple Vision fallback (`matte_fallback.py`).
- Map: OSM Overpass (2nd mirror after a 502) -> real Tel Aviv coastline + roads in the palette, ODbL attribution burned in;
  route-line over it. insert_add tested incl. the 3 refusals (child / AI of the model / stock with clear faces) on a scratch project.
- 4K60 render times (6 workers, load 19-25): location-pin 270 f 184 s · swing-card 270 f 275 s · counter-roll 156 f 228 s ·
  spec-number-behind (matte) 240 f 492 s · title-over-live 276 f 251 s · final-card 420 f 219 s · hearts (matte) 228 f 267 s ·
  fact 240 f 134 s · route-line 330 f 207 s. Drafts 1080p30: 6-48 s each. Output verified: prores yuva444p12le 3840x2160 60/1.
- Self-check (alpha > 0.2 at hold vs Vision boxes): on_face 0.0 for every non-matted graphic; on_subs 0.0 after the swing-card
  stack fix; on_body up to 0.37 is box coarseness (arm spans), confirmed by looking.
- Not tested: real anchors (no words.json / edl.json yet -> plates given as `plate{f,s}`), the assembler laying render.mov over
  the timeline, eb-sound consuming sfx_cues, the critics on these renders, PNG-sequence output, Natural Earth source.

## Tested on - round 2 (2026-11-22, same 9 Sakura plates, after the eb-gfx-critics verdict 0/9)
- Scratch: `/Volumes/CLAUDE/3_Work/scratch/eb-motion/r2/` (specs G##/spec.json, `run.sh draft|final`, final/ 4K60 ProRes 4444
  yuva444p12le, critic pre-check in `critic/40_checks/`). Critic scripts run by the maker as a PRE-check (measure, strips,
  critics); the c_fresh look must still come from a separate agent (maker != critic).
- 4K60 render times (6 workers; machine shared, load 5-18 during the batch): G01 pin 270 f 35 s · G02 swing 270 f 131 s ·
  G04 counter 157 f 88 s · G06 number+matte 216 f 105 s · G07 title+matte 120 f 131 s · G09 final 420 f 235 s · G10 hearts+matte
  216 f 85 s · G11 number 228 f 89 s · G13 map 180 f 53 s. Drafts 1080p30: 3-27 s.
- Critic pre-check after round 2: c_accent PASS (was FAIL); k_stylec_0 one device for years PASS; swing entry 0.30 s (refs
  0.27-0.40); remaining FAILs: k_motion_1 tremble on tracked graphics (see limits), k_stylec_1 colours 10-19 dE off the pack
  (plate match cast/light wrap shifts them), k_gfx_read contrast on pale/stone plates and some OCR false positives on plate signs.
- Bugs found by looking in round 2 and fixed: auto track point sat on HER (graphic followed her body; max step 120 px) -> point
  moved off the matte + jump guard; hearts travelled 100-200 px and hid behind her -> outward burst; door text clipped at the
  frame edge; title clipped by track travel; sublines crossing her arm / clipped at the left edge -> fitted to free room; the
  render cache ignored engine code changes -> engine source hash in the key.

## Known limits (honest, against the Durniev bar) - after round 2
- k_motion_1 vs tracking: a graphic correctly locked to a handheld plate moves with its shake (1-1.4 px steps); the critic
  measures render.mov alone and calls that a tremble. Proposal: for `plate_fit.track` graphics measure motion RELATIVE to the
  plate. Smoothing the track would make the graphic slide on the wall instead.
- Plate match vs palette: grain + 40 % cast + light wrap move rendered colours 10-19 dE00 off the pack (k_stylec_1). Proposal:
  the critic compares against the pack colours after `plate_fit.cast_ab`, or eb-motion drops cast to ~20 % for ink.
- Contrast: re-ink (pack's other ink) only on calm plates; on stone / foliage / pale facades the light text stays and gets a
  soft backing, which the critic's ink-vs-plate measure does not count. G06 (pale wall), G07 "in one day", G02 stone stay < 3:1.
  The maker's estimate (proxy plate) reads higher than the critic (raw HLG plate) by 0.3-1.5.
- G01 painted name is small on the facade (quad = clean wall strip); the sub line is lost at 480p. G13 route has OSRM detours
  (loops at Carmel / Sarona) and the end mark reads as a plain disc on the light map; the camera push/tilt is subtle.
- (round 3) no handle at all: DUCK rule - 'OnlyFans' + her name, never an @handle.
- No object matte (a word cannot go behind the clock tower, only behind a person). One handwriting font in the library.
- zones.py duplicates eb-screen-critics `screen_critics.py zones` (proposal: one shared vision_zones lib).

## Known limits - round 1 (kept for history)
- Clean and readable, not yet "film level": no lighting/colour match of the graphic to the plate (grain, softness, light wrap),
  no camera tracking (graphics do not move with a handheld shot - eb-vfx has surface/point tracking; not wired here yet),
  no object matte (a word cannot go behind the clock tower, only behind a person).
- Hearts and pins are flat vector shapes; a drawn/illustrated "world" (Durniev cartoon layer) does not exist - each world is
  typography + simple geometry. The library has one handwriting font (Caveat) so `fonts.hand` repeats across videos.
- 4K60 renders are slow under load: 150-490 s per 3-4.5 s graphic (6 workers). counter-roll rebuilds its window each frame.
- zones.py person boxes are coarse (arm spans inflate `on_body`); the subtitle band is a fixed 80 % H until eb-subber's style exists.
- Word wrap is simple (balanced by width): "TEL AVIV IN / ONE DAY", "THE YEAR TEL / AVIV..." - a human would break by meaning.

## Round 2 (2026-11-22)
- Legibility guard: LIGHT ink is kept first with a soft local dark shade (alpha up to 0.90, wider blur); re-ink to dark is the fallback (pale walls usually still need it), then outline.
