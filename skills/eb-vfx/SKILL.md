---
name: eb-vfx
description: In-frame VFX ("оживлення в кадрі") of DUCK's OFTV editor brain - piece `vfx`, critic `c_vfx`, gap "оживлення в кадрі", rules r55 r56 r76 r80 r102 r116 r118 r187 r198. The shared SPATIAL TOOLBOX - per-frame person matte (Apple Vision, cached), surface / point / hand tracking with homography and error report, compositor that puts an object or word INTO the real shot (behind her via matte, standing on a table with contact shadow, in her hand, in front) with colour / grain / softness match, motion blur, light wrap, spot-intrusion check, plus object sourcing (free-licence photo + local cut-out, code-rendered emissive objects) and the c_vfx critic with 200 % crops for the looking agent. Triggers - "оживлення", "оживи в кадрі", "домалюй об'єкт", "щоб пробіг по столу", "меч у руці", "слово за нею", "текст за моделлю", "неон на стіні", "цифри за нею", "маска моделі", "matte", "трекінг поверхні", "c_vfx", "eb-vfx"; also called by eb-motion for every `behind_model` graphic.
---

# eb-vfx - in-frame VFX and the spatial toolbox

## INTERFACE (other skills rely on this - do not change without updating eb-motion)

### matte.py -> person matte
```
~/Apps/_venvs/engine/bin/python ~/.claude/skills/eb-vfx/scripts/matte.py <clip> (--range S E | --start S --end E) [--fps F] --out <DIR>
      [--backend vision|instance|birefnet|mediapipe] [--scale W] [--temporal 0.5] [--no-refine] [--largest] [--preview]
```
- `<clip>`: the plate you will composite on (proxy `50_build/cache/proxy/F##.mp4` or raw `00_source/F##_*.MOV`). Times S/E are
  seconds in THAT file (= raw time; proxies keep raw time). Rotation is applied (size = decoded size).
- Output, always:
  - `<DIR>/000000.png, 000001.png ...` (symlinks) and the same files in `<DIR>/alpha/` - 8-bit grey PNG, **255 = her (opaque, in
    front), 0 = background**, straight alpha, **same pixel size as the decoded clip** (or `--scale W`).
  - frame `i` = clip time `S + i / fps` where fps = `--fps` if given (use the RENDER fps, e.g. 60 for 4K60 graphics) else the clip fps.
    The first frame is the first decoded frame at or after S (ffmpeg accurate seek); count = frames ffmpeg returns for [S, E).
  - `<DIR>/matte.json` (`schema matte/1`): `size [w,h]`, `fps`, `frames`, `range`, `backend`, `speed {s_per_frame, s_per_clip_second}`,
    `quality {jitter_mean, jitter_p95, jitter_raw_mean, holes_frames, islands_frames, area_jump_count, area_jump_frames}`,
    `per_frame [{i, t, jitter, area, holes, islands}]`, `cache_dir`.
- Cache: `/Volumes/CLAUDE/3_Work/cache/eb-vfx/matte/<key>/`, key = clip content hash + range + backend + size + fps + params +
  code VERSION. A cut change (new in-point) = new key = recomputed; same request = instant.
- Compositing rule for "behind her": `out = plate*(1-g) + gfx*g` with `g = gfx_alpha * (1 - matte/255)`.
  If the gfx is rendered at another size than the matte, resize the matte bilinear (never nearest).
- Before trusting a matte: `area_jump_count` must be 0 on the frames you use and `jitter_mean <= 0.05` (see Gate). Otherwise
  move the graphic away from her edge, shorten it, or choose another shot.

### surface.py -> track (plane / point / hand)
```
surface.py <clip> --range S E --out track.json --mode plane --quad x1,y1,x2,y2,x3,y3,x4,y4 [--matte DIR] [--preview]
surface.py <clip> --range S E --out track.json --mode point --point x,y [--radius 120] [--matte DIR]
surface.py <clip> --range S E --out track.json --mode hand [--which Left|Right|any]
```
Coordinates = pixels of the FIRST frame of the range (reference frame) at clip size. `track/1` json: per frame
`H` (3x3, reference px -> this frame px), `quad`, `pt`, `inliers`, `step_err_px`, `drift_px`; hand: `palm`, `angle_deg`,
`scale_px`, `lm` (21 landmarks), `filled`. `quality`: `step_err_median_px`, `step_err_p95_px`, `drift_max_px` (independent SIFT
re-match to the reference every 10 frames; the chain is re-anchored when it drifts > 1.5 px), `lost_frames`,
`camera_motion_total_px`; hand: `detected_ratio`, `jitter_px_median/p95`.

### composite.py -> render + spec
See "Commands". Writes `<out>/render.mp4|.mov` + `<out>/stats.json`; with `--project --vfx-id` also
`30_elements/vfx/V##/spec.json` (+ copies of render and stats there). spec = CONTRACTS gfx shape + `object`, `contact`, `shadow`,
`count_limit`, plus `src {f, path, s, e}`, `asset {kind, source, licence, depicts_model:false}`, `files {render, stats, matte, track}`,
`measured {...stats summary}`.

## Purpose
DUCK: things she talks about appear IN her real shot - a little creature runs over her table, a glowing sword in her hand, the
key word on the wall behind her - with their own sound. Few (3-6 per video), each polished; a weak one does not go in (r56,
replace by ordinary graphics). "Similar but own" (r76): never a copy of a famous character, meme or logo. She is never
synthetic (r118): only the added objects are generated / drawn. Text and objects sit BEHIND her or ON surfaces (r80), never
floating on top of her.

## Reads
- `10_analysis/words.json` (anchor word -> file + second), `10_analysis/shots.json` (`child`/`child_like` shots are never used),
  `10_analysis/style_pack.json` (colours/fonts for words), `10_analysis/profile.json` (`d_vfx`), `20_plan/edl.json` (clip ranges),
  `30_elements/sfx/sfx.json` (critic: sound anchored to the vfx), proxies / raw clips.
- `~/Editor/library/graphics/RECIPES.md`: title-behind-person (1), key-number-in-space (26), card-on-surface (51),
  object-glow (56), neon-word-wall (63), gesture-trigger (64), particles-across-cut (65), composited-gag (66),
  spec-number-behind (92). Reference card `~/Editor/references/cards/durniev_IvMRX51CTnE.md` devices 7, 8, 12, 14.

## Writes (only these)
- `30_elements/vfx/V##/spec.json`, `render.mp4|mov`, `stats.json` (maker), `40_checks/c_vfx__vfx.json` (CONTRACTS v2) + `40_checks/c_vfx/V##/*.jpg|png`
  (critic, different agent), `40_checks/c_vfx_look.json` (the looking agent).
- Cache `/Volumes/CLAUDE/3_Work/cache/eb-vfx/` (mattes, overlay frames). Scratch `/Volumes/CLAUDE/3_Work/scratch/eb-vfx/`.
- Assets: `30_elements/vfx/V##/asset/` (object png / sequence + `asset.json` with source + licence).

## Steps (maker)
1. `eb piece vfx`, `eb critic c_vfx`, `eb if оживлення`, `eb if мем`, `eb recipes за`. Read profile `d_vfx` (genre target 2-4;
   DUCK's own range 3-6 wins).
2. Candidates (r55, r116, r187, r198): scan words.json for vivid nouns she names / fantasies / jokes / numbers / clear gestures.
   For each: anchor word id, the shot under it (edl clip), what appears, where it lives (wall behind / table / hand / sky).
   Keep 3-6 strongest; spread them (not 2+ in the first 50 s, k_ref_61). One per beat.
3. Shot check before any work: shot `usable`, no child (hard stop - also LOOK at the frame: in this test F50 has a child-sized
   figure in the background and was rejected), the spot stays free for the whole duration (no hand/bowl/person crossing it -
   look at 3 frames; composite reports `spot_intruded_frames`), she is not moving so fast that the matte drops limbs
   (`area_jump_count`).
4. Object (see "Object sourcing"): own, licence recorded, never her, never a famous character. Emissive things (orbs, neon,
   sparks, magic) are the safest: they need no shadow and light hides small edge errors.
5. `matte.py` (if anything is behind her or her hand/body must pass in front) -> look at `preview/*_crop200_*.png`.
6. `surface.py` (plane for table/wall/floor, point for a small spot, hand for "in her hand") -> check quality numbers and
   `--preview` video.
7. `composite.py` with `--layer behind|surface|front`, `--fit billboard|plane`, `--shadow-dir` read off real shadows in the shot.
8. Sound: every VFX needs its own sfx (r62/G5): add an event to `30_elements/sfx/sfx.json` with `"anchor": {"vfx": "V01", "at": "in"}`
   via eb-sound (this skill cannot hear).
9. Hand to the critic (another agent): `c_vfx.py <project> --crops`, look, fill `c_vfx_look.json`, re-run `c_vfx.py`.
10. FAIL twice on the same VFX -> drop it and use ordinary graphics (r56, r125/r33). Never patch the finished video (x_0).

## Commands
All: `PY=~/Apps/_venvs/engine/bin/python; X=~/.claude/skills/eb-vfx/scripts`, run with `nice -n 10`; ffmpeg pipes use `-threads 4`.
```
# word behind her, tracked to the wall/facade plane
$PY $X/matte.py $CLIP --range 20 23 --out $W/matte --preview
$PY $X/surface.py $CLIP --range 20 23 --out $W/track.json --mode plane --quad 1150,80,1680,80,1680,1000,1150,1000 --matte $W/matte
$PY $X/composite.py --plate $CLIP --range 20 23 --out $W/V01 --overlay word.png --layer behind --matte $W/matte \
    --track $W/track.json --fit plane --anchor 1380,300 --anchor-at center --height 260 --fade 0.15 --pop 0.3 \
    --project $PROJ --vfx-id V01 --anchor-word W00123 --text "SHALOM" --recipe title-behind-person --asset-kind code --asset-licence "OFL font"
# object standing on a table (camera moves)
$PY $X/surface.py $CLIP --range 20 25 --out $W/table.json --mode plane --quad 1300,905,1900,915,1915,1075,1240,1075 --preview
$PY $X/composite.py --plate $CLIP --range 20 25 --out $W/V02 --overlay obj.png --layer surface --track $W/table.json \
    --anchor 1480,990 --height 135 --t-in 0.5 --pop 0.3 --shadow 0.7 --shadow-dir 0.2,-0.1 [--matte $W/matte]
# glowing thing above her hand
$PY $X/surface.py $CLIP --range 20 23 --out $W/hand.json --mode hand
$PY $X/composite.py --plate $CLIP --range 20 23 --out $W/V03 --overlay orb_dir/ --layer front --track $W/hand.json \
    --anchor 866,620 --anchor-at center --height 170 --shadow 0 --emissive
# objects
$PY $X/object_asset.py search "pomegranate fruit white background" --out $W/search     # Wikimedia Commons, free licences, sheet.jpg
$PY $X/object_asset.py fetch "File:Pomegranate on white.jpg" --out $W/pom                # 1920-px file + asset.json (licence)
$PY $X/object_asset.py cutout $W/pom/source.jpg --out $W/pom/object.png --kind cc_by --licence "CC BY-SA 4.0" --source <page>
$PY $X/object_asset.py procedural orb|crystal|spark --out $W/orb --frames 90 --color "#ffb347"
$PY $X/make_text.py "TEL AVIV" --out word.png --height 400 --fill "#ffe9c4" --glow "#ff8a3d" --glow-r 14   # TEST words only
# register an approved render as V## without re-rendering (args come from <out>/stats.json)
$PY $X/register.py $W/V02 --project $PROJ --vfx-id V02 --anchor-word W00456 --object "pomegranate" --contact table --asset-kind cc_by --asset-licence "CC BY-SA 4.0" --asset-source <page>
# critic (other agent)
$PY $X/c_vfx.py $PROJ --look-template ; $PY $X/c_vfx.py $PROJ --crops
```
composite.py options: `--t-in/--t-out` (s from range start), `--fade`, `--pop` (scale-in with 8 % overshoot), `--shadow` opacity,
`--shadow-size`, `--shadow-dir dx,dy` (fraction of object width, in the surface plane), `--no-match`, `--emissive` (no exposure
pull, no light wrap), `--motion-blur` (shutter fraction, default 0.5 = 180 deg), `--light-wrap` (0.12), `--codec h264|prores`,
`--keep-audio`.
What composite does per frame: premultiplied warp (no dark fringe) -> placement from track (billboard: anchor point + local
scale/roll of H; plane: whole overlay warped by H; hand: palm + rotation + scale) -> colour match (plate's neutral cast 60 %,
chroma pulled toward the plate's p90, exposure pulled 40 % toward local level unless emissive, blacks lifted to the plate's 1 %
floor) -> softness match (textured: fine-detail ratio; flat graphic: synthetic edge table) -> luma grain at the plate's measured
sigma -> motion blur from anchor velocity -> light wrap -> contact shadow (AO line + soft directional, drawn IN the plane and
warped by H) -> layer order with her matte -> metrics (edge halo fat/thin, share hidden by her, spot intrusion).

## Object sourcing (what actually works on this Mac, 2026-11-21)
| Way | Status | Notes |
|---|---|---|
| Free-licence photo (Wikimedia Commons API, CC0/PD/CC BY/BY-SA) + Apple Vision foreground cut-out (`object_asset.py`) | **tested** - pomegranate, clean edge | originals are rate-limited (HTTP 429) -> uses 1920-px thumbnails; BY needs credit in the description (recorded in asset.json) |
| Code-rendered emissive objects (orb / crystal / spark burst RGBA sequences) | **tested** (orb) | own licence; best for "magic" moments; real 3D (creature running) needs Blender - **not installed** |
| AI image of an OBJECT (never her) + cut-out | not available now | nano-banana-2 MCP: no GEMINI_API_KEY; HF Qwen-Image-Fast space needs an HF token after ~3 images (memory image-generation-options). If a key appears: generate on plain background -> `object_asset.py cutout`. |
| eb-motion gfxkit (text, numbers, neon words) | owned by eb-motion | composite.py accepts its alpha .mov / png sequence directly |
| Animated creature (the "Grogu runs across the table" idea) | **not covered** | needs a rigged 3D asset (Blender + CC0 model, e.g. Poly Haven / Quaternius) or an AI video of the creature on green; neither is set up. Do not fake it with a sliding still - r56. |

## Gate
- `c_vfx` PASS (all checks, with agent look); `c_spatial` (eb-screen-critics) for words behind her; `c_sfx` for the sound;
  `c_child` is a hard stop on the shot itself.
- Numbers the maker must see before handing over: matte `jitter_mean <= 0.05`, `area_jump_count == 0`; track
  `step_err_p95_px <= 0.5`, `drift_max_px <= 0.4 % of width`; `spot_intruded_frames` empty; text `hidden_by_her_mean <= 0.25`;
  edge `halo_out_mean` (fat matte rim) and `halo_in_mean` (cut hair) <= 0.4; per-letter: first/last glyph not hidden,
  <= 3 glyphs hidden (`letters_hidden_max`); `max_frame_step_px` <= 2 on a calm camera.

## Failure handling
- Matte boils / limbs drop (fast turn, motion blur, hair in wind): move the graphic off her edge (above head, other side), shorten
  to the stable frames, or try `--backend birefnet` (best hair edge, but ~11 s/frame under load - only for 1-3 s hero shots).
- Track drifts: smaller/more textured quad, exclude her with `--matte`, shorter range; still bad -> `point` mode on a corner.
- Something enters the spot: other spot or other shot; occluding the object by the bowl/hand needs a matte of that object
  (not built - see limits).
- r125 / r33: third attempt only by another method; after that drop the VFX (r56) and tell eb-motion to use a normal graphic.

## c_vfx critic (maker != critic)
`c_vfx.py <project> --crops` writes `40_checks/c_vfx__vfx.json` (ebio.check) with: k_vfx_0 perspective+light, k_vfx_1 shadow+contact,
k_vfx_2 not covering her, k_vfx_3 tied to her words (anchor word exists, same file, starts within 1.0 s of it), k_vfx_4 not
cheap (matte jitter, edge halo + agent), k_vfx_5 own sound (sfx event with `anchor.vfx`), k_ref_52 sticks (track numbers or
agent), k_ref_61 not clustered in the first 50 s (timeline), k_vfx_count 3-6, k_vfx_copyright (licence recorded, not her, agent:
no famous character). Threshold sources are in the header of `c_vfx.py`.
**Manual part (agent look - required, a check without it FAILS):** run `--look-template`, then for every V##:
1. open `40_checks/c_vfx/V##/start|mid|end_full.jpg` and `*_crop200.png` with the Read tool;
2. also extract 6 consecutive frames around the fastest motion of the object (`ffmpeg -ss <t> -i render -vframes 6`) and compare
   the object position against a fixed plate detail -> `sticks_no_float`;
3. answer each key in `c_vfx_look.json`: `real_at_normal_speed` (would a viewer notice it is pasted?), `edge_clean_200pct`
   (no rim of wall colour around hair, no letters cutting strands), `light_and_perspective_ok` (shading side, size vs nearby real
   objects, shadow direction like real shadows), `sticks_no_float`, `not_cheap`, `no_copyright_character`,
   `object_matches_words`, `not_on_her_face_or_body`; list the files in `looked_at`; write honest `notes`.

## CONTRACTS v2 alignment (crystalliser, 2026-11-22) - OPEN for this skill
- v2 asks eb-vfx to export an ALPHA layer (`files.render` = ProRes 4444 / qtrle with alpha over a transparent plate, `files.baked`
  = the current composited mp4 for review). Today `composite.py` writes only the baked, ungraded plate -> the assembler places
  it opaque and warns ("NOT graded like its neighbours"). Not changed here (compositor rewrite = its own task).
- sfx anchor `{"vfx":"V01","at":"in"}`, spec fields `src`, `asset`, `files`, `measured`, and the looking-agent file
  `40_checks/c_vfx_look.json` are in CONTRACTS v2. Report name now `c_vfx__vfx.json` (via ebio.check). Shared Apple Vision helper:
  `~/Editor/tools/ebvision.py` (vision_seg.py keeps its own segmentation requests).

## Tested on (2026-11-21, Sakura Israel proxies 1080p, raw 4K HEVC HLG; scratch /Volumes/CLAUDE/3_Work/scratch/eb-vfx/)
**Machine was heavily loaded by parallel agents (load average 11-20) - every speed number below is pessimistic.**

Matte backends, same frames, looked at green composites + 200 % edge crops (`bench/`, `frames/crop_*.jpg`):
| backend | speed (loaded) | edge | verdict |
|---|---|---|---|
| Apple Vision person segmentation, accurate (default `vision`) + interior hardening + guided-filter refine + flow-warped temporal blend | single 4K frame 0.09 s unloaded; full pipeline 1080p 0.36-0.95 s/frame, 4K 1.90 s/frame (= 17-29 s per 1080p clip-second at 30 fps, 57 s per 4K clip-second) | soft but clean hair, no halo on F87 at 200 %; jitter 0.028-0.041 on home talk | **chosen** |
| Vision person INSTANCE mask (`instance`) | 1080p 0.12-0.19 s/frame, 4K 1.0 s/frame | sharper, but merged a street sign into her (F48) and specks | fallback only for clean backgrounds |
| MediaPipe selfie multiclass 256 (`mediapipe`) | 0.03 s/frame model, 0.43 s/frame pipeline | 256-px mask: soft wall-coloured halo around hair | rejected |
| BiRefNet-lite (`birefnet`, torch MPS fp16, weights ~/Apps/_resources/models/birefnet_lite, MIT) | 11 s/frame at 1024 under load; torch import 330 s + model load 1090 s from the SSD under load | cleanest hair edge of all | hero shots only, if the machine is idle |
| SAM2 / MatAnyone | not tried (not installed; would need GB downloads + their own runtimes) | - | not covered |
Raw Vision masks are 0.5-0.8 INSIDE small/dark figures (F48 legs) -> fixed by `harden()`. On a fast turn (F48 walking 0.5-3.5 s)
the shoulder + arm dropped out in single frames (jitter 0.11-0.12) -> `area_jump` metric + Gate added; such shots get the word
above her head, not across her body.

Tests (renders in `a/` and `b/`, frames + 200 % crops looked at with the Read tool):
- (a1) home F87 20-23 s, word "SHALOM" behind her head, plane-tracked: hair edge over letters clean at 200 %, no rim
  (halo fat 0.08 / thin 0.04). Defects found and FIXED: whole frame black (NaN grain on flat white wall), 2.5 px blur on flat text
  (blur matcher), dark 'sticker outline' around letters (straight-alpha warp -> premultiplied), 3.9 px pop when the tracker
  re-anchored (-> gradual correction, max frame step now 1.0 px). Placement defect found: her head hid "AL" (unreadable) and
  in v2 the whole "S" ("HALOM") -> per-letter metric + critic rule added. Would a viewer notice? As a deliberate graphic behind
  her it reads right; it is a flat title, not "painted on the wall" (use `--place-quad` for that).
- (a2) outdoor walk F48 0.5-3.5 s (handheld, she walks away), "TEL AVIV" glowing word on the facade above her, tracked to the
  building: track step error p95 0.12 px, drift <= 0.9 px, stays on the building while the camera moves; head edge over the
  letters clean at 200 %. F50 (night plaza) was REJECTED for this test: a child-sized figure in the background (hard rule).
- (b1) pomegranate (Wikimedia CC BY-SA 4.0 photo + Vision cut-out) on the mosaic table F45 20-25 s, handheld drift 20 px: sticks
  (no visible slide in 6 consecutive frames), contact shadow, softness/grain matched. Honest: passable for 2-3 s; at 200 % the
  photo's own studio light and a slightly sparkly grain show it is added. Not hero quality.
- (b2) same object on the café table F12 42-47 s (camera moves 40 px): at the first spot she PUT HER BOWL DOWN ON IT - the
  pomegranate was drawn over the bowl, shadow on the bowl = obvious fake. -> spot-intrusion check (F12 flagged frames 185+,
  F45 none). Moved to a free spot (v3): sticks, no intrusion; light still mismatched (scene backlit by the window, object
  front-lit) - an agent must pick source photos with matching light direction.
- (b3) code-rendered glowing orb at her fingertips F45 20-23 s (MediaPipe hand: found in 100 % of frames, palm jitter median
  1.1 px): v1 too small, swung around the wrist (followed hand rotation), visible square edge of the glow -> upright follow,
  clamped scale, faded asset border, `--blend screen`; v3 lights her fingers and moves with the hand - the most convincing of
  the tests ("magic light in her hand"); not a hero sword, but the pattern works.
- Perspective word: F48 "TEL AVIV" with `--place-quad` on the facade reads as mounted on the building (v3). The independent
  critic found a muddy orange glow inside the letter gaps (glow drawn with normal "over") -> use `--blend screen` for any glow
  / neon layer.
- c_vfx on a scratch copy (`testproj/`, FAKE words.json/sfx.json made only for the test, 4 VFX) + an INDEPENDENT subagent
  doing the look (`40_checks/c_vfx_look.json`): verdict FAIL, matching what I saw - V01 first letter hidden (numeric letter
  rule AND agent), V02 contact shadow too weak / object a bit sharper and speckled vs the table (agent; numeric shadow check
  only tests presence -> use `--shadow 0.9` for small objects), V03 walking-shot matte jitter 0.119 > 0.05 + glow mud,
  V04 bowl put on the object (spot-intrusion numeric AND agent "floats"). Without the look file every look-based check FAILS.

NOT covered / known limits:
- No animated creature ("runs across the table"): no Blender / 3D pipeline, no AI image/video key - see Object sourcing.
- Occlusion by real OBJECTS (bowl, glass, her held tray) is not built: only her person matte occludes. The intrusion check
  only detects the problem.
- The 200 % crops of `c_vfx.py --crops` are centred on the object, not on where her edge crosses a word: the looking agent
  must also crop the letter she overlaps (the subagent had to do this by hand for V01).
- No relighting: an object keeps its photo's light; shadow direction is set by hand (`--shadow-dir`).
- Matte on fast motion / motion-blurred limbs is unreliable (Vision); thresholds are provisional, measured on 4 Sakura shots.
- Sound is not made here (eb-sound); the critic only checks an sfx event is anchored to the VFX.
- c_vfx was run on test specs, not on a real edit (Sakura has no words.json / edl yet). k_ref_61 untested (no timeline).
