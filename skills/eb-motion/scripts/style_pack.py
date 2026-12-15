#!/usr/bin/env python3
"""style_pack.py - make 10_analysis/style_pack.json for THIS video (r91 new style per video, r185 accent from the
material, r29 genre loads the pack, G1 one family per video, G6 no filled plates).

  python style_pack.py <project> [--world bauhaus|paper|neon|film|soft|sport|editorial] [--idea "..."] [--name "..."]
         [--talk F84,F85] [--genre g_travel] [--seed N] [--out file.json] [--frames-from VIDEO ...] [--sheet out.jpg]

What it does
1. Samples colours from the proxies (50_build/cache/proxy/F##.mp4): ~40 frames over all files, 256 px, k-means (k=8) in
   Lab, weighted by area; separately the OUTFIT colour from talk shots (Apple Vision person matte minus skin hues).
2. accent = the most chromatic real colour of the material (outfit first, else location), lightness set for legibility;
   main = the strongest location colour, deepened; text = off-white tinted to the footage; shadow = near-black tint.
3. Fonts: title + body families from ~/Editor/library/fonts/index.json chosen by world/mood tags; a title family already
   used by another video is penalised (r91). Licence recorded.
4. Motion character from profile.json (model_energy) else the genre dial d_anim; numbers from RECIPES.md (see MOTION).
5. Recipe subset = genre recipes from references/synthesis/recipes.json + the mandatory beats.
Writes the file (ebio.save, schema style_pack/1) and adds the project to used_in of the fonts.
"""
import argparse, colorsys, glob, hashlib, json, os, subprocess, sys
import numpy as np, cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EDITOR, LIB_FONTS, load_index, save_index, VISION_DIR, SCRATCH
import ebio

# voice tags per library font (who decides: eb-motion, 2026-11-21; extend when a font is added with font_get.py)
FONT_TAGS = {
    "bricolagegrotesque": {"role": "title", "tags": ["editorial", "modern", "urban", "lively", "bauhaus", "travel"]},
    "instrumentserif": {"role": "title", "tags": ["film", "calm", "elegant", "editorial", "romantic"]},
    "rubik": {"role": "body", "tags": ["rounded", "friendly", "hebrew", "israel", "soft", "bauhaus"]},
    "secularone": {"role": "title", "tags": ["hebrew", "israel", "display", "bold", "sport"]},
    "syne": {"role": "title", "tags": ["fashion", "art", "wide", "lively", "neon"]},
    "fraunces": {"role": "title", "tags": ["warm", "vintage", "soft", "food", "paper", "romantic"]},
    "spacegrotesk": {"role": "body", "tags": ["tech", "modern", "bauhaus", "neon"]},
    "anton": {"role": "title", "tags": ["condensed", "loud", "sport", "poster"]},
    "unbounded": {"role": "title", "tags": ["wide", "modern", "futuristic", "lively", "neon", "sport"]},
    "bigshouldersdisplay": {"role": "title", "tags": ["condensed", "city", "signage", "bauhaus", "sport"]},
    "dmserifdisplay": {"role": "title", "tags": ["classic", "elegant", "vintage", "film", "romantic"]},
    "caveat": {"role": "hand", "tags": ["handwritten", "note", "personal", "paper", "soft"]},
    "intertight": {"role": "body", "tags": ["neutral", "clean", "editorial", "film"]},
    "archivo": {"role": "body", "tags": ["neutral", "grotesque", "sport", "paper", "editorial"]},
    "playfairdisplay": {"role": "title", "tags": ["classic", "luxury", "vintage", "romantic"]},
    "outfit": {"role": "body", "tags": ["geometric", "clean", "friendly", "soft", "neon"]},
}
# graphic worlds: the design language every template reads from style.world (G1: one family per video)
WORLDS = {
    "bauhaus": "thin rules, circles and half-circles, flat geometric pin, numbers in a grotesque, primary accent dots",
    "paper": "torn paper edges, receipt slips, tape strips, handwritten asides, slight paper grain",
    "neon": "glowing outline text, tube-light strokes, dark glass, flicker-on",
    "film": "serif titles, letter-spaced kickers, hairline frames, soft fades and slow drift",
    "soft": "rounded shapes, warm glow, hearts and soft blur, gentle bob",
    "sport": "condensed italics, speed slants, hard snaps, bold numerals",
    "editorial": "magazine grid, big grotesque, hairline rules, kicker labels",
}
GENRE_WORLD = {"g_travel": "editorial", "g_home_talk": "soft", "g_history": "film", "g_lifestyle": "editorial", "g_sport": "sport",
               "g_adventure": "sport", "g_extreme": "sport", "g_animals": "paper", "g_cars": "sport", "g_workouts": "sport",
               "g_photoshoot": "film", "g_gaming": "neon", "g_calm": "film"}
# motion numbers: smooth = title-over-live wAeKa (in 0.5 s scale-down, motion-blur exit 0.3 s); lively = swing-card Durniev
# (8-10 frames in, 3-5 % overshoot, shutter 180+). Source: library/graphics/RECIPES.md entries 2 and 48.
MOTION = {"smooth": {"character": "smooth", "in_ms": 500, "out_ms": 300, "overshoot": 0.015, "ease_in": "expo.out", "ease_out": "power3.in",
                     "shutter_deg": 200, "hold_drift_px_s": 6, "stagger_ms": 90},
          "lively": {"character": "lively", "in_ms": 300, "out_ms": 200, "overshoot": 0.045, "ease_in": "back.out", "ease_out": "power3.in",
                     "shutter_deg": 240, "hold_drift_px_s": 0, "stagger_ms": 60}}
SFX_FAMILY = {"bauhaus": "clean clicks + soft air whooshes + glass tick", "paper": "paper slides, tape rips, pencil ticks",
              "neon": "electric buzz-on, synth blips", "film": "soft air whooshes, low felt hits, film-gate ticks",
              "soft": "bubbly pops, warm chimes", "sport": "hard whips, impacts, crowd-free stingers",
              "editorial": "crisp whooshes, paper-card lands, typewriter ticks"}
# world -> eb-sound library family id (library/sfx/index.json "family"); the prose above is only the description (E2E B19)
SFX_FAMILY_ID = {"bauhaus": "kenney_interface_sounds", "paper": "kenney_interface_sounds", "neon": "kenney_interface_sounds",
                 "film": "soft", "soft": "soft", "sport": "kenney_impact_sounds", "editorial": "kenney_interface_sounds"}


def sfx_family_id(world):
    """library id that exists in ~/Editor/library/sfx/index.json (usable items); falls back to the first usable family."""
    want = SFX_FAMILY_ID.get(world, "soft")
    try:
        items = json.load(open(os.path.join(os.path.expanduser("~/Editor"), "library/sfx/index.json")))["items"]
        fams = sorted({i["family"] for i in items if i.get("usable")})
        return want if want in fams else (fams[0] if fams else want)
    except Exception:
        return want


MANDATORY = ["name-tag", "handle-oftv-mention", "final-card", "chapter-word"]
GENRE_KEYS = {"g_travel": "travel", "g_home_talk": "personal-stories", "g_sport": "sport", "g_extreme": "extreme", "g_adventure": "adventure",
              "g_animals": "animals", "g_cars": "cars", "g_workouts": "workouts", "g_photoshoot": "photoshoots-backstage", "g_gaming": "gaming",
              "g_calm": "outdoor-meditation-yoga"}


# ---------------- colour sampling
def grab(video, t, w=256):
    b = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", "%.2f" % t, "-i", video, "-frames:v", "1",
                        "-vf", "scale=%d:-2" % w, "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
    return cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR) if b else None


def dur(video):
    o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video], capture_output=True, text=True).stdout
    try: return float(o.strip())
    except ValueError: return 0.0


def sample(videos, n_total=40):
    per = max(1, n_total // max(1, len(videos)))
    imgs = []
    for v in videos:
        d = dur(v)
        for k in range(per):
            im = grab(v, d * (k + 0.5) / per)
            if im is not None: imgs.append(im)
    return imgs


def clusters(pixels_bgr, k=8, seed=0):
    lab = cv2.cvtColor(pixels_bgr.reshape(-1, 1, 3), cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    cv2.setRNGSeed(seed)
    _, lab_lbl, cent = cv2.kmeans(lab, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    w = np.bincount(lab_lbl.ravel(), minlength=k) / len(lab_lbl)
    out = []
    for c, wt in zip(cent, w):
        bgr = cv2.cvtColor(np.uint8([[c]]), cv2.COLOR_LAB2BGR)[0, 0]
        L, a, b = c[0] * 100 / 255, c[1] - 128, c[2] - 128
        out.append({"hex": "#%02x%02x%02x" % (bgr[2], bgr[1], bgr[0]), "w": round(float(wt), 4), "L": round(float(L), 1),
                    "C": round(float(np.hypot(a, b)), 1), "h": round(float(np.degrees(np.arctan2(b, a)) % 360), 1)})
    return sorted(out, key=lambda x: -x["w"])


def outfit_pixels(imgs):
    """Her clothing: person matte minus skin-hue pixels (Apple Vision). Returns Nx3 BGR."""
    sys.path.insert(0, os.path.join(EDITOR, "tools"))
    import ebvision as vision          # shared Apple Vision helper (CONTRACTS v2)
    px = []
    for im in imgs:
        m = vision.person_mask(im, 1) > 0.6
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        skin = (hsv[..., 0] < 25) & (hsv[..., 1] > 40) & (hsv[..., 1] < 170) & (hsv[..., 2] > 70)   # warm skin band (OpenCV hue 0-180)
        hair = hsv[..., 2] < 45
        sel = m & ~skin & ~hair
        if sel.sum() > 200: px.append(im[sel])
    return np.concatenate(px) if px else np.zeros((0, 3), np.uint8)


def lch_hex(L, C, h):
    a, b = C * np.cos(np.radians(h)), C * np.sin(np.radians(h))
    lab = np.float32([[[L * 255 / 100, a + 128, b + 128]]])
    bgr = cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)[0, 0]
    return "#%02x%02x%02x" % (bgr[2], bgr[1], bgr[0])


def palette(loc, out):
    # accent: most chromatic real colour (outfit preferred if it is chromatic), r185
    cand = [c for c in out if c["C"] > 18 and c["w"] > 0.04] or [c for c in loc if c["C"] > 14 and c["w"] > 0.02] or loc
    acc = max(cand, key=lambda c: c["C"] * (0.5 + c["w"]))
    src = "outfit" if acc in out else "location"
    accent = lch_hex(min(max(acc["L"], 58), 72), min(max(acc["C"] * 1.25, 45), 85), acc["h"])
    # main: strongest location colour whose hue is >= 40 deg away from the accent
    far = [c for c in loc if min(abs(c["h"] - acc["h"]), 360 - abs(c["h"] - acc["h"])) >= 40 and c["C"] > 8] or loc
    mc = max(far, key=lambda c: c["w"] * (0.3 + c["C"] / 40))
    main = lch_hex(min(mc["L"], 42), min(max(mc["C"] * 1.1, 22), 55), mc["h"])
    # text: off-white tinted to the average footage hue; shadow: near-black of main's hue
    wa = sum(c["w"] * np.cos(np.radians(c["h"])) for c in loc); wb = sum(c["w"] * np.sin(np.radians(c["h"])) for c in loc)
    tint = float(np.degrees(np.arctan2(wb, wa)) % 360)
    text = lch_hex(97, 4, tint); paper = lch_hex(92, 7, tint); shadow = lch_hex(9, 10, mc["h"])
    return {"main": main, "accent": accent, "text": text, "shadow": shadow, "paper": paper,
            "_from": {"accent": [src, acc["hex"], acc["w"]], "main": ["location", mc["hex"], mc["w"]], "tint_hue": round(tint, 1)}}


# ---------------- fonts
def pick_fonts(world, mood_tags, slug, seed, genre_tag=""):
    idx = load_index(LIB_FONTS)
    want = set(mood_tags)

    def score(fid, role):
        t = FONT_TAGS.get(fid, {}); tags = set(t.get("tags", []))
        s = len(want & tags) + (2.0 if world in tags else 0) + (1.0 if genre_tag in tags else 0)   # world decides first
        if t.get("role") != role: s -= 3
        used = [u for u in idx[fid].get("used_in", []) if u != slug]
        if role == "title" and used: s -= 2.5          # r91: a title face already used by another video
        s += (int(hashlib.sha1((fid + slug + str(seed)).encode()).hexdigest(), 16) % 100) / 1000  # stable tie-break
        return s
    have = [f for f in idx if f in FONT_TAGS]
    title = max(have, key=lambda f: score(f, "title"))
    body = max([f for f in have if f != title], key=lambda f: score(f, "body"))
    hands = [f for f in have if FONT_TAGS[f]["role"] == "hand" and f not in (title, body)] or [f for f in have if f not in (title, body)]
    hand = max(hands, key=lambda f: score(f, "hand"))          # hand role = a real handwriting face only

    def rec(fid):
        r = idx[fid]
        return {"family": r["family"], "id": fid, "file": r["main"], "licence": r["licence"], "source": r["source"]}
    return {"title": rec(title), "body": rec(body), "hand": rec(hand)}


def mark_used(fonts, slug):
    idx = load_index(LIB_FONTS)
    for r in idx.values():                     # a re-run replaces this video's previous choice
        if slug in r.get("used_in", []): r["used_in"].remove(slug)
    for k in ("title", "body", "hand"):
        r = idx[fonts[k]["id"]]
        if slug not in r.setdefault("used_in", []): r["used_in"].append(slug)
    save_index(LIB_FONTS, idx)


def recipes_for(genre):
    R = json.load(open(os.path.join(EDITOR, "references/synthesis/recipes.json")))
    key = GENRE_KEYS.get(genre, "travel")
    ids = [r["id"] for r in R if r.get("piece") in ("gfx", "vfx") and (key in r.get("genres", []) or "all" in r.get("genres", []))]
    from templates_index import implemented
    impl = implemented()
    out = list(dict.fromkeys(MANDATORY + ids))
    return out, [r for r in out if r in impl]


def swatch(pack, path):
    W = 1200; img = np.full((420, W, 3), 30, np.uint8)
    for i, k in enumerate(["main", "accent", "text", "shadow", "paper"]):
        h = pack["palette"][k].lstrip("#"); col = (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))
        cv2.rectangle(img, (20 + i * 236, 20), (236 + i * 236, 200), col, -1)
        cv2.putText(img, "%s %s" % (k, pack["palette"][k]), (24 + i * 236, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (230, 230, 230), 1)
    from PIL import Image, ImageDraw, ImageFont
    pil = Image.fromarray(img[..., ::-1]); d = ImageDraw.Draw(pil)
    for j, k in enumerate(["title", "body", "hand"]):
        f = pack["fonts"][k]
        try: ft = ImageFont.truetype(os.path.join(EDITOR, f["file"]), 52 if k == "title" else 36)
        except Exception: ft = ImageFont.load_default()
        if k == "title":
            try: ft.set_variation_by_name("Bold")
            except Exception: pass
        d.text((24, 250 + j * 55), "%s - %s  TEL AVIV 4.5" % (k, f["family"]), font=ft, fill=pack["palette"]["accent"] if k == "title" else pack["palette"]["text"])
    pil.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project"); ap.add_argument("--world"); ap.add_argument("--idea"); ap.add_argument("--name")
    ap.add_argument("--talk", help="raw ids of talking shots for outfit colour, e.g. F84,F85")
    ap.add_argument("--genre"); ap.add_argument("--seed", type=int, default=0); ap.add_argument("--out")
    ap.add_argument("--frames-from", nargs="*", help="sample these videos instead of the project proxies (tests)")
    ap.add_argument("--talk-from", nargs="*", help="videos whose people give the outfit colour (tests)")
    ap.add_argument("--sheet"); ap.add_argument("--no-mark", action="store_true")
    ap.add_argument("--place", default="", help="place words for the world motif, e.g. 'Tel Aviv Jaffa' (else words.json place flags)")
    a = ap.parse_args()

    proj = None
    if os.path.isdir(os.path.join(a.project, "10_analysis")):
        proj = ebio.Project(a.project)
    pj = proj.load("project.json", {}) if proj else {}
    prof = proj.load("10_analysis/profile.json", {}) if proj else {}
    slug = "%s-%s" % (pj.get("model", "x"), pj.get("slug", os.path.basename(a.project.rstrip("/"))))
    genre = a.genre or prof.get("genre") or pj.get("genre") or "g_travel"

    if a.frames_from:
        vids = a.frames_from
    else:
        src = proj.load("10_analysis/sources.json")["files"]
        vids = [proj.path(f.get("proxy", "50_build/cache/proxy/%s.mp4" % f["id"])) for f in src]
        vids = [v for v in vids if os.path.exists(v)]
    talk_ids = (a.talk or "").split(",") if a.talk else []
    if a.talk_from: talk_v = a.talk_from
    elif proj and talk_ids: talk_v = [proj.path("50_build/cache/proxy/%s.mp4" % t) for t in talk_ids]
    else: talk_v = []
    loc_v = [v for v in vids if v not in talk_v] or vids
    key = hashlib.sha1(json.dumps([[v, os.path.getsize(v)] for v in loc_v + talk_v] + [a.seed]).encode()).hexdigest()[:16]
    cpath = os.path.join(SCRATCH, "colour_cache", key + ".json")
    if os.path.exists(cpath):
        cc = json.load(open(cpath)); loc, out, nimg = cc["loc"], cc["out"], cc["frames"]
    else:
        imgs = sample(loc_v, 40); nimg = len(imgs)
        loc = clusters(np.concatenate([im.reshape(-1, 3) for im in imgs]), 8, a.seed)
        out = []
        if talk_v:
            op = outfit_pixels(sample(talk_v, 8))
            if len(op) > 500: out = clusters(op, 4, a.seed)
        os.makedirs(os.path.dirname(cpath), exist_ok=True); json.dump({"loc": loc, "out": out, "frames": nimg}, open(cpath, "w"))
    pal = palette(loc, out)

    energy = prof.get("model_energy")
    character = "lively" if energy == "lively" else "smooth" if energy == "calm" else ("smooth" if genre in ("g_travel", "g_calm", "g_photoshoot", "g_history") else "lively")
    world = a.world or GENRE_WORLD.get(genre, "editorial")
    mood = [t for t in (prof.get("mood") or "").lower().replace(",", " ").split() if t] + (["lively"] if character == "lively" else ["calm"])
    pl = (a.place + " " + pj.get("slug", "")).lower()
    if any(w in pl for w in ("israel", "tel aviv", "jaffa")): mood.append("israel")      # Rubik / Secular One carry Hebrew for local words (r44)
    fonts = pick_fonts(world, mood, slug, a.seed, GENRE_KEYS.get(genre, ""))
    rec_all, rec_impl = recipes_for(genre)
    mo = dict(MOTION[character])
    pack = {
        "name": a.name or "%s %s" % (world.title(), pal["accent"]),
        "idea": a.idea or "%s world: %s; accent %s taken from the %s." % (world, WORLDS[world], pal["accent"], pal["_from"]["accent"][0]),
        "world": world, "world_desc": WORLDS[world], "genre": genre,
        "palette": {k: v for k, v in pal.items() if not k.startswith("_")}, "palette_source": pal["_from"],
        "colours_sampled": {"location": loc[:6], "outfit": out[:4], "frames": nimg, "videos": len(loc_v)},
        "fonts": fonts, "motion": mo,
        "subs": {"font": fonts["body"]["file"], "family": fonts["body"]["family"], "weight": 600, "size_pct_h": 4.6, "position": "bottom_center",
                 "y_pct": 88, "outline_px": 0, "shadow": {"blur_px": 10, "alpha": 0.75, "colour": pal["shadow"]}, "plate": None,
                 "highlight": pal["accent"], "case": "sentence", "max_lines": 2, "max_chars": 42,
                 "note": "proposal for eb-subber (owner of subs/style.json); no filled plate (G6)"},
        "text_rules": {"plates": "none - outline / shadow / glow / object in space only (G6)", "language": "English + local words (r44)"},
        "sfx_family": sfx_family_id(world), "sfx_family_desc": SFX_FAMILY[world],
        "transitions": ["tr_cut", "micro-dissolve", "shape-wipe" if genre == "g_travel" else "whip-blur"],
        "recipes": rec_all, "recipes_ready": rec_impl,
        "density": {"per_min": "2-4 (DUCK), evenly spread; travel dial d_gfx 3-4/min", "source": "DUCK brief 2026-11-21 + dials.json travel.d_gfx"},
    }
    import world as WK
    place = a.place.split() if a.place else []
    if not place and proj and proj.exists("10_analysis/words.json"):
        place = [w.get("fix") or w["t"] for w in proj.load("10_analysis/words.json")["words"] if "place" in (w.get("flags") or [])][:30]
    pack["world_kit"] = WK.make_kit(world, place + [pj.get("slug", "")], slug)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        pack.update({"schema": "style_pack/1", "made_by": "eb-motion"})
        json.dump(pack, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1); p = a.out
    else:
        p = proj.save("10_analysis/style_pack.json", pack, schema="style_pack/1", made_by="eb-motion")
    if not a.no_mark: mark_used(fonts, slug)
    if a.sheet:
        swatch(pack, a.sheet); WK.sheet(pack["world_kit"], pack["palette"], a.sheet.replace(".jpg", "_world.jpg"))
    print(p); print(json.dumps({"palette": pack["palette"], "fonts": {k: v["family"] for k, v in fonts.items()}, "world": world, "motion": character}, ensure_ascii=False))


if __name__ == "__main__":
    main()
