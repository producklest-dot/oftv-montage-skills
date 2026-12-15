#!/usr/bin/env python3
"""Step 7 - build 10_analysis/profile.json: measured numbers + the agent's judgement of the material.

usage: profile_build.py <project>

Measured here (from words.json / shots.json / sources.json):
  minutes_raw, minutes_usable (usable shots), minutes_speech (English phrase spans), speech_tempo_wpm
  (= English words / summed phrase time; phrase time = first word start .. last word end, so pauses BETWEEN phrases are
  excluded and pauses inside a phrase are included), wpm per clip (p25/median/p75), filler rate per 100 words,
  grammar_error / take / foreign counts, vertical share, shaky share, child drops.
Judged by the agent -> 50_build/cache/analyst/profile_notes.json (copied in as is, keys of CONTRACTS profile):
  {"genre":"g_travel","secondary":["g_food"],"model_energy":"calm|lively","mood":"..","humour":"..","material":{"strength":"..","why":".."},
   "strongest":[".."],"weak":[".."],"genre_kit":[{"id":"gk_..","plan":".."}],"dials":{"d_pace":{"value":"..","why":"..","ref":[]}},
   "duck_wishes":[], "story_notes":[".."]}
Dials: if ~/Editor/references/synthesis/dials.json exists, its genre defaults are attached as "calibrated_default" next to
each dial; otherwise every dial value keeps the agent's text and "calibrated": false.
"""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import project, sources, cache, jload, EDITOR, MADE_BY


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else None


def main():
    P = project(sys.argv)
    src = sources(P)
    W = P.load("10_analysis/words.json")
    S = P.load("10_analysis/shots.json")["shots"]
    notes = jload(cache(P, "profile_notes.json"), {}) or {}
    en = [p for p in W["phrases"] if p["lang"] == "en"]
    nw = sum(len(p["w"]) for p in en)
    tspan = sum(p["e"] - p["s"] for p in en)
    per_clip = {}
    for p in en:
        c = per_clip.setdefault(p["f"], [0, 0.0]); c[0] += len(p["w"]); c[1] += p["e"] - p["s"]
    clip_wpm = [60 * n / t for n, t in per_clip.values() if t > 8]
    words = W["words"]
    fill = sum("filler" in w["flags"] for w in words if w["lang"] == "en")
    measured = {
        "minutes_raw": round(sum(f["dur"] for f in src) / 60, 1),
        "clips": len(src),
        "minutes_usable": round(sum(s["e"] - s["s"] for s in S if s["usable"]) / 60, 1),
        "minutes_speech_en": round(tspan / 60, 1),
        "speech_tempo_wpm": round(60 * nw / tspan) if tspan else None,
        "wpm_per_clip": {"p25": pct(clip_wpm, .25), "median": pct(clip_wpm, .5), "p75": pct(clip_wpm, .75), "clips": len(clip_wpm)},
        "words_en": nw, "phrases_en": len(en),
        "filler_per_100w": round(100 * fill / nw, 2) if nw else None,
        "grammar_error_phrases": sum("grammar_error" in p["flags"] for p in en),
        "duplicate_takes": sum(1 for p in en if p.get("take_of")),
        "foreign_phrases": sum(1 for p in W["phrases"] if p["lang"] != "en"),
        "shots": len(S), "shots_usable": sum(1 for s in S if s["usable"]),
        "vertical_clips": sum(1 for f in src if f.get("vertical")),
        "shaky_shots": sum(1 for s in S if s["quality"]["shake"] >= 0.5),
        "child_drops": sorted({s["f"] for s in S if s["drop_reason"] == "child"}),
    }
    dials_file = os.path.join(EDITOR, "references/synthesis/dials.json")
    cal = jload(dials_file) if os.path.exists(dials_file) else None
    dials = notes.get("dials", {})
    gname = (notes.get("genre") or "g_travel")
    gcal = {}
    if cal:
        G = cal.get("genres", {})
        gcal = (G.get(gname) or G.get(gname.replace("g_", "", 1)) or {}).get("dials", {})
    for k, v in dials.items():
        c = gcal.get(k)
        v["calibrated_default"] = (c.get("value_uk") or c.get("value")) if isinstance(c, dict) else c
        v["calibrated_evidence"] = c.get("evidence") if isinstance(c, dict) else None
        v["calibrated"] = c is not None
    for k, c in gcal.items():          # dials the reference synthesis has but the agent did not set
        if k not in dials:
            dials[k] = {"value": "take calibrated default", "why": "not judged separately for this video", "ref": [],
                        "calibrated_default": c.get("value_uk") if isinstance(c, dict) else c, "calibrated": True}
    strength = dict(notes.get("material", {}))
    strength["minutes_raw"] = measured["minutes_raw"]
    out = {"genre": notes.get("genre"), "secondary": notes.get("secondary", []), "model_energy": notes.get("model_energy"),
           "speech_tempo_wpm": measured["speech_tempo_wpm"], "mood": notes.get("mood"), "humour": notes.get("humour"),
           "material": strength, "dials": dials, "genre_kit": notes.get("genre_kit", []), "duck_wishes": notes.get("duck_wishes", []),
           "strongest": notes.get("strongest", []), "weak": notes.get("weak", []), "story_notes": notes.get("story_notes", []),
           "measured": measured, "dials_source": dials_file if cal else "none yet (dials.json missing) - values need calibration"}
    P.save("10_analysis/profile.json", out, schema="profile/1", made_by=MADE_BY)
    print({k: measured[k] for k in ("minutes_raw", "minutes_usable", "minutes_speech_en", "speech_tempo_wpm", "shots_usable", "child_drops")})


if __name__ == "__main__":
    main()
