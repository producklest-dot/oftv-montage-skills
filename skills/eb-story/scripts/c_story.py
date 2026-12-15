#!/usr/bin/env python3
"""c_story.py <project> [--story PATH] [--out DIR] [--prepare]

Critic c_story "Критик історії" (maker != critic: run by a DIFFERENT agent than the one who wrote story.json).
Checks story.json (+ edl.json when it exists: beat lengths then come from ebio.timeline instead of estimates).

  --prepare   writes <out>/c_story_readthrough.md (kept phrases per beat as plain text + what was cut between them) and
              <out>/c_story_manual.TEMPLATE.json. The critic agent READS the readthrough, judges, and saves
              <out>/c_story_manual.json (procedure in SKILL.md "Critic").
  (default)   runs every check of `eb critic c_story` and writes <out>/c_story.json (CONTRACTS check format).
              Manual checks without c_story_manual.json = FAIL ("no evidence").
Default out: <project>/40_checks for the report, <project>/50_build/cache/story for the readthrough/manual files.
"""
import argparse, datetime, json, os, re, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storylib as L  # noqa: E402

TEASER_MIN, TEASER_MAX = 7, 15        # rs8 shots
TEASER_MAX_S = 20.0                   # tpl_g_travel: teaser 0:06-0:20
GREETING_LATEST_S = 35.0              # all templates: greeting 0:20-0:35
VOICELESS_MAX_S = 15.0                # cov_g_travel: atmospheric montage 6-15 s
BALANCE_RATIO = 3.0                   # eb-story heuristic (not from references)
SECTION_MAX_S = 180.0                 # rs60: a marker every 1.5-3 min
STATIC_TALK_S = 45.0                  # eb-story heuristic: > 45 s of speech on <= 1 picture shot with no carried_by = static (FAIL)
STATIC_TALK_BRAIN_S = 12.0            # brain dv_home_pace / profile d_pace: no static talk shot > 12 s - enforced on the EDL by the
                                      # cutter (punch-cut / B-roll) and c_seam k_cut_static; here only a WARN so the cutter plans it
STATION_S = 10.0                      # k_ref_14 / rs50: new object or angle at least every 10 s
MANUAL_KEYS = ["dead_start", "boring", "weak_minutes"]


def K(cid, label, result, evidence, items=None):
    return {"id": cid, "label": label, "result": result, "evidence": evidence, "items": items or []}


def edl_lengths(M):
    """{beat: seconds} from the EDL (A track) if an EDL exists; None otherwise."""
    if not M.P.exists("20_plan/edl.json"):
        return None
    try:
        tl = M.P.timeline(write=False)
    except SystemExit:
        return None
    edl = M.P.load("20_plan/edl.json")
    beat_of = {c["id"]: c.get("beat") for c in edl["clips"]}
    out = {}
    for c in tl["clips"]:
        if c.get("track") == "A":
            out[beat_of.get(c["id"])] = out.get(beat_of.get(c["id"]), 0.0) + c["tl_e"] - c["tl_s"]
    return out


def prepare(M, story, cdir, sp):
    os.makedirs(cdir, exist_ok=True)
    lines = ["# c_story read-through - judge each beat ALONE: does the kept text still make sense, in this order?\n",
             "Read ONLY the text first. Then look at the 'cut between' list to see whether lost meaning is covered.\n",
             L.readthrough(M, story), "\n## Cut between kept phrases (possible holes)\n"]
    for b in L.beats_in_order(story):
        for h in L.holes(M, b):
            lines.append("- %s: after %s / before %s cut: %s" % (b["id"], h["after"], h["before"],
                         " | ".join("%s (%s) %s" % c for c in h["cut"])))
    rows, total = L.timeline_estimate(M, story)
    lines.append("\n## Estimated lengths\n")
    for r in rows:
        lines.append("- %s %s %s-%s (%.0f s, speech %.0f s) %s" % (r["id"], r["role"], L.fmt_t(r["tl_s"]), L.fmt_t(r["tl_e"]), r["est_s"], r["speech_s"], r["name"]))
    lines.append("- TOTAL ~%s" % L.fmt_t(total))
    open(os.path.join(cdir, "c_story_readthrough.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    # per-beat: answers that are still valid (beat hash unchanged) are pre-filled; only changed beats come back as null
    man, _, changed = load_manual(M, story, cdir, sp, adopt=False)
    tpl = {"reviewer": man.get("reviewer") or "<agent name - must not be the story maker>", "story_sha1": L.story_sha1(sp),
           "sense": {b["id"]: (man.get("sense") or {}).get(b["id"]) or {"ok": None, "note": ""} for b in L.beats_in_order(story) if b.get("phrases")},
           "dead_start": man.get("dead_start") or {"result": "PASS|FAIL", "evidence": "what the first 3 s / first beat show (frames if an EDL/proxy exists)"},
           "boring": man.get("boring") or {"result": "PASS|FAIL", "evidence": "", "items": [{"atom": "S05", "problem": "..."}]},
           "weak_minutes": man.get("weak_minutes") or {"result": "PASS|FAIL", "evidence": "", "items": []},
           "_to_review": [b for b, v in {b["id"]: (man.get("sense") or {}).get(b["id"]) for b in L.beats_in_order(story) if b.get("phrases")}.items() if not v]
                         + (["dead_start"] if not man.get("dead_start") else []) + (["boring", "weak_minutes"] if not man.get("boring") else [])}
    tpl.update(L.review_hashes(M, story))
    json.dump(tpl, open(os.path.join(cdir, "c_story_manual.TEMPLATE.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("readthrough: %s\ntemplate: %s" % (os.path.join(cdir, "c_story_readthrough.md"), os.path.join(cdir, "c_story_manual.TEMPLATE.json")))


def load_manual(M, story, cdir, sp, adopt=True):
    """Per-beat validity of c_story_manual.json (e2e 2026-11-22: the whole-story sha1 forced a full re-review on every small edit).
    The manual file carries beat_sha1 {beat: hash}, structure_sha1 and first_beat (storylib.review_hashes). On load:
      - a beat whose hash changed loses ONLY its 'sense' answer (pending again); other beats keep theirs;
      - dead_start is kept while the first beat (id + hash) is the same; boring / weak_minutes while the story shape is the same.
    Legacy file without beat hashes: valid if story_sha1 still matches (hashes are then adopted into the file), else all stale.
    Returns (manual dict, stale message or None, {"beats": [...changed], "dead_start": bool, "structure": bool})."""
    mp = os.path.join(cdir, "c_story_manual.json"); H = L.review_hashes(M, story)
    changed = {"beats": [], "dead_start": False, "structure": False}
    if not os.path.exists(mp): return {}, None, changed
    man = json.load(open(mp, encoding="utf-8"))
    if "beat_sha1" not in man:
        if man.get("story_sha1") != L.story_sha1(sp):
            return {}, "manual review was made for an older story.json (sha1 %s, no per-beat hashes) - re-read" % man.get("story_sha1"), changed
        if adopt:
            man.update(H); json.dump(man, open(mp + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(mp + ".tmp", mp)
        return man, None, changed
    old = man.get("beat_sha1") or {}
    sense = dict(man.get("sense") or {})
    for b, h in H["beat_sha1"].items():
        if b in sense and old.get(b) != h:
            sense.pop(b); changed["beats"].append(b)
    man["sense"] = sense
    fb = H["first_beat"]
    if man.get("first_beat") != fb or old.get(fb) != H["beat_sha1"].get(fb):
        if man.pop("dead_start", None) is not None: changed["dead_start"] = True
    if man.get("structure_sha1") != H["structure_sha1"]:
        changed["structure"] = bool(man.pop("boring", None) is not None) | bool(man.pop("weak_minutes", None) is not None)
    if any(changed.values()):
        print("c_story manual: pending again -> beats %s%s%s (other answers kept)" % (changed["beats"] or "-",
              ", dead_start" if changed["dead_start"] else "", ", boring/weak_minutes" if changed["structure"] else ""))
    return man, None, changed


def run(M, story, cdir, sp, use_edl=True):
    beats = L.beats_in_order(story)
    G = L.genre_info(M.genre)
    md = L.missing_md(M)
    rows, total = L.timeline_estimate(M, story)
    el = edl_lengths(M) if use_edl else None
    if el:  # real lengths from the EDL override estimates for the beats it contains
        t = 0.0
        for r in rows:
            if r["id"] in el:
                r["est_s"] = round(el[r["id"]], 1); r["src"] = "edl"
            r["tl_s"] = round(t, 1); t += r["est_s"]; r["tl_e"] = round(t, 1)
        total = round(t, 1)
    pos = {r["id"]: r for r in rows}
    roles = {}
    for b in beats:
        roles.setdefault(b.get("role"), []).append(b)
    man, stale, changed = load_manual(M, story, cdir, sp)
    labels = dict(L.critic_checks("c_story"))
    C = []
    src = "EDL timeline" if el else "estimates (story_check method: phrase times + 0.3 s pad, target_s)"

    # k_story_0 teaser
    t = roles.get("teaser", [None])[0]
    if not t:
        C.append(K("k_story_0", labels["k_story_0"], "FAIL", "no beat with role teaser in story.json (%d beats: %s)" % (
            len(beats), ", ".join("%s=%s" % (b["id"], b.get("role")) for b in beats)),
            [{"atom": "story", "problem": "teaser missing - build it from this video's best shots (rs8, r27)", "rule": "r27"}]))
    else:
        items = []
        n = len([s for s in t.get("shots", []) if s in M.shots])
        if not (TEASER_MIN <= n <= TEASER_MAX):
            items.append({"atom": t["id"], "problem": "%d shots, rs8 wants 7-15" % n, "rule": "rs8"})
        bad = [s for s in t.get("shots", []) if s not in M.shots or M.shot_problem(s)]
        if bad:
            items.append({"atom": t["id"], "problem": "unusable shots %s" % bad, "rule": "hard"})
        g = roles.get("greeting", [None])[0]
        if g and t.get("order", 0) > g.get("order", 0):
            items.append({"atom": t["id"], "problem": "teaser after greeting", "rule": "rs8"})
        if pos[t["id"]]["tl_e"] > TEASER_MAX_S + 0.1:
            items.append({"atom": t["id"], "problem": "teaser ends at %s (template 0:06-0:20)" % L.fmt_t(pos[t["id"]]["tl_e"]), "rule": "tpl"})
        C.append(K("k_story_0", labels["k_story_0"], "FAIL" if items else "PASS",
                   "%s: %d shots, %s-%s (%s)" % (t["id"], n, L.fmt_t(pos[t["id"]]["tl_s"]), L.fmt_t(pos[t["id"]]["tl_e"]), src), items))

    # k_story_1..3 mandatory beats with their words
    spec = [("k_story_1", "greeting", L.RX_OFTV, "OFTV"), ("k_story_2", "fan_thanks", L.RX_THANKS, "thanks"),
            ("k_story_3", "final", L.RX_ONLYFANS, "OnlyFans")]
    for cid, role, rx, word in spec:
        bs = roles.get(role)
        if not bs:
            fb = role in md.lower() and L.FALLBACK_WORDS.search(md)
            C.append(K(cid, labels[cid], "FAIL", "no %s beat; missing_parts.md %s" % (role, "has a fallback plan" if fb else "has no plan"),
                       [{"atom": "story", "problem": "%s missing" % role, "rule": "r27/r28"}]))
            continue
        txt = " ".join(M.phrases[p]["text"] for b in bs for p in b.get("phrases", []) if p in M.phrases)
        m = rx.search(txt)
        items = []
        if not m:
            items.append({"atom": bs[0]["id"], "problem": "her words in the beat do not contain '%s'" % word, "rule": "l_parts"})
        if role == "greeting" and pos[bs[0]["id"]]["tl_s"] > GREETING_LATEST_S:
            items.append({"atom": bs[0]["id"], "problem": "greeting starts at %s (template <= 0:35)" % L.fmt_t(pos[bs[0]["id"]]["tl_s"]), "rule": "tpl"})
        if role == "fan_thanks" and m and not L.RX_FANS.search(txt):
            items.append({"atom": bs[0]["id"], "problem": "thanks not addressed to fans/guys", "rule": "l_parts"})
        if role == "final" and beats[-1].get("role") != "final":
            items.append({"atom": bs[0]["id"], "problem": "final is not the last beat (last: %s)" % beats[-1]["id"], "rule": "tpl"})
        ev = "%s at %s: '%s'" % (bs[0]["id"], L.fmt_t(pos[bs[0]["id"]]["tl_s"]), (m.group(0) if m else txt[:60]))
        if role == "greeting" and m and not re.search(r"\boftv\b", txt, re.I):
            ev += " (ASR spelling; subtitles must read OFTV - listen to confirm)"
        C.append(K(cid, labels[cid], "FAIL" if items else "PASS", ev, items))

    # k_story_4 balance
    secs = [r for r in rows if r["role"] == "section"]
    items = []
    med = statistics.median([r["est_s"] for r in secs]) if secs else 0
    for r in secs:
        if med and r["est_s"] > BALANCE_RATIO * med:
            items.append({"atom": r["id"], "problem": "%.0f s > %.0fx median section %.0f s" % (r["est_s"], BALANCE_RATIO, med), "rule": "balance (heuristic)"})
        if r["est_s"] > SECTION_MAX_S:
            items.append({"atom": r["id"], "problem": "%.0f s section, needs a marker every 1.5-3 min" % r["est_s"], "rule": "rs60"})
    C.append(K("k_story_4", labels["k_story_4"], "FAIL" if items else ("PASS" if secs else "NA"),
               "%d sections, median %.0f s, min %.0f, max %.0f (%s)" % (len(secs), med, min([r["est_s"] for r in secs] or [0]),
               max([r["est_s"] for r in secs] or [0]), src) if secs else "no sections in story", items))

    # k_story_5 dead start: structure + manual look
    items = []
    if not beats:
        items.append({"atom": "story", "problem": "empty story"})
    else:
        f = beats[0]
        if f.get("role") not in ("teaser",):
            items.append({"atom": f["id"], "problem": "video opens with %s, not teaser/hook (rs9, r81)" % f.get("role"), "rule": "rs9"})
        s0 = next((s for s in f.get("shots", []) if s in M.shots), None)
        if s0 and M.shots[s0]["kind"] in ("talk",) and not f.get("phrases"):
            items.append({"atom": s0, "problem": "first shot is a talk shot without her words - risk of a nodding/waiting start", "rule": "DUCK note"})
        if s0 is None and not f.get("phrases"):
            items.append({"atom": f["id"], "problem": "first beat has neither shots nor words"})
    mm = man.get("dead_start") or {}
    if mm.get("result") == "FAIL":
        items += mm.get("items") or [{"atom": "start", "problem": mm.get("evidence", "")}]
    res = "FAIL" if items or mm.get("result") not in ("PASS", "FAIL") else "PASS"
    ev = "structure: first beat %s (%s), first shot %s; look: %s" % (beats[0]["id"] if beats else "-", beats[0].get("role") if beats else "-",
         (beats[0].get("shots") or ["-"])[0] if beats else "-", mm.get("evidence") or "MANUAL LOOK NOT DONE (c_story_manual.json dead_start)")
    C.append(K("k_story_5", labels["k_story_5"], res, ev, items))

    # k_story_6 boring places
    items = []
    for b in beats:
        r = pos[b["id"]]
        if r["voiceless"] and r["est_s"] > VOICELESS_MAX_S and b.get("role") != "teaser" and not b.get("carried_by"):
            items.append({"atom": b["id"], "problem": "%.0f s without voice and no graphics/insert plan" % r["est_s"], "rule": "r41/cov"})
        model_shots = [s for s in b.get("shots", []) if s in M.shots]
        if r["speech_s"] > STATIC_TALK_S and len(model_shots) <= 1 and not b.get("carried_by"):
            items.append({"atom": b["id"], "problem": "%.0f s of talk on %d shot(s), nothing planned to cut away to" % (r["speech_s"], len(model_shots)), "rule": "d_pace"})
        elif r["speech_s"] > STATIC_TALK_BRAIN_S and len(model_shots) <= 1 and not b.get("carried_by"):
            items.append({"atom": b["id"], "severity": "warn", "rule": "d_pace/r136",
                          "problem": "%.0f s of talk on %d shot(s) > 12 s: cutter must break it (punch-cut or B-roll)" % (r["speech_s"], len(model_shots))})
    mm = man.get("boring") or {}
    if mm.get("result") == "FAIL":
        items += mm.get("items") or [{"atom": "story", "problem": mm.get("evidence", "")}]
    res = "FAIL" if [i for i in items if i.get("severity", "fail") == "fail"] or mm.get("result") not in ("PASS", "FAIL") else "PASS"
    C.append(K("k_story_6", labels["k_story_6"], res, "auto: voiceless/static scan over %d beats; reader: %s" % (
        len(beats), mm.get("evidence") or "MANUAL READ NOT DONE (c_story_manual.json boring)"), items))

    # k_story_7 sense after cleaning
    items = []
    sense = man.get("sense") or {}
    voiced = [b for b in beats if b.get("phrases")]
    not_judged = [b["id"] for b in voiced if (sense.get(b["id"]) or {}).get("ok") is None]
    for b in voiced:
        v = sense.get(b["id"]) or {}
        if v.get("ok") is False:
            items.append({"atom": b["id"], "problem": "sense broken: " + v.get("note", ""), "rule": "r106/r14"})
    unc = []
    for b in beats:
        cov = {g.get("after") for g in b.get("gap_cover", []) or []}
        for h in L.holes(M, b):
            if h["after"] not in cov:
                unc.append("%s %s|%s" % (b["id"], h["after"], h["before"]))
    if not_judged:
        items.append({"atom": ",".join(not_judged), "problem": "beats not read by the critic%s" % (
            " (changed since the last review: %s - only these need a new read)" % ", ".join(changed["beats"]) if changed.get("beats") else ""), "rule": "procedure"})
    C.append(K("k_story_7", labels["k_story_7"], "FAIL" if items else "PASS",
               "reader %s judged %d/%d voiced beats; holes without gap_cover (for the reader to weigh): %s; readthrough %s" % (
                   man.get("reviewer", "-"), len(voiced) - len(not_judged), len(voiced), ", ".join(unc) or "none",
                   os.path.join(cdir, "c_story_readthrough.md")), items))

    # k_genrekit
    mapped = {k for b in beats for k in (b.get("genre_kit") or [])}
    items, rows_k = [], []
    for k in G["kit"]:
        if k["id"] in mapped:
            rows_k.append(k["id"] + ":beat"); continue
        line = next((l for l in md.splitlines() if k["id"] in l), "")
        if line and L.FALLBACK_WORDS.search(line):
            rows_k.append(k["id"] + ":missing_parts")
        else:
            items.append({"atom": k["id"], "problem": "%s not planned and not explained in missing_parts.md" % k["label"], "rule": "r83"})
    C.append(K("k_genrekit", labels["k_genrekit"], "FAIL" if items else "PASS", "%s kit %d items: %s" % (M.genre, len(G["kit"]), ", ".join(rows_k) or "none mapped"), items))

    # k_story_y0 no weak minutes for length
    items = []
    lr = L.parse_len_range(((M.profile.get("dials") or {}).get("d_len") or {}).get("value", ""))
    used = [p for b in beats for p in b.get("phrases", []) if p in M.phrases]
    for p in used:
        tk = M.phrases[p].get("take_of")
        if tk and tk in used:
            items.append({"atom": p, "problem": "two takes of one line used (%s)" % tk, "rule": "r71/r99"})
        if M.cut_reason(p):
            items.append({"atom": p, "problem": "phrase not allowed: " + M.cut_reason(p), "rule": "hard"})
    mm = man.get("weak_minutes") or {}
    if mm.get("result") == "FAIL":
        items += mm.get("items") or [{"atom": "story", "problem": mm.get("evidence", "")}]
    res = "FAIL" if items or mm.get("result") not in ("PASS", "FAIL") else "PASS"
    C.append(K("k_story_y0", labels["k_story_y0"], res, "length %s vs profile d_len %s; reader: %s" % (
        L.fmt_t(total), ("%s-%s" % (L.fmt_t(lr[0]), L.fmt_t(lr[1]))) if lr else "?", mm.get("evidence") or "MANUAL READ NOT DONE (weak_minutes)"), items))

    # k_ref_9 peak in teaser and before the middle
    pk = story.get("peak")
    if not pk:
        C.append(K("k_ref_9", labels["k_ref_9"], "NA", "story declares no peak event (find / stunt / result) - not a peak-type video (%s)" % M.genre))
    else:
        items = []
        tsh = set((roles.get("teaser") or [{}])[0].get("shots", []))
        if not set(pk.get("shots", [])) & tsh:
            items.append({"atom": "teaser", "problem": "peak shots %s not in teaser" % pk.get("shots"), "rule": "rs5"})
        pb = pos.get(pk.get("beat"))
        if pb and total and pb["tl_s"] > 0.5 * total:
            items.append({"atom": pk.get("beat"), "problem": "peak starts at %s > 50%% of %s" % (L.fmt_t(pb["tl_s"]), L.fmt_t(total)), "rule": "rs5"})
        C.append(K("k_ref_9", labels["k_ref_9"], "FAIL" if items else "PASS", "peak %s" % json.dumps(pk, ensure_ascii=False), items))

    # k_ref_10 title promise
    tp = story.get("title_promise")
    if not tp:
        C.append(K("k_ref_10", labels["k_ref_10"], "NA", "no title_promise in story.json (title not chosen yet / no action promised) - re-run when the title exists"))
    else:
        s = sum(pos[b]["est_s"] for b in tp.get("beats", []) if b in pos)
        C.append(K("k_ref_10", labels["k_ref_10"], "PASS" if total and s >= 0.5 * total else "FAIL",
                   "action '%s' %.0f s of %.0f s" % (tp.get("action"), s, total), [] if total and s >= 0.5 * total else [{"atom": "story", "problem": "promised action < half", "rule": "rs6"}]))

    # k_ref_11 result at start and end
    rz = story.get("result")
    if not rz:
        C.append(K("k_ref_11", labels["k_ref_11"], "NA", "story declares no result object (product / find / photos) - %s" % M.genre))
    else:
        tsh = set((roles.get("teaser") or [{}])[0].get("shots", []))
        tail = set(s for b in beats[-3:] for s in b.get("shots", []))
        ok = bool(set(rz.get("shots", [])) & tsh) and bool(set(rz.get("shots", [])) & tail)
        C.append(K("k_ref_11", labels["k_ref_11"], "PASS" if ok else "FAIL", "result shots %s; in teaser %s, in last 3 beats %s" % (
            rz.get("shots"), bool(set(rz.get("shots", [])) & tsh), bool(set(rz.get("shots", [])) & tail)),
            [] if ok else [{"atom": "story", "problem": "result not shown at start and end", "rule": "rs7"}]))

    # k_ref_12 ending
    items = []
    fin = (roles.get("final") or [None])[0]
    ending = " ".join(story.get("ending") or [])
    recap = [b for b in beats if b.get("recap")]
    ring = "en_ring" in ending
    if not (recap or ring):
        items.append({"atom": "ending", "problem": "no recap montage beat (rs3) and no ring (rs4) planned", "rule": "rs3/rs4"})
    if fin and not [s for s in fin.get("shots", []) if s in M.shots and not M.shot_problem(s)]:
        items.append({"atom": fin["id"], "problem": "final beat has no live shot - final card would sit on black", "rule": "rs4"})
    if not fin:
        items.append({"atom": "story", "problem": "no final beat"})
    if recap and fin and recap[-1].get("order", 0) > fin.get("order", 0):
        items.append({"atom": recap[-1]["id"], "problem": "recap after the final", "rule": "rs3"})
    C.append(K("k_ref_12", labels["k_ref_12"], "FAIL" if items else "PASS", "ending %r, recap beats %s, final shots %s (last frame black = check on the render)" % (
        story.get("ending"), [b["id"] for b in recap], fin.get("shots") if fin else None), items))

    # k_ref_13 goals/attempts with visible result
    gb = [b for b in beats if b.get("attempt") or b.get("goal_marker")]
    if not gb:
        C.append(K("k_ref_13", labels["k_ref_13"], "NA", "no beat declares an attempt or a goal marker (travel stops have no win/lose goal)"))
    else:
        items = [{"atom": b["id"], "problem": "no result_shown_by", "rule": "rs42"} for b in gb if not b.get("result_shown_by")]
        C.append(K("k_ref_13", labels["k_ref_13"], "FAIL" if items else "PASS", "%d goal beats" % len(gb), items))

    # k_ref_14 long process split into stations
    pb = [b for b in beats if b.get("process")]
    if not pb:
        C.append(K("k_ref_14", labels["k_ref_14"], "NA", "no long process without events declared (process: true)"))
    else:
        items = []
        for b in pb:
            n = max(1, len(b.get("shots", [])))
            if pos[b["id"]]["est_s"] / n > STATION_S:
                items.append({"atom": b["id"], "problem": "%.0f s per shot > 10 s" % (pos[b["id"]]["est_s"] / n), "rule": "rs50"})
        C.append(K("k_ref_14", labels["k_ref_14"], "FAIL" if items else "PASS", "%d process beats" % len(pb), items))

    # extra: hard stops, r69 bait, r121 continuity (story-level evidence for c_contin)
    items = []
    for b in beats:
        for p in b.get("phrases", []):
            if p not in M.phrases:
                items.append({"atom": p, "problem": "phrase does not exist"})
            elif M.cut_reason(p):
                items.append({"atom": p, "problem": M.cut_reason(p), "rule": "hard"})
        for s in b.get("shots", []):
            if s not in M.shots:
                items.append({"atom": s, "problem": "shot does not exist"})
            elif M.shot_problem(s):
                items.append({"atom": s, "problem": M.shot_problem(s), "rule": "hard"})
    C.append(K("x_hard", "Hard stops in the plan: no child/unusable shot, no foreign/dropped phrase", "FAIL" if items else "PASS",
               "%d phrases, %d shots checked" % (sum(len(b.get("phrases", [])) for b in beats), sum(len(b.get("shots", [])) for b in beats)), items))
    texts = json.dumps([{k: b.get(k) for k in ("name", "goal", "gap_cover", "carried_by")} for b in beats], ensure_ascii=False)
    m = L.RX_BAIT.search(texts)
    C.append(K("x_r69", "No editor retention bait (r69)", "FAIL" if m else "PASS", ("found %r" % m.group(0)) if m else "scanned beat names/goals/gap covers/carried_by",
               [{"atom": "story", "problem": m.group(0), "rule": "r69"}] if m else []))
    items = []
    for b in beats:
        if b.get("role") in ("teaser", "title") or b.get("recap") or b.get("contin_exempt"):
            continue
        ms = [s for s in b.get("shots", []) if s in M.shots and M.with_model(s)]
        o = {M.look_key(M.shots[s])[0] for s in ms if M.look_key(M.shots[s])[0]}
        d = {M.look_key(M.shots[s])[2] for s in ms if M.look_key(M.shots[s])[2]}
        if len(o) > 1 or len(d) > 1:
            items.append({"atom": b["id"], "problem": "look jumps inside the beat: outfit %s daypart %s" % (sorted(o), sorted(d)), "rule": "r121"})
    C.append(K("x_r121", "Inside a section outfit/daypart do not jump (r121, story level)", "FAIL" if items else "PASS",
               "model shots compared per beat from shots.json look", items))

    if stale:
        for c in C:
            if c["id"] in ("k_story_5", "k_story_6", "k_story_7", "k_story_y0"):
                c["result"] = "FAIL"; c["items"].append({"atom": "manual", "problem": stale})
    # every required check present
    have = {c["id"] for c in C}
    for cid, lab in L.critic_checks("c_story"):
        if cid not in have:
            C.append(K(cid, lab, "FAIL", "not implemented"))
    for k in C:
        if k["result"] == "PASS" and not str(k.get("evidence", "")).strip():
            k["result"] = "FAIL"; k["evidence"] = "no evidence given"
    verdict = "FAIL" if any(k["result"] == "FAIL" for k in C) else "PASS"
    return verdict, C, rows, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--story")
    ap.add_argument("--out", help="folder for c_story.json AND the readthrough/manual files (tests)")
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--piece", choices=["story", "edl"], help="which piece to judge (default: edl if 20_plan/edl.json exists). "
                    "e2e 2026-11-22: the conductor needs c_story on BOTH pieces; 'story' ignores the EDL lengths")
    a = ap.parse_args()
    M = L.Material(a.project)
    story, sp = L.load_story(M, a.story)
    cdir = a.out or M.P.path("50_build/cache/story")
    if a.prepare:
        prepare(M, story, cdir, sp); return
    piece = a.piece or ("edl" if M.P.exists("20_plan/edl.json") else "story")     # CONTRACTS v2: 40_checks/c_story__<piece>.json
    verdict, C, rows, total = run(M, story, cdir, sp, use_edl=(piece == "edl"))
    rel = L.ebio.check_rel("c_story", piece)
    out = os.path.join(a.out, os.path.basename(rel)) if a.out else M.P.path(rel)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    rep = {"critic": "c_story", "checked": "story+edl" if piece == "edl" else "story", "piece": piece, "story": sp,
           "at": datetime.datetime.now().isoformat(timespec="seconds"), "brain_version": L.ebio.brain_version(),
           "verdict": verdict, "total_s": total, "checks": C, "schema": "check/1", "made_by": "eb-story/c_story"}
    json.dump(rep, open(out + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(out + ".tmp", out)
    for k in C:
        print("%-5s %-11s %s" % (k["result"], k["id"], k["evidence"][:150]))
        for it in k["items"][:6]:
            print("        - %s: %s" % (it.get("atom"), it.get("problem")))
    print("VERDICT %s -> %s" % (verdict, out))


if __name__ == "__main__":
    main()
