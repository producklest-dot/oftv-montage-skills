---
name: eb-privacy
description: Privacy stage of DUCK's OFTV editor brain (role `privacy` "Блюрщик", piece `blur`, critics c_face "Сторож чужих лиць", c_brand "Сторож брендів", c_private "Сторож приватного"; gap skills "блюр лиць, що не злітає" and "сторож брендів і чужих лиць"). Finds clearly visible stranger faces (model and friend recognised by local face embeddings and never blurred), builds per-frame contour blur tracks 30_elements/blur/B###.json that hold through detector gaps (optical flow), renders them, and checks EVERY frame of the result; scans frames for head-on brands, plates, addresses/tickets, screens with chats, religious/political symbols (Apple Vision OCR, local). Triggers - "блюр", "заблюр чужих", "чужі лиця", "сторож лиць", "бренди в кадрі", "номери машин", "приватне в кадрі", "c_face", "c_brand", "c_private", "eb-privacy", after the analyst and before/after the EDL lock, on every final render.
---

# eb-privacy  (maker `privacy` + critics c_face, c_brand, c_private)

## Purpose
DUCK's rules (brain r4 r5 r6 r7 r37 r74 r108 r109 r110 r111 r123, and his words 2026-11-21):
- A stranger whose face is CLEARLY visible gets a STRONG blur that follows the face contour (not a box, not a sticker) and
  holds on EVERY frame. If it cannot hold -> the shot is replaced (r7, cutter). A friend who films with the model stays
  unblurred (r74). The model is NEVER blurred. Strangers' voices stay if the scene needs them.
- Brand head-on: avoid - no speech -> drop the shot (r4); she talks -> keep the voice, cover the picture (r5); blur is the
  last resort. Spoken brands are fine; explicit advertising in words is cut (r37). Alcohol/smoking: only brand rule (r111).
- Also hide: car plates, address / room number / ticket with a name (r108), phone/laptop screens with chats or names (r109),
  religious / political symbols and sharp phrases (r110; neutral travel landmarks stay). Stock footage: no clear faces (r123).
- Children are NOT this skill: child in frame = shot dropped, never blurred (r1, eb-child-guard).
Maker != critic: `blur_track.py`/`render_blur.py` make; `critic_face.py` and `scan_text.py --write` judge.

## Reads
- `10_analysis/sources.json` (`files[].id`, `files[].proxy`), proxies `50_build/cache/proxy/F##.mp4` (1080p)
- `10_analysis/words.json` (phrases, for k_brand_3 / k_private_4; optional - NA until it exists)
- `30_elements/inserts/I##.json` (`kind`, `file`) for k_face_y0
- later: `20_plan/edl.json` (which raw spans are used) - see "Contract notes"

## Writes (only these)
- `30_elements/blur/people.json` (+ `model_refs.npy`, `friend_refs.npy`) - who is the model / friend (SFace embeddings)
- `30_elements/blur/B###.json` - one blur track per stranger face (`blur_track.py`) or object (`blur_object.py`: plate,
  address, screen, brand, symbol) - contract shape + extra fields, see Contract notes
- `30_elements/blur/privacy_decisions.json` - the agent's decisions: `items{key: {verdict ok|drop|cover|blur, why, done,
  blur_track}}` per scan candidate (+ `manual|F##|t|what` keys with `"check": "k_..."` for findings made by eye), and
  `faces_ignore[{f,t0,t1,box,why}]` = things the agent saw are NOT strangers' faces (her tattooed hand, a phone) - read by
  the maker (tracks there are not blurred) and the critic (not counted as misses)
- `40_checks/c_face__blur.json`, `40_checks/c_brand__shots.json`, `40_checks/c_private__shots.json` (CONTRACTS v2 names, written by `ebio.Project.check`)
- work files: `50_build/cache/privacy/` (survey, per-clip faces.json, review sheets, text scans, critic frames)

## Steps
0. `eb stage privacy`, `eb critic c_face`, `eb critic c_brand`, `eb critic c_private` - every check id below must be in the
   critic files (the scripts write them; labels come from the brain via `ebio.required_checks`).
1. **Who is who.** `survey.py` (1 fps, all proxies, ~12 min for 31 min of raw) -> `refs.py`. The model = the cluster seen
   in the most clips + every cluster whose centroid is a same-person match to it. **Agent MUST look** at
   `50_build/cache/privacy/cluster_*.jpg`: her profile / sunglasses / extreme close-up clusters often fall below the auto
   threshold (Sakura: clusters 5, 8, 12) - add them with `--model`, a friend who films with her with `--friend`, a printed
   face (T-shirt print) is nobody. Then `refs.py --confirm`.
2. **Find stranger faces** (detector): `blur_track.py <project> F## --s --e` on the span that will be used (whole clip if no
   EDL yet). Orientation is detected first (`plib.orient`: Sakura's vertical-clip proxies carry the picture SIDEWAYS - without
   the turn her own face is not recognised). Per frame: YuNet detection (score 0.5), SFace identity vs people.json, "clear" =
   h >= 40 px on the short side @1080 & score >= 0.6 & sharpness >= 20 (see Dials). Detections are linked into tracks
   (`plib.link_tracks`: constant-velocity prediction, size change < x1.7, holes > 0.3 s cut the track, never links a
   model-embedding to a stranger track) and the identity is a TRACK vote (>= 30% model frames = model). Faces on her clothes (below her face, inside her body column,
   smaller) are prints, skipped. A "stranger" track sitting where a model detection is (same frame or +-0.5 s) in >= 10% of
   its frames is HER with the face covered/turned (F59: hands over her face) -> not blurred, UNSURE. A track whose median
   similarity to her is 0.25-0.363 is also UNSURE / not blurred (measured: strangers 0.09-0.22, her profile/sunglasses
   0.27-0.34). **Second opinion**: every stranger track must be confirmed as a real face by Apple Vision in
   >= 1/2 of up to 6 sampled frames (face rectangles on a crop centred on the box, or a head/eye/ear/nose body-pose joint
   inside it) - YuNet alone fired on her tattooed hand for 15 s (F42) and on a "4t" road sign (F31). Unconfirmed tracks are
   NOT blurred and appear as `k#-NOFACE` on the review sheet; `--force k` blurs one anyway.
   **Agent looks at `50_build/cache/privacy/<F>_<s>_<e>.review.jpg`** (one crop per B track + every NOFACE / UNSURE track):
   her face on a B crop = add her cluster to refs and re-run; a friend = `refs.py --friend`; a real stranger under NOFACE or
   UNSURE = `--force k`.
3. **Build the track** (same command): only AFTER each segment is verified, two segments of the same stranger separated by a
   hole <= 2.5 s (embedding cos >= 0.40
   and < 3 face heights apart, or < 1 face height apart) are merged - F42: the man half out of frame was undetected 1.8 s and stayed SHARP before this.
   Holes are bridged by Lucas-Kanade flow on landmarks + corner features (drift corrected toward the next detection), lost
   frames interpolated (box +15%), ends padded 0.25 s with flow, positions smoothed (sigma 1.5 frames @30). Polygon per frame
   = 28-point egg from the 5 landmarks (eye line = roll, nose offset = profile), never smaller than the ellipse inscribed in
   the detector box +10%. A frame where the polygon would cover a model/friend face is DROPPED (she is never blurred).
   Holds = no flow-bridged hole > 2.5 s and no hole without flow > 0.3 s; otherwise `"holds": false` => r7: tell the cutter
   to replace the shot / cut around it (do not ship it). A re-run retires the previous tracks of that span (`"retired": true`).
4. **Render**: `render_blur.py` (CLI) or `plib.render_blur()` / `plib.blur_frame()` from the assembler. Inside the polygon:
   mosaic (block = face_h/6, >= 6 px) + gaussian (sigma = face_h/4, >= 8 px), alpha 1.0 on the whole polygon, feather only
   OUTSIDE it (6% of face height). Never bake blur into a finished video (lesson x_0): the assembler applies it per clip in its one pass.
5. **Critic c_face** on the blurred excerpt: `critic_face.py --job F##:s:e:blurred.mp4 --write`. Every frame, original vs
   blurred (see the check list); identity by its own track vote; an uncovered YuNet hit counts only if Apple Vision confirms a
   face there. FAIL items carry a frame in `50_build/cache/privacy/critic/<run>/` - **agent opens them**, and also the
   `edge_*` frames (1 s and 0.5 s before/after every track): faces entering/leaving half out of frame are invisible to the
   detector on BOTH sides (maker and critic), only eyes catch them.
6. **Brands / private** (detector + critics): `scan_text.py --f F##` on every used span (2 fps), then
   `scan_text.py --write`. **Agent opens every candidate frame** in `50_build/cache/privacy/text/` and writes a verdict to
   `privacy_decisions.json` (`ok` = harmless sign/place name; `drop`/`cover` = cutter/motion job; `blur` + `"done":true`
   + `"blur_track"` once made). Plates / house numbers / street plates / screens that must be hidden: `blur_object.py` with a
   seed box (the candidate's `q` quad x frame size, or a box the agent reads off a frame) -> tracked B### (rect, +25%),
   rendered by the same renderer; verify by `scan_text.py --video <blurred render> --label <F>blurred` and rename that scan
   to `*.verify.json` so it does not enter the critics. Then the MANUAL pass (below) and `--write` again.
7. Report to the conductor: B ids per clip, tracks that do not hold (r7 -> cutter), brand items (r4/r5 -> cutter/motion),
   private items (r108/r109/r110).

## Commands
```bash
PY=~/Apps/_venvs/engine/bin/python; S=~/.claude/skills/eb-privacy/scripts; P=/Volumes/CLAUDE/3_Work/montage/<project>
nice -n 10 $PY $S/survey.py $P                       # 1 fps face survey of all proxies (+ --redo F##,F## to rescan)
nice -n 10 $PY $S/refs.py $P                         # clusters -> people.json; LOOK at cluster sheets
nice -n 10 $PY $S/refs.py $P --model 0 --model 5 --friend 3 ; $PY $S/refs.py $P --confirm
nice -n 10 $PY $S/blur_track.py $P F42 --s 20 --e 35 [--force k] [--drop k]   # -> B###.json + review sheet
nice -n 10 $PY $S/render_blur.py $P F42 --s 20 --e 35 --out /Volumes/CLAUDE/3_Work/scratch/eb-privacy/F42_blur.mp4
nice -n 10 $PY $S/critic_face.py $P --job F42:20:35:/Volumes/CLAUDE/3_Work/scratch/eb-privacy/F42_blur.mp4 --write
nice -n 10 $PY $S/critic_face.py $P --scan any_render.mp4 --s 40 --e 60     # detector mode: clear non-model faces
nice -n 10 $PY $S/scan_text.py $P --f F20 [--s --e] [--every 0.5]         # or --video file --label name
nice -n 10 $PY $S/blur_object.py $P F31 --s 14 --e 24 --at 17.0 --box 112,302,72,84 --target address   # plate/address/screen
$PY $S/scan_text.py $P --write                                            # -> 40_checks/c_brand__shots.json, c_private__shots.json
```
Assembler API: `sys.path.insert(0, S); import plib; tr = plib.load_tracks(P, "F42", raw_s, raw_e)`; per frame of raw time t:
`up = plib.rot(frame, tr[0]["rot"]); plib.blur_frame(up, plib.polys_at(tr, t, up.shape)); frame = plib.rot(up, k, back=True)`
(polygons are stored in the track's `size`; `polys_at` scales them to any frame size, e.g. 4K raw).

## Checks (ids from the brain)
c_face (`critic_face.py`, every frame):
- k_face_0 "Маска є на кожному кадрі": every clear stranger face on the ORIGINAL frame (identity by the critic's own track
  vote; an uncovered hit counts only if Apple Vision agrees on the track) has >= 98% of its face ellipse inside the mask;
  plus a second detector pass on the BLURRED frame (score 0.45, stricter than the maker) - any clear non-model face outside
  the mask = FAIL. UNSURE (probably her) and faces_ignore are reported, not counted. MANUAL: edge_* frames.
- k_face_1 "Блюр сильний": every 15th frame, Laplacian-variance ratio blurred/original < 0.15 on every face, and SFace
  cosine(original, same spot blurred) < 0.30 on faces >= 80 px (below that SFace itself is noise: 0.3-0.5 on visibly
  destroyed 40-80 px profiles, F31).
- k_face_2 "Тільки по контуру лиця": mask area around a face / face box area <= 2.2 (a box sticker 1.6x the face ~2.6).
- k_face_3 "Модель не розмита": model faces overlap the mask < 5% of their box.
- k_face_x0 "Подруга без блюру, чужі з блюром": friend faces overlap < 5%; strangers = k_face_0.
- k_face_y0 "У стокових кадрах нема чітких лиць": every `inserts/I##.json` with kind=stock scanned every frame; NA if none.
c_brand (`scan_text.py --write`; AUTO = text, MANUAL = letterless logos):
- k_brand_0 logo close-up: known-brand list word, head-on, >= 22 px; k_brand_1 sign readable head-on: short head-on text
  >= 22 px (2% of height) - shop names and place names land here, agent marks plain names `ok`; k_brand_2 brand on clothing /
  packaging: text inside a Vision human box below the head, or brand text in a bottle/beer/can scene; k_brand_3 explicit
  advertising in speech: words.json phrases with promo code / discount / sponsor / link in bio / % off (spoken brands alone OK).
c_private:
- k_private_0 plates: OCR plate patterns (IL 12-345-67 / 123-45-678, 7-8 digits) + classifier `license_plate`;
  k_private_1 address/room/ticket: street/room/booking/passenger/seat/gate words (EN + HE), flight codes;
  k_private_2 screens: classifier computer_monitor/laptop/phone/television/screenshot (+ >= 4 text lines = "screen");
  k_private_3 symbols: classifier flag/flagpole/banner/graffiti/statue/candlestick + political/religious keywords in OCR
  (bring them home, hostage, IDF, Hamas, Allah, Jesus, Chabad, Hebrew חטופים/הביתה/משיח ...);
  k_private_4 sharp statements: same keywords in words.json phrases (agent judges if neutral).
Any candidate without an agent decision keeps its check FAILED.

MANUAL (the agent, not a script): for every used shot take 1 frame / 2 s (`ffmpeg -ss T -i proxy -frames:v 1`), plus all
candidate frames, and look for: logos without letters (swoosh, apple, three stripes), crosses / star of David / crescent /
hamsa / yellow ribbons / hostage posters without readable text, plates or door numbers a human can read but OCR missed,
phone screens in her hand (chats, names). Write each finding into privacy_decisions.json (key `manual|F##|t|what`).

## Dials (where each number comes from)
- same person: SFace cosine >= 0.363 (OpenCV SFace published threshold). Model auto-merge uses the same value.
- clear face: h >= 40 px @1080 (old Sakura v22 recipe 36-44 px; SFace fails below), YuNet score >= 0.6 (YuNet default),
  sharpness >= 20: measured 2026-11-21 on 32 random Sakura faces 40-120 px (`scratch/eb-privacy/sharp_bins.jpg`): < 20 =
  smeared / not a face; 20-40 already has clearly recognisable strangers.
- probably-her band: track median sim 0.25-0.363 (measured: strangers 0.09-0.22, her profile/sunglasses 0.27-0.34); "where
  she was": >= 10% of frames within 0.6 face heights of a model detection +-0.5 s.
- Vision second opinion: >= 1/2 of up to 6 samples (real strangers 5/6-6/6; hand 2/6, road sign 1/6); body-pose needs >= 2
  head joints inside the box.
- tracking: link holes <= 0.3 s, size change < x1.7, embedding veto only >= 60 px; merge verified segments over holes
  <= 2.5 s (cos >= 0.40 & < 3 face heights, or < 1 face height); holds = flow hole <= 2.5 s and no-flow run <= 0.3 s;
  end pad 0.25 s at constant velocity.
- blur: mosaic face_h/6 + gaussian face_h/4, feather 6% outside; gates cos < 0.30 (margin under 0.363), detail ratio < 0.15,
  coverage >= 98%, contour ratio <= 2.2 - first values, set here; tune them from DUCK's notes (eb-librarian).

## Gate
c_face PASS on every clip that has B tracks (and `--scan` on the final shows no clear non-model face), c_brand and
c_private PASS (all candidates decided and done), c_child separately (eb-child-guard). Re-run c_face after ANY change to
edl.json spans, stabilisation (eb-colorist T### changes geometry -> tracks must be rebuilt on the stabilised clip) or crop.

## Failure handling (r125)
Track does not hold (`holds:false`, or critic still finds the face): 1) rebuild the track on that span with `--min_clear_frames 1`;
2) second method: widen the span / render on the 4K raw (more pixels for the detector) or blur the whole person region
by hand-drawn polygon keys (edit B###.json, `src:"manual"`); 3) third time -> remove the shot (r7) and report to the cutter.
Never ship a frame where the critic found a clear stranger face. Two identical failures -> stop and change the method.

## Contract notes (proposals for CONTRACTS.md - not edited by this skill)
- B###.json is keyed by RAW file + raw time (`"f"`, `"raw_range"`, `track[].t` in raw seconds) with `"clip": null`,
  because privacy runs before the EDL lock and tracks must survive re-cuts. Proposal: make `clip` optional and add `f`,
  `raw_range`, `size` (coordinate space of `poly`), `rot` (quarter turns to make the picture upright), `fps`, `holds`,
  `uncertain_identity`, `stats`, `retired`, `track[].src` (det|flow|interp|pad|manual); target values used as listed in the
  contract; object tracks have `style: "rect_strong"` and a `seed`. `coverage_pct` is filled by the critic. When the EDL
  exists the assembler maps clip C### -> (f, raw range) and calls `plib.load_tracks(P, f, raw_s, raw_e)`.
- New file `30_elements/blur/people.json` (+ npy refs) and `privacy_decisions.json` owned by privacy.

## Tested on (2026-11-21/22, Sakura Tel Aviv proxies 1080p60, machine shared with 5 other agents, load 10-27)
- **survey + refs**: all 88 proxies at 1 fps, 2828 faces, ~12 min. Auto clustering found the model in 33 clips (cluster 0,
  925 faces) + 6 more clusters by centroid; the agent added her profile / sunglasses / close-up clusters 5, 8, 12 by eye
  (auto threshold missed them, cos 0.22-0.32 to cluster 0). Printed faces on her Celine Dion T-shirt (F82) = clusters 10, 14
  -> not her, not strangers: skipped as prints. Stranger man of F42 = cluster 11.
- **Found and fixed on the way** (all reproduced on real frames, each fix re-run): vertical-clip proxies are SIDEWAYS
  (F34 F39 F40 F60 F67 F73 F74 F77 -> her face read as a stranger) -> `orient`; YuNet fires on her tattooed hand (F42, 661
  frames) and a "4t" road sign (F31) -> Apple Vision second opinion; substring bug "forearm" contains "ear"; track jumping
  from a passer-by onto her 3 s later (per-frame distance growth) -> per-second growth + no model/stranger links; her profile
  / sunglasses / hands-over-face tracks (sim 0.24-0.34) blurred -> UNSURE band + "where she was" rule; a woman walking behind
  her taken for a T-shirt print -> print must move with her; a scooter rider (40 px, 30 px/frame) split into 20 one-frame
  tracks -> velocity-aware linking, embedding veto only >= 60 px; flow pad drifting onto a wall -> constant-velocity pad.
- **Blur + critic, final run** (every frame, original vs blurred):
  F42 20-35 s (cafe, man behind her, half out of frame): 1 track B087 (two segments joined over a 2.05 s hole),
  469 clear stranger face-frames, **100.00% covered**, 0 problem frames; her hand (YuNet "face" in 661 frames, Vision 0/6)
  never blurred.
  F31 14-24 s (street, passer-by + house number): 1 track B088, 231 face-frames **100.00% covered**, 0 problem frames; wall
  false positives rejected by Vision (0/3-0/4); house number "15" tracked 600/600 frames (B067, blur_object) and no longer
  read by OCR on the render (read in 12 samples before).
  F59 12-24 s (street, 2 women passing + a scooter rider at 30 px/frame + her tattooed hand with a phone): 3 tracks
  B089-B091, 309 face-frames **99.03% covered**, 3 problem frames (17.067, 19.883, 19.900 s: a woman entering/leaving at
  the frame edge, 97-98% of the face ellipse under the mask - looked at, visually covered); her 3 UNSURE tracks (profile,
  hands over face) not blurred; her hand dropped via faces_ignore after the agent looked at the crop.
  c_face final: k_face_1 PASS (SFace cos original-vs-blurred max 0.151 on faces >= 80 px; detail ratio max 0.033, gate
  0.15), k_face_2 PASS (mask / face-box area median 1.33-1.60, max 2.08, gate 2.2), k_face_3 PASS (0 of 1597 model
  face-frames under a mask), k_face_x0 PASS (no friend in this material), k_face_y0 NA; k_face_0 FAIL only by the 3
  marginal F59 frames -> verdict FAIL (honest: the gate is 98%). Earlier runs (before the fixes listed above) had 0.64%
  (F42), 97.95% (F31) and 60.56% (F59) coverage and 127 frames of HER under a blur (F31). Renders: `/Volumes/CLAUDE/3_Work/scratch/eb-privacy/F42_blur.mp4`, `F31_blur.mp4`,
  `F31_blur_obj.mp4`, `F59_blur.mp4`.
- **Brands / private**: 6 spans scanned (F08, F12, F20, F31, F42, F59; 2 fps). Real finds: bar signs and historic
  inscription (F20), fire sign (F12), house number + street plates (F31), Hebrew bus company name (F08, unreadable by OCR ->
  flagged as `text_unreadable`), small shop signs (F59). Agent decided 22 of them in privacy_decisions.json (ok / blur done)
  and added 1 finding by eye (yellow plates on cars in F08 14 s, OCR did not read them). c_brand / c_private stay FAIL until
  the street plates (F31), the F08 bus and plates are handled by the cutter / blur_object.
- **Detector mode on the old final** `SAKURA_Israel_v28_FINAL_v20.mp4` 108-126 s (plane): flagged a phone screen at 110.8 s
  and her own face at 123-126 s as UNSURE (sim 0.33-0.35); did NOT flag several small unblurred profile faces in the plane
  crowd that a human sees (40 px profiles) - detector limit, see below.
- **NOT covered / known limits**: faces < 40 px or strong profiles / back-turned heads are not "clear" and not blurred (by
  rule) - but a human can still recognise some of them; partly-out-of-frame faces are invisible to the detector on BOTH sides
  (only the edge_* frames + eyes catch them); identity of HER at < 60 px is noisy (UNSURE band prevents blurring her but may
  leave a stranger unblurred whose sim lands in 0.25-0.363 -> the agent must look at every UNSURE crop); Apple Vision has no
  Hebrew OCR; logos without letters, religious/political symbols without text, plates smaller than ~25 px = manual; brand
  list is a fixed word list; friend recognition was not tested (no friend in the Sakura material); stock check (k_face_y0)
  not run (no inserts yet); speech checks k_brand_3 / k_private_4 wait for words.json; tracks are keyed by RAW file + raw
  time (no EDL yet) - see Contract notes; the full 31 min was not blurred, only the three test spans.

## e2e fix round 2026-11-22 (B34, B35)
- scan_text.py: scans of different ranges of one raw MERGE into `50_build/cache/privacy/<F>.text.json` (`spans`); --write
  writes `coverage` (labels). New brain checks: k_ref_55 (c_brand: head-on brand under title/section/final clips; unscanned
  title spans FAIL with the exact scan command), k_ref_57 (c_private: phone numbers >= 9 digits + screens), k_ref_59
  (c_private: every plate candidate blurred-done / dropped / covered / ok). critic_face.py: k_ref_56 = every used EDL clip whose
  shot has stranger_faces_clear must have a covering blur track. Tested sakura-e2e: k_ref_55 first FAILED on 2 unscanned spans
  (C024 F81, C025 F04) -> scanned -> PASS; F04 cache kept both spans (6-7 + 12-13).
