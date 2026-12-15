#!/usr/bin/env python3
"""story_build.py <project> [--out DIR]

Prepares the compact WORKING VIEW for the story-editing agent (it does not decide anything):
  <project>/50_build/cache/story/view.md   - read this whole file before writing 20_plan/story.json
  <project>/50_build/cache/story/view.json - the same data machine-readable

Contents: profile (genre, mood, strength, dials d_len/d_teaser/d_pace, kit plan, strongest/weak, story notes), the speech
budget (how much English survives r106 "grammar error = always cut"), the genre structure template + coverage + must-have
kit + openings/endings from the brain, the story rules, and the material clip by clip: usable shots (place / outfit / hair /
daypart / kind / seconds) and every phrase with its status USE / CUT:<reason> and soft warnings.
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storylib as L  # noqa: E402
import os as _os
_EBL = ("en", _os.environ.get("EB_LANG", "en"))  # 2026-11-26: speech language of the project (EB_LANG=es for Spanish-speaking models)

STORY_RULES = ["r50", "r59", "r69", "r70", "r71", "r81", "r83", "r84", "r94", "r106", "r107", "r121", "r27", "r28", "r51",
               "r77", "r90", "rs3", "rs4", "rs5", "rs8", "rs9", "rs15", "rs44", "rs64"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--out", help="folder for view.md/view.json (default <project>/50_build/cache/story)")
    a = ap.parse_args()
    M = L.Material(a.project)
    G = L.genre_info(M.genre)
    out = a.out or M.P.path("50_build/cache/story")
    os.makedirs(out, exist_ok=True)
    B = L.brain()
    N = {n["id"]: n for n in B["nodes"]}
    pr = M.profile
    md = []
    w = md.append

    w("# Story working view - %s / %s  (genre %s, brain %s)\n" % (M.project.get("model"), M.project.get("slug"), M.genre, G["brain_version"]))
    w("Read all of it. Then write 20_plan/story.json (CONTRACTS + SKILL.md fields) and 20_plan/missing_parts.md, run story_check.py.\n")
    w("## Profile")
    for k in ["model_energy", "speech_tempo_wpm", "mood", "humour"]:
        w("- %s: %s" % (k, pr.get(k)))
    mat = pr.get("material") or {}
    w("- material: %s - %s" % (mat.get("strength"), mat.get("why")))
    for d in ["d_len", "d_teaser", "d_pace", "d_humor", "d_gfx", "d_inserts", "d_accent"]:
        dv = (pr.get("dials") or {}).get(d) or {}
        val = dv.get("value")
        if val == "take calibrated default" or not val:
            val = "(default) " + str(dv.get("calibrated_default"))
        w("- %s: %s" % (d, val))
    w("- DUCK wishes: %s" % (pr.get("duck_wishes") or M.project.get("duck_wishes") or "none"))
    for k in ["strongest", "weak", "story_notes"]:
        if pr.get(k):
            w("\n**%s**" % k)
            for x in pr[k]:
                w("- " + x)

    bud = M.speech_budget()
    w("\n## Speech budget (r106 since 2026-11-22: grammar slips are KEPT and marked needs_sub_fix; cut = dropped, foreign, filler, swear, or unintelligible by your judgement)")
    w("| class | phrases | seconds |")
    w("|---|---|---|")
    for k, (n, s) in bud.items():
        w("| %s | %d | %.0f (%s) |" % (k, n, s, L.fmt_t(s)))
    w("Usable = English, not dropped by the analyst, not filler/swear. Phrases that cannot be understood at all: put them in `dropped` with why unintelligible. `usable_en_no_dup` removes repeated takes.")

    w("\n## Genre %s - structure template (brain tpl_%s)" % (G["id"], G["id"]))
    for part in G["template"].split(" → "):
        w("- " + part)
    w("\n**Coverage per stop:** " + G["coverage"])
    w("\n**Must-have kit** - every id goes into a beat's `genre_kit` or into missing_parts.md with a graphic/stock/AI fallback:")
    plan = {k["id"]: k.get("plan") for k in pr.get("genre_kit", [])}
    for k in G["kit"]:
        w("- `%s` %s: %s%s" % (k["id"], k["label"], k["desc"][:180], ("  | analyst plan: " + plan[k["id"]]) if plan.get(k["id"]) else ""))
    w("\n**Openings** (story field `opening`; * = proven in this genre's references):")
    for o in G["openings"]:
        w("- %s`%s` %s: %s" % ("*" if o["genre_proven"] else "", o["id"], o["label"], o["desc"][:160]))
    w("\n**Endings** (story field `ending`, list; rs3 recap or rs4 ring is required):")
    for o in G["endings"]:
        w("- %s`%s` %s: %s" % ("*" if o["genre_proven"] else "", o["id"], o["label"], o["desc"][:160]))
    w("\n**Genre rules:** " + "; ".join("%s %s" % (r["id"], r["label"][:50]) for r in G["rules"]))

    w("\n## Story rules (DUCK + references)")
    for r in STORY_RULES:
        n = N.get(r)
        if n:
            w("- %s: %s" % (r, (n.get("desc") or n.get("label"))[:230]))

    w("\n## Material clip by clip (capture order). Shots: id kind dur place | outfit / hair / daypart | M=model in frame")
    w("Phrases: id time status text. USE = allowed; CUT:<reason> = never in story.json; warnings in [ ].\n")
    byf = {}
    for s in M.shots.values():
        byf.setdefault(s["f"], {"shots": [], "phrases": []})["shots"].append(s)
    for p in M.phrases.values():
        byf.setdefault(p["f"], {"shots": [], "phrases": []})["phrases"].append(p)
    view = {"genre": G, "budget": bud, "clips": {}}
    for f in sorted(byf):
        d = byf[f]
        w("### %s" % f)
        vc = {"shots": [], "phrases": []}
        for s in sorted(d["shots"], key=lambda x: x["s"]):
            prob = M.shot_problem(s["id"])
            o, h, dp = M.look_key(s)
            if prob:
                w("- ~~%s %s %.1fs~~ %s" % (s["id"], s["kind"], M.shot_dur(s["id"]), prob))
            else:
                w("- %s %s %.1fs %s | %s / %s / %s%s%s | %s" % (s["id"], s["kind"], M.shot_dur(s["id"]), (s.get("place") or "")[:40],
                  o or "-", h or "-", dp or "-", " M" if M.with_model(s["id"]) else "",
                  (" priv:" + ",".join(s["private"])) if s.get("private") else "", s["desc"][:110]))
            vc["shots"].append({"id": s["id"], "kind": s["kind"], "dur": round(M.shot_dur(s["id"]), 1), "problem": prob,
                                "look": [o, h, dp], "model": M.with_model(s["id"]), "place": s.get("place")})
        for p in sorted(d["phrases"], key=lambda x: x["s"]):
            cr = M.cut_reason(p["id"])
            ws = M.warnings(p["id"])
            txt = p["text"] if p.get("lang", "en") in _EBL else "(%s) %s" % (p.get("lang"), p["text"][:40])
            w("  - %s %.1f-%.1f %s %s%s" % (p["id"], p["s"], p["e"], ("CUT:" + cr) if cr else "USE", txt[:150],
              (" [" + "; ".join(ws) + "]") if ws else ""))
            vc["phrases"].append({"id": p["id"], "s": p["s"], "e": p["e"], "cut": cr, "warn": ws, "text": p["text"]})
        view["clips"][f] = vc
    open(os.path.join(out, "view.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    json.dump(view, open(os.path.join(out, "view.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n_use = sum(1 for p in M.phrases.values() if not M.cut_reason(p["id"]))
    print("view: %s  (%d lines; %d phrases usable of %d; usable English speech %s of %s)" % (
        os.path.join(out, "view.md"), len(md), n_use, len(M.phrases), L.fmt_t(bud["usable_en"][1]), L.fmt_t(bud["all_en"][1])))


if __name__ == "__main__":
    main()
