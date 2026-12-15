#!/usr/bin/env python3
"""story_check.py <project> [--story PATH] [--out DIR]

Maker-side validator for 20_plan/story.json (the story editor runs it until it exits 0; it is NOT the critic).
Writes <out>/validate.json and <out>/readthrough.md (default out = <project>/50_build/cache/story). Exit 1 = errors.

Hard errors (E): ids/roles/orders; phrase/shot ids exist; no foreign / dropped / filler / swear phrase used; no child or
unusable shot; mandatory roles teaser, greeting(OFTV), fan_thanks, final(OnlyFans) present with their words - or listed in
missing_parts.md with a fallback; teaser before greeting with >= 7 shots (rs8); every genre-kit id mapped to a beat or listed
in missing_parts.md with a graphic/stock/AI fallback; continuity inside a beat (outfit + daypart of model shots, r121).
Warnings (W): needs_sub_fix phrases (r106 - subtitler corrects), duplicate takes, unclear/maybe-not-her phrases, phrase whose
own picture is unusable (voice-over only), holes in sense, voiceless beats > 15 s, greeting later than 0:35, length vs d_len,
balance, editor bait words (r69 - that one is an error), private items in shots, usable phrases neither used nor dropped.
"""
import argparse, json, os, re, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storylib as L  # noqa: E402
import os as _os
_EBL = ("en", _os.environ.get("EB_LANG", "en"))  # 2026-11-26: speech language of the project (EB_LANG=es for Spanish-speaking models)

TEASER_MIN_SHOTS = 7       # rs8: 7-15 shots of 0.5-1 s
GREETING_LATEST_S = 35.0   # tpl_g_travel / all templates: greeting with OFTV at 0:20-0:35
VOICELESS_MAX_S = 15.0     # cov_g_travel: atmospheric montage 6-15 s between stops (longer needs graphics/inserts: carried_by)
BALANCE_RATIO = 3.0        # heuristic of eb-story (not from references): a section > 3x the median section is reported
EXEMPT_CONTIN = {"teaser", "title"}


def validate(M, story):
    E, W, info = [], [], {}
    beats = L.beats_in_order(story)
    G = L.genre_info(M.genre)
    md = L.missing_md(M)
    mdl = md.lower()
    ids = [b.get("id") for b in beats]
    if len(set(ids)) != len(ids):
        E.append("duplicate beat ids")
    orders = [b.get("order") for b in beats]
    if None in orders or len(set(orders)) != len(orders):
        E.append("every beat needs a unique `order`")
    used_ph, used_sh = {}, {}
    dropped = {d.get("phrase"): d.get("why") for d in story.get("dropped", [])}
    for b in beats:
        bid = b.get("id", "?")
        if not re.fullmatch(r"S\d{2}", bid or ""):
            E.append("%s: beat id must be S## (CONTRACTS)" % bid)
        if b.get("role") not in L.ROLES:
            E.append("%s: role %r not in %s" % (bid, b.get("role"), L.ROLES))
        if b.get("target_s") is None:
            W.append("%s: no target_s - estimate uses speech only" % bid)
        for pid in b.get("phrases", []):
            if pid not in M.phrases:
                E.append("%s: phrase %s does not exist" % (bid, pid)); continue
            cr = M.cut_reason(pid)
            if cr:
                E.append("%s: phrase %s is %s - not allowed (%s)" % (bid, pid, cr, M.phrases[pid]["text"][:50]))
            if pid in used_ph:
                E.append("%s: phrase %s already used in %s" % (bid, pid, used_ph[pid]))
            if pid in dropped:
                E.append("%s: phrase %s is both used and in dropped" % (bid, pid))
            used_ph[pid] = bid
            sh = M.shot_of_phrase(pid)
            if sh is None or M.shot_problem(sh["id"]):
                W.append("%s: %s's own picture is unusable (%s) - voice-over only, lips must not be seen" % (
                    bid, pid, M.shot_problem(sh["id"]) if sh else "no shot"))
            elif sh["id"] not in b.get("shots", []):
                W.append("%s: %s is spoken in %s which is not in the beat's shots (voice-over?)" % (bid, pid, sh["id"]))
        for pid, t in (b.get("trims") or {}).items():
            if pid not in b.get("phrases", []):
                E.append("%s: trim for %s which is not in the beat" % (bid, pid))
            elif any(t.get(k) and t[k] not in M.phrases[pid]["w"] for k in ("w_in", "w_out")):
                E.append("%s: trim word ids of %s are not words of that phrase" % (bid, pid))
        for rid in b.get("shots", []):
            if rid not in M.shots:
                E.append("%s: shot %s does not exist" % (bid, rid)); continue
            pr = M.shot_problem(rid)
            if pr:
                E.append("%s: shot %s %s" % (bid, rid, pr))
            if M.shots[rid].get("private"):
                W.append("%s: shot %s has private items %s -> eb-privacy must cover/avoid (r110)" % (bid, rid, M.shots[rid]["private"]))
            used_sh.setdefault(rid, []).append(bid)
    free = {b["id"] for b in beats if b.get("role") in ("teaser", "title") or b.get("recap")}
    for rid, bs in used_sh.items():
        body = [x for x in bs if x not in free]
        if len(body) > 1:
            W.append("shot %s used in %s (repeat outside teaser/title/recap - r71 repeats)" % (rid, bs))

    # --- mandatory roles
    roles = {}
    for b in beats:
        roles.setdefault(b.get("role"), []).append(b)
    content = {"greeting": (L.RX_OFTV, "OFTV"), "final": (L.RX_ONLYFANS, "OnlyFans"), "fan_thanks": (L.RX_THANKS, "thank")}
    for r in L.MANDATORY:
        if r not in roles:
            if r in mdl and L.FALLBACK_WORDS.search(md):
                W.append("mandatory %s missing in story but explained in missing_parts.md" % r)
            else:
                E.append("mandatory beat %s missing (and not in missing_parts.md with a fallback) - r27/r28" % r)
            continue
        if r in content:
            rx, word = content[r]
            txt = " ".join(M.phrases[p]["text"] for b in roles[r] for p in b.get("phrases", []) if p in M.phrases)
            if not rx.search(txt):
                if word.lower() in mdl:
                    W.append("%s: her words do not say %s - fallback in missing_parts.md" % (r, word))
                else:
                    E.append("%s: none of its phrases says %s and missing_parts.md has no fallback" % (r, word))
            elif r == "greeting" and not re.search(r"\boftv\b", txt, re.I):
                W.append("greeting: ASR spelled OFTV as %r - subtitler writes OFTV; listen to confirm" % L.RX_OFTV.search(txt).group(0))
            if r == "fan_thanks" and not L.RX_FANS.search(txt):
                W.append("fan_thanks: thanks found but no 'fans/guys/support' word - check it is addressed to the fans")
    rows, total = L.timeline_estimate(M, story)
    pos = {r["id"]: r for r in rows}
    for b in beats:
        ph = [p for p in b.get("phrases", []) if p in M.phrases]
        pos[b["id"]]["subfix_s"] = round(sum(L.trimmed(M, b, p)[0] for p in ph if "needs_sub_fix" in M.warnings(p)), 1)
        pos[b["id"]]["clean_s"] = round(sum(L.trimmed(M, b, p)[0] for p in ph if "needs_sub_fix" not in M.warnings(p)), 1)
    if "teaser" in roles and "greeting" in roles:
        t, g = roles["teaser"][0], roles["greeting"][0]
        if t.get("order", 0) > g.get("order", 0):
            E.append("teaser must stand before the greeting (rs8)")
        if len([s for s in t.get("shots", []) if s in M.shots]) < TEASER_MIN_SHOTS:
            E.append("teaser has %d shots; rs8 wants 7-15 shots of 0.5-1 s" % len(t.get("shots", [])))
        if pos[g["id"]]["tl_s"] > GREETING_LATEST_S:
            W.append("greeting starts at ~%s (template: 0:20-0:35)" % L.fmt_t(pos[g["id"]]["tl_s"]))
    first = rows[0] if rows else None
    if first and first["role"] not in ("teaser",):
        W.append("first beat is %s - rs9/r81: the first 3 s must be action or her hook line from this video" % first["role"])

    # --- genre kit
    mapped = {}
    for b in beats:
        for k in b.get("genre_kit", []) or []:
            mapped.setdefault(k, []).append(b["id"])
    kit_rows = []
    for k in G["kit"]:
        if k["id"] in mapped:
            kit_rows.append((k["id"], "beat " + ",".join(mapped[k["id"]])))
            continue
        line = next((l for l in md.splitlines() if k["id"] in l), "")
        if line and L.FALLBACK_WORDS.search(line):
            kit_rows.append((k["id"], "missing_parts.md: " + line.strip()[:120]))
        elif line:
            E.append("genre kit %s is in missing_parts.md but its line names no fallback (graphic/stock/AI/insert/map/card)" % k["id"])
            kit_rows.append((k["id"], "NO FALLBACK"))
        else:
            E.append("genre kit %s (%s) not planned in any beat and not in missing_parts.md (r83)" % (k["id"], k["label"]))
            kit_rows.append((k["id"], "MISSING"))
    for k in mapped:
        if k not in [x["id"] for x in G["kit"]]:
            W.append("genre_kit id %s is not part of %s kit (mixed genre r84? fine if intended)" % (k, M.genre))

    # --- continuity (r121) inside a beat
    contin = []
    for b in beats:
        if b.get("role") in EXEMPT_CONTIN or b.get("contin_exempt") or b.get("recap"):
            continue
        ms = [s for s in b.get("shots", []) if s in M.shots and M.with_model(s)]
        outfits = {M.look_key(M.shots[s])[0] for s in ms if M.look_key(M.shots[s])[0]}
        hairs = {M.look_key(M.shots[s])[1] for s in ms if M.look_key(M.shots[s])[1]}
        dps = {M.look_key(M.shots[s])[2] for s in ms if M.look_key(M.shots[s])[2]}
        dps_all = {M.look_key(M.shots[s])[2] for s in b.get("shots", []) if s in M.shots and M.look_key(M.shots[s])[2]}
        dps_all.discard("golden") if dps_all - {"golden"} <= {"day"} else None
        row = {"beat": b["id"], "outfits": sorted(outfits), "hair": sorted(hairs), "daypart_model": sorted(dps), "daypart_all": sorted(dps_all)}
        contin.append(row)
        if len(outfits) > 1:
            E.append("%s: outfit jumps inside the beat %s (r121) - split the beat or move shots" % (b["id"], sorted(outfits)))
        if len(dps) > 1:
            E.append("%s: daypart of her shots jumps %s (r121)" % (b["id"], sorted(dps)))
        if len(hairs) > 1:
            W.append("%s: hair notes differ %s - look at frames (may be the same hair described differently)" % (b["id"], sorted(hairs)))
        if len(dps_all) > 1 and len(dps) <= 1:
            W.append("%s: b-roll daypart differs from her shots %s" % (b["id"], sorted(dps_all)))

    # --- phrases: soft flags, duplicates, holes, bait
    nsf = []
    for pid, bid in used_ph.items():
        for wv in M.warnings(pid):
            if wv == "needs_sub_fix":
                nsf.append(pid)
            elif wv.startswith("dup_take_of:"):
                orig = wv.split(":", 1)[1]
                if orig in used_ph:
                    W.append("%s and %s are takes of the same line - keep the best one (r99)" % (pid, orig))
            elif not wv.startswith("short"):
                W.append("%s %s: %s" % (bid, pid, wv))
    hole_rows = []
    for b in beats:
        covered = {(g.get("after"), g.get("before")) for g in b.get("gap_cover", []) or []} | {g.get("after") for g in b.get("gap_cover", []) or []}
        for h in L.holes(M, b):
            ok = (h["after"], h["before"]) in covered or h["after"] in covered
            hole_rows.append(dict(h, beat=b["id"], covered=ok))
            if not ok:
                W.append("%s: phrases cut between %s and %s (%s) - check sense, add gap_cover if meaning is lost (r106/r14)" % (
                    b["id"], h["after"], h["before"], "; ".join("%s %s" % (c[0], c[1]) for c in h["cut"])))
    texts = json.dumps([{k: b.get(k) for k in ("name", "goal", "gap_cover", "carried_by")} for b in beats], ensure_ascii=False)
    m = L.RX_BAIT.search(texts)
    if m:
        E.append("editor retention bait %r in the story plan (r69)" % m.group(0))

    # --- length, balance, voiceless
    lr = L.parse_len_range(((M.profile.get("dials") or {}).get("d_len") or {}).get("value", ""))
    if lr and not (lr[0] * 0.85 <= total <= lr[1] * 1.15):
        W.append("estimated length %s outside profile d_len %s-%s (r94: length = what the material holds; justify in missing_parts.md)" % (
            L.fmt_t(total), L.fmt_t(lr[0]), L.fmt_t(lr[1])))
    secs = [r for r in rows if r["role"] == "section"]
    med = statistics.median([r["est_s"] for r in secs]) if secs else 0
    for r in secs:
        if med and r["est_s"] > BALANCE_RATIO * med:
            W.append("%s %s: %.0f s is > %.0fx the median section (%.0f s) - balance (heuristic)" % (r["id"], r["name"], r["est_s"], BALANCE_RATIO, med))
        if r["est_s"] > 180:
            W.append("%s: section longer than 3 min - needs a structural/graphic marker inside (rs60: every 1.5-3 min)" % r["id"])
    for b in beats:
        r = pos[b["id"]]
        if r["voiceless"] and r["est_s"] > VOICELESS_MAX_S and b.get("role") not in ("teaser",) and not b.get("carried_by"):
            W.append("%s: %.0f s without her voice and no `carried_by` (graphics/inserts/music plan) - cov: montage 6-15 s" % (b["id"], r["est_s"]))
        if r["picture_s"] + 0.5 < r["est_s"] and not b.get("carried_by"):
            W.append("%s: listed shots give %.0f s of picture for %.0f s - add shots or carried_by" % (b["id"], r["picture_s"], r["est_s"]))
    # usable phrases not decided
    undecided = [p for p in M.phrases if not M.cut_reason(p) and p not in used_ph and p not in dropped
                 and M.phrases[p].get("lang", "en") in _EBL and len(M.phrases[p].get("w", [])) > 3]
    info.update({"rows": rows, "total_s": total, "kit": kit_rows, "continuity": contin, "holes": hole_rows,
                 "needs_sub_fix": sorted(nsf), "undecided_phrases": undecided,
                 "speech_used_s": round(sum(M.phrase_dur(p) for p in used_ph), 1), "phrases_used": len(used_ph),
                 "budget": M.speech_budget()})
    if undecided:
        W.append("%d usable phrases (> 3 words) are neither used nor in `dropped` - decide each: %s" % (len(undecided), ", ".join(undecided[:30])))
    return E, W, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--story")
    ap.add_argument("--out")
    a = ap.parse_args()
    M = L.Material(a.project)
    story, sp = L.load_story(M, a.story)
    out = a.out or M.P.path("50_build/cache/story")
    os.makedirs(out, exist_ok=True)
    E, W, info = validate(M, story)
    open(os.path.join(out, "readthrough.md"), "w", encoding="utf-8").write(
        "# Read-through: kept phrases per beat (does each beat still make sense alone?)\n\n" + L.readthrough(M, story))
    json.dump({"story": sp, "errors": E, "warnings": W, **{k: v for k, v in info.items()}},
              open(os.path.join(out, "validate.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("beat  role        tl_start  est_s  speech_s (clean/subfix)  picture_s  name")
    for r in info["rows"]:
        print("%-5s %-11s %8s %6.1f %9.1f (%5.1f/%5.1f) %10.1f  %s" % (r["id"], r["role"], L.fmt_t(r["tl_s"]), r["est_s"], r["speech_s"],
              r.get("clean_s", 0), r.get("subfix_s", 0), r["picture_s"], r["name"][:40]))
    print("TOTAL ~%s | her speech used %s in %d phrases (%d need subtitle grammar fix) | usable in material %s" % (
        L.fmt_t(info["total_s"]), L.fmt_t(info["speech_used_s"]), info["phrases_used"], len(info["needs_sub_fix"]), L.fmt_t(info["budget"]["usable_en"][1])))
    print("genre kit:")
    for k, v in info["kit"]:
        print("  %-16s %s" % (k, v))
    for e in E:
        print("E", e)
    for w in W:
        print("W", w)
    print("%d errors, %d warnings -> %s" % (len(E), len(W), os.path.join(out, "validate.json")))
    sys.exit(1 if E else 0)


if __name__ == "__main__":
    main()
