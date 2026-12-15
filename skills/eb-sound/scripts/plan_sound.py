#!/usr/bin/env python3
"""Plan music spans + SFX events -> 30_elements/music/music.json and 30_elements/sfx/sfx.json (contract format).

usage: plan_sound.py <project> [--tracks one|per_section] [--pick mu_001,mu_004] [--duck -14] [--lift 4]
                     [--silence W00123:1.2:"strong phrase"] [--accent W00200:pause] [--family soft]
Logic (rules): genre from profile.json -> usable instrumental tracks of that genre (r60, r78); one track per story beat
(section) when --tracks per_section (r101: change only at a section boundary, 1.5 s crossfade); SFX: every graphic gets its
sound by recipe kind (r22, r62), section boundaries get one transition sound, never two within 1 s, never on every cut;
all non-foley sounds from ONE family (style_pack.sfx_family). Silences/accents are editorial: given explicitly (r102, r103).
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd

GFX_SOUND = {"sticker": "pop", "confetti": "pop", "heart": "pop", "inner-voice": "pop", "final-card": "chime", "counter": "tick",
             "price": "click", "fact": "click", "number": "tick", "location-pin-card": "whoosh-soft", "pin": "whoosh-soft",
             "title": "whoosh-soft", "name-tag": "whoosh-soft", "card": "whoosh-soft", "map": "whoosh-soft"}
# SFX density (own numbers, the brain has no measured d_sfx - refs could not be heard): <= 8 events/min, >= 1.0 s apart
# (memory edit-style-sfx-depth), <= 50 % of cuts. Graphics first (visible entry), then section-change cuts.
SFX_MAX_PER_MIN, SFX_MIN_GAP_S = 8.0, 1.0

# mood words (profile.mood / style_pack.mood prose) -> library mood tags. A tag that appears literally in the prose counts 1.5,
# a mapped synonym 1.0; calm/cosy/melancholic prose penalises upbeat/dance/bouncy tracks.
MOOD_MAP = {"calm": ["calm", "wonder", "sunset", "warm", "piano"], "wonder": ["wonder", "calm"], "cosy": ["cosy", "warm", "acoustic", "chill"],
            "cozy": ["cosy", "warm", "acoustic", "chill"], "melanchol": ["calm", "warm", "piano", "sunset"], "sincere": ["warm", "calm", "piano"],
            "reflect": ["calm", "piano", "sunset"], "curious": ["light", "walk", "wonder"], "happy": ["happy", "sunny", "bouncy", "light"],
            "fun": ["happy", "bouncy", "upbeat"], "joy": ["happy", "sunny"], "adventure": ["adventure", "uplifting"], "energ": ["upbeat", "adventure", "dance"],
            "chill": ["chill", "lofi"], "relax": ["chill", "calm"], "romantic": ["warm", "cool", "groove"], "flirt": ["cool", "groove"],
            "beach": ["beach", "sunny"], "sun": ["sunny", "sunset"], "smooth": ["chill", "calm"], "travel": ["light", "walk"]}
CALM_WORDS = ("calm", "cosy", "cozy", "melanchol", "sincere", "reflect", "wonder", "smooth")
LOUD_TAGS = ("upbeat", "dance", "bouncy")


def mood_score(track, prose):
    low = prose.lower(); sc = 0.0; why = []
    for tag in track.get("mood", []):
        if tag in low: sc += 1.5; why.append(tag + "(literal)")
        elif any(tag in v for k, v in MOOD_MAP.items() if k in low): sc += 1.0; why.append(tag)
    if any(w in low for w in CALM_WORDS):
        pen = [t for t in track.get("mood", []) if t in LOUD_TAGS]
        if pen: sc -= 1.0 * len(pen); why.append("-" + ",".join(pen))
    return sc, why


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--tracks", default=None); ap.add_argument("--pick")
    ap.add_argument("--duck", type=float, default=-14.0); ap.add_argument("--lift", type=float, default=4.0)
    ap.add_argument("--silence", action="append", default=[]); ap.add_argument("--accent", action="append", default=[])
    ap.add_argument("--family"); ap.add_argument("--sfx-gain", type=float, default=-14.0)
    a = ap.parse_args()
    import ebio
    P = ebio.Project(a.project)
    edl = P.load("20_plan/edl.json"); prof = P.load("10_analysis/profile.json", default={}); sp = P.load("10_analysis/style_pack.json", default={})
    genre = prof.get("genre") or P.load("project.json", default={}).get("genre") or "g_travel"
    mode = a.tracks or (((prof.get("dials") or {}).get("d_tracks") or {}).get("value") or "per_section")
    lib = json.load(open(os.path.join(snd.EDITOR, "library/music/index.json")))["tracks"]
    ok = [t for t in lib if t.get("usable") and t.get("has_vocals") is False and genre in t["genres"]]
    # 2026-11-22: choose by MOOD (style_pack.mood if eb-motion writes one, else profile.mood) + natural ending + length, not
    # by library order (v1 took the first genre track: mu_009 'adventure' with a loop ending under a calm, melancholic video)
    prose = " ".join(str(x) for x in (sp.get("mood"), prof.get("mood"), (sp.get("motion") or {}).get("character")) if x)
    tl_dur = P.timeline(write=False)["dur"]
    def rank(t):
        sc, why = mood_score(t, prose)
        end = (t.get("ending") or {}).get("type")
        sc += 0.75 if end in ("decay", "button") else 0.0
        sc += 0.25 if (t.get("dur") or 0) >= tl_dur else 0.0
        return sc, why
    ok.sort(key=lambda t: -rank(t)[0])
    mood_pick = [{"id": t["id"], "title": t["title"], "score": round(rank(t)[0], 2), "why": rank(t)[1], "ending": (t.get("ending") or {}).get("type")} for t in ok[:5]]
    print("mood prose: %s\ntop tracks: %s" % (prose[:160], json.dumps(mood_pick, ensure_ascii=False)))
    if a.pick: ok = [t for i in a.pick.split(",") for t in lib if t["id"] == i]
    if not ok: raise SystemExit("no usable instrumental track for genre %s in library (add some: lib_music.py)" % genre)
    A = [c for c in edl["clips"] if c.get("track", "A") == "A"]
    groups = []
    for c in A:
        if groups and (mode == "one" or groups[-1][-1].get("beat") == c.get("beat")): groups[-1].append(c)
        else: groups.append([c])
    spans = []
    for i, g in enumerate(groups):
        t = ok[i % len(ok)]
        spans.append({"id": "M%02d" % (i + 1), "file": t["file"], "licence": t["licence"], "source": t["source_url"], "from_clip": g[0]["id"], "to_clip": g[-1]["id"],
                      "mood": ",".join(t["mood"]), "duck_db": a.duck, "lift_in_gaps_db": a.lift, "vocals": False, "beat_grid": t.get("beat_grid"),
                      "fade_in": 1.5, "fade_out": 1.5, "track_title": t["title"], "artist": t["artist"], "lift_long_db": 9.0})
    if spans:   # end on a musical ending: back-time the last track when it has one, else a long bar-end fade
        lt = next(t for t in lib if t["file"] == spans[-1]["file"]); et = (lt.get("ending") or {}).get("type")
        if et in ("decay", "button"): spans[-1].update({"end": "track_end", "fade_out": 0.3, "ending": et})
        else: spans[-1].update({"end": "fade", "fade_out": 3.0, "ending": et or "unknown"})
    sil = []
    for s in a.silence:
        w, d, why = (s.split(":", 2) + [""])[:3]; sil.append({"at_word": w, "dur": float(d), "why": why})
    acc = [{"at_word": x.split(":")[0], "kind": x.split(":")[1]} for x in a.accent]
    P.save("30_elements/music/music.json", {"spans": spans, "silences": sil, "accents": acc, "genre": genre, "d_tracks": mode, "mood_prose": prose, "mood_ranking": mood_pick},
           schema="music/1", made_by="eb-sound")
    # ---------------- SFX
    fam = a.family or sp.get("sfx_family") or "soft"
    six = json.load(open(os.path.join(snd.EDITOR, "library/sfx/index.json")))["items"]
    # e2e 2026-11-22: eb-motion writes style_pack.sfx_family as PROSE ("clean clicks + soft air whooshes + glass tick"),
    # the library keys families by id (soft, kenney_interface_sounds, ...) -> 0 events. Map prose to a library family id.
    fams = sorted({i["family"] for i in six if i.get("usable")})
    if fam not in fams:
        low = str(fam).lower()
        hit = next((f for f in fams if f.lower() in low), None) or next((f for f in fams if any(w in low for w in f.lower().split("_"))), None)
        print("sfx family %r is not a library family id -> using %r (library: %s)" % (fam, hit or "soft", ", ".join(fams)))
        fam = hit or "soft"
    pool = lambda typ: [i for i in six if i["family"] == fam and i["type"] == typ and i.get("usable")]
    used = {}
    def pick(typ):
        c = pool(typ) or pool("whoosh-soft") or pool("pop")
        if not c: return None
        k = used.get(typ, 0); used[typ] = k + 1; return c[k % len(c)]
    events = []
    gdir = P.path("30_elements/gfx"); tl = P.timeline(write=False); tlw = tl["words"]; byc = {c["id"]: c for c in tl["clips"]}
    gfx_t = []
    for d in sorted(os.listdir(gdir)) if os.path.isdir(gdir) else []:
        f = os.path.join(gdir, d, "spec.json")
        if not os.path.exists(f): continue
        g = json.load(open(f)); rec = (g.get("recipe") or "").lower()
        kind = next((v for k, v in GFX_SOUND.items() if k in rec), "whoosh-soft")
        an = g.get("anchor") or {}; t0 = tlw[an["word"]][0] if an.get("word") in tlw else (byc[an["clip"]]["tl_s"] if an.get("clip") in byc else None)
        if t0 is not None: t0 += an.get("offset", 0.0)
        it = pick(kind)
        if it and t0 is not None:
            gfx_t.append(t0)
            events.append({"id": "X%03d" % (len(events) + 1), "file": it["file"], "anchor": {"gfx": g["id"], "at": "in", "kind": "sticker" if kind == "pop" else "gfx"},
                           "event": "graphic %s (%s) enters at %.2f s" % (g["id"], g.get("recipe"), t0), "tl_planned": round(t0, 3),
                           "level": "rel_voice", "family": it["family"], "licence": it["licence"], "type": it["type"]})
    budget = int(SFX_MAX_PER_MIN * tl["dur"] / 60.0)
    # one transition sound per section boundary (cut where the beat changes), only where it does not crowd a graphic sound
    cut_i = 0; cand = []
    for p, q in zip(A, A[1:]):
        if p.get("beat") != q.get("beat") and q.get("transition_in", "tr_cut") in ("tr_cut", "tr_gfx", "tr_motion"):
            t = tl["cuts"][cut_i] if cut_i < len(tl["cuts"]) else None
            if t is not None: cand.append((cut_i, t, p, q))
        cut_i += 1
    skipped = []
    for ci, t, p, q in cand:
        times = gfx_t + [e["tl_planned"] for e in events if e["anchor"].get("cut") is not None]
        if len(events) >= budget: skipped.append({"cut": ci, "why": "density budget %d/min reached" % SFX_MAX_PER_MIN}); continue
        if any(abs(t - x) < SFX_MIN_GAP_S for x in times): skipped.append({"cut": ci, "why": "within %.1f s of another sound" % SFX_MIN_GAP_S}); continue
        it = pick("swoosh-low") or pick("whoosh-soft")
        if it: events.append({"id": "X%03d" % (len(events) + 1), "file": it["file"], "anchor": {"cut": ci, "kind": "section"}, "tl_planned": round(t, 3),
                              "event": "section change %s->%s, hard cut %s|%s at %.2f s" % (p.get("beat"), q.get("beat"), p["id"], q["id"], t),
                              "level": "rel_voice", "family": it["family"], "licence": it["licence"], "type": it["type"]})
    P.save("30_elements/sfx/sfx.json", {"events": events, "family": fam, "family_from": sp.get("sfx_family"), "skipped": skipped,
                                        "density": {"max_per_min": SFX_MAX_PER_MIN, "min_gap_s": SFX_MIN_GAP_S, "budget": budget}}, schema="sfx/1", made_by="eb-sound")
    print(json.dumps({"spans": [(s["id"], s["track_title"], s["from_clip"], s["to_clip"]) for s in spans], "events": len(events), "family": fam}, ensure_ascii=False))


if __name__ == "__main__":
    main()
