#!/usr/bin/env python3
"""fresh_packet.py - the "fresh eye" packet for c_fresh on the FINAL + the density/evenness measurement (eb-screen-critics).

Problem (E2E 2026-11-22): c_fresh__final and the child-guard final look were answered by the agent that MADE the edit.
The maker cannot be the critic (r146/r147). This script makes a SELF-CONTAINED packet that a conductor hands to an
INDEPENDENT agent (one that made no element of this project), and refuses any review whose author is a maker.

  build  <project>            -> 40_checks/fresh_packet/  (contact sheets 1 fps, seam triplets, first 3 s, rules.md,
                                 numbers.md, density.json, look_request.md, packet.json, review.template.json)
  verify <project> [--merge]  -> checks 40_checks/fresh_packet/review.json: author is not a maker, packet + FINAL hash
                                 current, every question answered. Writes verdict.json. --merge copies the accepted
                                 answers into 40_checks/fresh_look/fresh_look.json (the looking-agent file fresh.py reads).
  density <project>           -> only the density/evenness check (prints + density.json)
  makers <project>            -> who made what (made_by of every plan/element/build file)

Python API for other critics (eb-gfx-critics fresh.py, eb-child-guard): makers(root), author_is_maker(author, root),
review_ok(root, review, packet) -> (ok, reasons), density(root) -> check rows.
"""
import argparse, collections, datetime, glob, hashlib, json, os, re, subprocess, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
import ebio  # noqa: E402

EB = os.path.expanduser("~/Editor/eb")
DIALS = os.path.expanduser("~/Editor/references/synthesis/dials.json")
BRAIN = os.path.expanduser("~/Editor/brain.json")
PK = "40_checks/fresh_packet"
# questions = the same keys eb-gfx-critics fresh.py merges from fresh_look.json (kept identical on purpose)
QUESTIONS = [
    ("boring", "k_fresh_0", "Where is it boring? timecodes (contact sheets) or 'none'"),
    ("unclear", "k_fresh_1", "Where is it unclear what happens / where we are? timecodes or 'none'"),
    ("looks_500", "k_fresh_2", "Looks like a $500 edit, not $20? true/false + why"),
    ("gfx_not_raw", "k_fresh_3", "Graphics look finished (not raw)? true/false + worst timecode"),
    ("vs_reference", "k_fresh_4", "Against the genre numbers in numbers.md: does it beat the references? true/false + what is missing"),
    ("modern", "k_fresh_x0", "Graphics modern / in trend? true/false"),
    ("no_presets", "k_fresh_x1", "No template presets visible? true/false + timecode"),
    ("in_space", "k_fresh_x2", "Graphics live in the space of the shot? true/false + timecode"),
    ("rhythm", "k_fresh_x3", "Cuts land on speech/music (seam triplets)? true/false"),
    ("one_style", "k_fresh_x4", "One thought-through style for the whole video? true/false"),
    ("first30", "k_fresh_x5", "First 30 s impress AND hook with the story? true/false + why"),
    ("not_reading", "k_fresh_y0", "She never visibly reads from a screen? true/false + timecode"),
    ("first3", "k_ref_2", "First 3 s = action or her phrase from THIS video (no logo/template/warm-up)? true/false"),
    ("pov_ok", "k_ref_6", "No POV/action stretch > 20 s without a cutaway? true/false + timecode"),
    ("explain_ok", "k_ref_8", "No explanation block (map, history, rules) > ~20 s before the action? true/false + timecode"),
]


def tc(t):
    m = int(t // 60); return "%d:%04.1f" % (m, t - 60 * m)


def file_hash(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 22), b""): h.update(blk)
    return h.hexdigest()[:16]


def _norm(s): return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


# ---------------------------------------------------------------- makers
def makers(root):
    """{made_by string: [files]} for every plan / element / build json + the tokens inside it ('eb-motion (planner: e2e
    agent)' -> 'eb-motion', 'e2e agent'). An author equal to / contained in any of them is a maker."""
    out = collections.defaultdict(list)
    for pat in ("20_plan/*.json", "30_elements/*/*.json", "30_elements/*/*/*.json", "50_build/*.json", "10_analysis/*.json"):
        for p in glob.glob(os.path.join(root, pat)):
            try: d = json.load(open(p, encoding="utf-8"))
            except Exception: continue
            for k in ("made_by", "maker", "agent", "author"):
                v = d.get(k) if isinstance(d, dict) else None
                if isinstance(v, str) and v.strip(): out[v.strip()].append(os.path.relpath(p, root))
    lst = os.path.join(root, PK, "makers_extra.json")      # the conductor lists agent names it used as makers here
    if os.path.exists(lst):
        for v in json.load(open(lst)).get("agents", []): out[v].append("fresh_packet/makers_extra.json")
    return dict(out)


def maker_tokens(root):
    toks = set()
    for m in makers(root):
        n = _norm(m); toks.add(n)
        for part in re.split(r"[(),:;/+=]| and ", m):
            p = _norm(part.replace("planner", "").replace("agent)", "agent"))
            if len(p) >= 3: toks.add(p)
    return toks


def author_is_maker(author, root):
    """True if `author` (dict with 'agent' or a string) is - or claims to be - one of the makers."""
    a = author.get("agent") if isinstance(author, dict) else author
    if not a or not str(a).strip(): return True, "no author.agent given"
    na = _norm(a)
    for neg in ("not the maker", "not a maker", "not maker", "non maker", "never the maker"):   # round 2: 'X (not the maker)' was refused
        na = na.replace(neg, " ")
    if "maker" in na.split() or na in ("e2e agent", "me", "self", "same agent"): return True, "author '%s' says it is the maker" % a
    if isinstance(author, dict) and str(author.get("role", "")).lower() not in ("independent", "independent fresh eye", "independent looker"):
        return True, "author.role must be 'independent' (got %r)" % author.get("role")
    for t in maker_tokens(root):
        if na == t or (len(na) >= 5 and na in t) or (len(t) >= 5 and t in na and not t.startswith("eb ")):
            return True, "author '%s' matches maker '%s'" % (a, t)
    return False, ""


# ---------------------------------------------------------------- brain numbers
def genre_numbers(root):
    prof = json.load(open(os.path.join(root, "10_analysis/profile.json"))) if os.path.exists(os.path.join(root, "10_analysis/profile.json")) else {}
    g = prof.get("genre")
    B = json.load(open(BRAIN)); N = {n["id"]: n for n in B["nodes"]}
    dv = [l["target"] for l in B["links"] if l["source"] == g and str(l["target"]).startswith("dv_")] if g else []
    gl = json.load(open(DIALS)).get("global", {}) if os.path.exists(DIALS) else {}
    def rng(desc, unit_re):
        m = re.search(r"Наша ціль:\s*([0-9.]+)\s*-\s*([0-9.]+)\s*" + unit_re, desc or "")
        return (float(m.group(1)), float(m.group(2))) if m else None
    gfx = next((rng(N[d]["desc"], r"(?:елемент|под|текст)") for d in dv if d.endswith("_gfx")), None)
    gsrc = next(("%s: %s" % (d, N[d]["desc"]) for d in dv if d.endswith("_gfx")), None)
    if not gfx:
        m = re.search(r"target\s*([0-9.]+)-([0-9.]+)", str(gl.get("gfx_per_min", ""))); gfx = (float(m.group(1)), float(m.group(2))) if m else (2.0, 4.0)
        gsrc = "dials.json global gfx_per_min: %s" % gl.get("gfx_per_min")
    return {"genre": g, "dv": {d: N[d]["desc"] for d in dv}, "gfx_per_min": gfx, "gfx_src": gsrc,
            "max_static_s": float(gl.get("max_static_talk_s", 12)), "max_static_src": "dials.json global max_static_talk_s (%s)" % gl.get("max_static_talk_s", 12),
            "talk_shot_s": 6.0, "talk_shot_src": "dials.json global typical_shot_s: %s" % gl.get("typical_shot_s", "target 2-4 s action, 3-6 s talk")}


# ---------------------------------------------------------------- density / evenness
def scene_cuts(video):
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "info", "-threads", "4", "-i", video, "-vf",
           "scale=320:-2,select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr
    return [round(float(m), 3) for m in re.findall(r"pts_time:([0-9.]+)", err)]


def density(root, video=None, cache=None):
    """Visual events on the FINAL: cut (timeline + detector), B-roll in/out (track B), punch-in (EDL punch), graphic in/out.
    Returns (check rows, detail). Numbers from the brain (genre dial *_gfx 'Наша ціль', dials.json global)."""
    P = ebio.Project(root); tl = P.load("50_build/timeline.json"); video = video or P.path("50_build/FINAL.mp4")
    dur = float(tl.get("dur") or 0)
    edl = P.load("20_plan/edl.json") if P.exists("20_plan/edl.json") else {"clips": []}
    punch = {c["id"]: c.get("punch") for c in edl.get("clips", [])}
    ev = []
    for t in tl.get("cuts", []): ev.append((float(t), "cut"))
    for c in tl.get("clips", []):
        if c.get("track") == "B": ev += [(float(c["tl_s"]), "B-roll in %s" % c["id"]), (float(c["tl_e"]), "B-roll out %s" % c["id"])]
        elif punch.get(c["id"]): ev.append((float(c["tl_s"]), "punch-in %s x%.2f" % (c["id"], float(punch[c["id"]].get("scale", 1)))))
    gfx = (((tl.get("layers") or {}).get("placed") or {}).get("gfx_over", []) + (((tl.get("layers") or {}).get("placed") or {}).get("gfx_behind", [])))
    for g in gfx: ev += [(float(g["tl_s"]), "graphic in %s" % g["id"]), (float(g["tl_e"]), "graphic out %s" % g["id"])]
    ck = os.path.join(cache or P.path("50_build/cache/eb-screen-critics"), "scenecuts_%s.json" % file_hash(video)[:12])
    if os.path.exists(ck): det = json.load(open(ck))
    else:
        det = scene_cuts(video); os.makedirs(os.path.dirname(ck), exist_ok=True); json.dump(det, open(ck, "w"))
    ev += [(t, "detector cut") for t in det]
    ev = sorted((t, k) for t, k in ev if 0 < t < dur)
    pts = [0.0] + [t for t, _ in ev] + [dur]
    gaps = sorted(((pts[i + 1] - pts[i], pts[i], pts[i + 1]) for i in range(len(pts) - 1)), reverse=True)
    NB = genre_numbers(root)
    lo, hi = NB["gfx_per_min"]; mx = NB["max_static_s"]; warn_s = NB["talk_shot_s"]
    rows, items = [], []
    for g_, a, b in gaps[:5]:
        if g_ > mx: items.append({"atom": "tl", "tl": round(a, 2), "tl_end": round(b, 2), "tc": "%s-%s" % (tc(a), tc(b)), "problem": "%.1f s with no visual event (no cut, B-roll, punch-in or graphic)" % g_,
                                  "severity": "fail", "rule": "k_ref_0 / dials max_static_talk_s", "route": "eb-cutter", "fix": "cutaway or punch-in inside %s-%s" % (tc(a), tc(b))})
        elif g_ > warn_s: items.append({"atom": "tl", "tl": round(a, 2), "tl_end": round(b, 2), "tc": "%s-%s" % (tc(a), tc(b)), "problem": "%.1f s with no visual event (> %.0f s talk-shot target)" % (g_, warn_s),
                                        "severity": "warn", "rule": "dials typical_shot_s", "route": "eb-cutter"})
    longest = gaps[0] if gaps else (0, 0, 0)
    rows.append({"id": "k_density_static", "label": "Longest stretch with no visual event (cut, B-roll, punch-in, graphic)", "result": "FAIL" if any(i["severity"] == "fail" for i in items) else "PASS",
                 "evidence": "%d visual events in %.1f s; longest empty stretch %.1f s at %s-%s; limit %.0f s (%s), warn > %.0f s (%s)" % (
                     len(ev), dur, longest[0], tc(longest[1]), tc(longest[2]), mx, NB["max_static_src"], warn_s, NB["talk_shot_src"]), "items": items})
    gs = sorted(float(g["tl_s"]) for g in gfx)
    rate = len(gs) / max(1e-6, dur / 60.0)
    it2 = []
    wins = [(w, sum(1 for t in gs if w <= t < w + 60)) for w in np.arange(0, max(0.0, dur - 60) + 1e-6, 10.0)] or [(0.0, len(gs))]
    for w, n in wins:
        if n == 0: it2.append({"atom": "gfx", "tl": float(w), "tc": "%s-%s" % (tc(w), tc(min(dur, w + 60))), "problem": "no graphic in this minute", "severity": "fail", "rule": "dials gfx_per_min 'evenly spread'", "route": "eb-motion"})
        elif n > hi + 2: it2.append({"atom": "gfx", "tl": float(w), "tc": "%s-%s" % (tc(w), tc(min(dur, w + 60))), "problem": "%d graphics in one minute (cluster, genre target %.0f-%.0f)" % (n, lo, hi), "severity": "warn", "rule": "RECIPES G2", "route": "eb-motion"})
    if rate < lo and dur >= 45: it2.append({"atom": "gfx", "tl": 0.0, "problem": "%.1f graphics/min < genre target %.0f-%.0f" % (rate, lo, hi), "severity": "fail", "rule": NB["gfx_src"][:80], "route": "eb-motion"})
    elif rate > hi: it2.append({"atom": "gfx", "tl": 0.0, "problem": "%.1f graphics/min > genre target %.0f-%.0f" % (rate, lo, hi), "severity": "warn", "rule": NB["gfx_src"][:80], "route": "eb-motion"})
    edges = [0.0] + gs + [dur]
    gg = sorted(((edges[i + 1] - edges[i], edges[i], edges[i + 1]) for i in range(len(edges) - 1)), reverse=True)
    lim = 2 * 60.0 / lo
    for g_, a, b in gg:
        if g_ > lim: it2.append({"atom": "gfx", "tl": round(a, 2), "tl_end": round(b, 2), "tc": "%s-%s" % (tc(a), tc(b)), "problem": "%.0f s between graphics (uneven: > 2 x 60/%.0f s)" % (g_, lo), "severity": "fail", "rule": "dials gfx_per_min 'evenly spread'", "route": "eb-motion"})
    spread = "gaps between graphic starts %s" % ", ".join("%.0f s (%s-%s)" % (g_, tc(a), tc(b)) for g_, a, b in sorted(gg, key=lambda x: x[1]))
    rows.append({"id": "k_density_gfx", "label": "Graphics per minute and even spread", "result": "FAIL" if any(i["severity"] == "fail" for i in it2) else "PASS",
                 "evidence": "%d graphics in %.1f s = %.1f/min (genre target %.0f-%.0f: %s); 60-s windows %s; %s; uneven limit %.0f s" % (
                     len(gs), dur, rate, lo, hi, (NB["gfx_src"] or "")[:90], [n for _, n in wins], spread, lim), "items": it2})
    detail = {"events": [{"t": round(t, 3), "tc": tc(t), "kind": k} for t, k in ev], "longest_empty": [{"s": round(a, 2), "e": round(b, 2), "len": round(g_, 2)} for g_, a, b in gaps[:5]],
              "gfx_starts": gs, "numbers": {k: v for k, v in NB.items() if k != "dv"}}
    return rows, detail


# ---------------------------------------------------------------- packet
def grab(video, t, w):
    import cv2
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % max(0, t), "-i", video, "-frames:v", "1", "-vf", "scale=%d:-2" % w,
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    return cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)


def label(img, s):
    import cv2
    cv2.putText(img, s, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 4); cv2.putText(img, s, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 1)
    return img


def sheet(video, times, cols, w, path, labels=None):
    import cv2
    tiles = []
    for i, t in enumerate(times):
        f = grab(video, t, w)
        if f is None: f = np.zeros((int(w * 9 / 16), w, 3), np.uint8)
        tiles.append(label(f, labels[i] if labels else tc(t)))
    h = tiles[0].shape[0]
    while len(tiles) % cols: tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
    cv2.imwrite(path, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 86]); return path


def build(root):
    P = ebio.Project(root); video = P.path("50_build/FINAL.mp4")
    if not os.path.exists(video): raise SystemExit("no 50_build/FINAL.mp4")
    out = P.path(PK); os.makedirs(os.path.join(out, "seams"), exist_ok=True)
    vh = file_hash(video); pr = ebio.probe_video(video); dur = float(pr.get("frames") or 0) / float(pr.get("fps") or 60)
    old = json.load(open(os.path.join(out, "packet.json"))) if os.path.exists(os.path.join(out, "packet.json")) else {}
    if old.get("checked_sha1_16") and old["checked_sha1_16"] != vh:   # the old packet showed another render -> moved aside
        dst = "/Volumes/CLAUDE/3_Work/_to_delete/eb-screen-critics/%s_fresh_packet_%s" % (os.path.basename(root), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        __import__("shutil").move(out, dst); os.makedirs(os.path.join(out, "seams"), exist_ok=True)
    files = []
    ts = list(np.arange(0.0, dur, 1.0))
    for k in range(0, len(ts), 30):
        files.append(sheet(video, ts[k:k + 30], 6, 480, os.path.join(out, "contact_%02d.jpg" % (k // 30 + 1))))
    files.append(sheet(video, [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5], 4, 640, os.path.join(out, "first3.jpg")))
    tl = P.load("50_build/timeline.json")
    cuts = sorted(set([round(float(c), 3) for c in tl.get("cuts", [])] + [round(float(c["tl_s"]), 3) for c in tl.get("clips", []) if c.get("track") == "B"] +
                      [round(float(c["tl_e"]), 3) for c in tl.get("clips", []) if c.get("track") == "B"]))
    cuts = [c for c in cuts if 0.1 < c < dur - 0.1]
    for i, c in enumerate(cuts):
        files.append(sheet(video, [c - 0.25, c + 0.02, c + 0.3], 3, 560, os.path.join(out, "seams", "seam_%02d_%s.jpg" % (i + 1, tc(c).replace(":", "m").replace(".", "s"))),
                           labels=["%s before" % tc(c - 0.25), "%s cut" % tc(c + 0.02), "%s after" % tc(c + 0.3)]))
    rows, det = density(root, video)
    json.dump({"schema": "density/1", "made_by": "eb-screen-critics fresh_packet", "video": "50_build/FINAL.mp4", "checked_sha1_16": vh, "checks": rows, "detail": det},
              open(os.path.join(out, "density.json"), "w"), ensure_ascii=False, indent=1)
    crit = subprocess.run([EB, "critic", "c_fresh"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    open(os.path.join(out, "rules.md"), "w").write("# Rules the viewer judges (brain: eb critic c_fresh)\n\n" + crit +
        "\n\n# House rules that matter for a viewer (DUCK)\n- maker != critic; answer as a viewer who sees this video for the first time\n"
        "- every finding = timecode + one-line reason; 'maybe' is a finding\n- weak material is adapted, not 'reshoot'\n")
    NB = genre_numbers(root)
    gen = subprocess.run([EB, "genre", NB["genre"]], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout if NB["genre"] else ""
    open(os.path.join(out, "numbers.md"), "w").write("# Genre numbers (brain, eb genre %s + eb numbers)\n\n" % NB["genre"] + "\n".join("- %s: %s" % kv for kv in NB["dv"].items()) +
        "\n\n# Global limits (dials.json)\n- max static talk %s s\n- %s\n\n# Measured on this FINAL (density.json)\n" % (NB["max_static_s"], NB["talk_shot_src"]) +
        "\n".join("- %s %s: %s" % (r["id"], r["result"], r["evidence"]) for r in rows) + "\n\n# Genre card\n" + gen)
    mk = makers(root)
    manifest = {"schema": "fresh_packet/1", "made_by": "eb-screen-critics fresh_packet", "at": datetime.datetime.now().isoformat(timespec="seconds"),
                "video": "50_build/FINAL.mp4", "checked_sha1_16": vh, "dur": round(dur, 2), "files": [os.path.relpath(f, out) for f in files] + ["rules.md", "numbers.md", "density.json"],
                "makers": sorted(mk), "questions": [q for q, _, _ in QUESTIONS]}
    manifest["packet_sha"] = hashlib.sha1(json.dumps({k: manifest[k] for k in ("checked_sha1_16", "files", "questions")}, sort_keys=True).encode()).hexdigest()[:12]
    json.dump(manifest, open(os.path.join(out, "packet.json"), "w"), ensure_ascii=False, indent=1)
    tpl = {"schema": "fresh_review/1", "packet_sha": manifest["packet_sha"], "checked_sha1_16": vh,
           "author": {"agent": "<your agent name/id - must not be any maker below>", "role": "independent", "made_no_element": True},
           "sheets_seen": [], "answers": {q: None for q, _, _ in QUESTIONS}, "reasons": {q: "" for q, _, _ in QUESTIONS}, "findings": []}
    json.dump(tpl, open(os.path.join(out, "review.template.json"), "w"), ensure_ascii=False, indent=1)
    open(os.path.join(out, "look_request.md"), "w").write(look_request(root, manifest))
    print("packet %s: %d files, makers %d, packet_sha %s -> %s" % (vh, len(files), len(mk), manifest["packet_sha"], out))
    for r in rows: print("  %-17s %s  %s" % (r["id"], r["result"], r["evidence"][:200])); [print("      %-4s %s %s" % (i["severity"], i.get("tc", ""), i["problem"])) for i in r["items"]]
    return manifest


def look_request(root, m):
    q = "\n".join("- `%s` (%s): %s" % (k, cid, txt) for k, cid, txt in QUESTIONS)
    return """# Fresh-eye look request (c_fresh, FINAL) - for an INDEPENDENT agent

The conductor hands this file to an agent that made NO element of this edit (not the cutter, motion designer, subber,
colorist, sound, assembler, or the agent that ran the pipeline). The critic REFUSES a review whose author is a maker.
Makers of this project (made_by of every file): %s

Packet folder: `%s/%s` (FINAL sha1_16 %s, packet_sha %s). Look ONLY at the packet, not at element notes or specs.
1. Open every `contact_*.jpg` (1 frame per second, timecode on each tile), `first3.jpg` and every `seams/seam_*.jpg`
   (frame before / at / after each cut) with the Read tool. List every file you opened in `sheets_seen`.
2. Read `rules.md` (the brain's c_fresh checks) and `numbers.md` (genre numbers + measured density).
3. Copy `review.template.json` to `review.json` in the same folder and fill it:
   - `author.agent` = your own agent name/id, `author.role` = "independent". Never "maker", never a maker name above.
   - `answers`: one value per key (strings for boring/unclear: timecodes or "none"; true/false for the rest), `reasons`: one line each.
   - `findings`: [{"tc": "0:12.0-0:23.0", "what": "...", "check": "k_fresh_0"}] for everything a viewer would notice.
Questions:
%s
4. Do not fix anything. The conductor runs `fresh_packet.py verify <project> --merge`, then `eb-gfx-critics fresh.py`.
""" % (", ".join(m["makers"]) or "-", root, PK, m["checked_sha1_16"], m["packet_sha"], q)


def review_ok(root, review, packet=None):
    packet = packet or json.load(open(os.path.join(root, PK, "packet.json")))
    why = []
    bad, reason = author_is_maker(review.get("author") or review.get("made_by") or "", root)
    if bad: why.append("REFUSED: " + reason)
    if review.get("packet_sha") != packet.get("packet_sha"): why.append("review is for packet %s, current packet %s (re-look needed)" % (review.get("packet_sha"), packet.get("packet_sha")))
    video = os.path.join(root, "50_build/FINAL.mp4")
    if os.path.exists(video) and review.get("checked_sha1_16") != file_hash(video): why.append("review was made on another FINAL (sha %s, now %s)" % (review.get("checked_sha1_16"), file_hash(video)))
    miss = [q for q, _, _ in QUESTIONS if (review.get("answers") or {}).get(q) is None]
    if miss: why.append("unanswered: %s" % ", ".join(miss))
    need = {f for f in packet.get("files", []) if f.endswith(".jpg")}
    seen = set(review.get("sheets_seen") or [])
    if need - seen: why.append("%d packet images not listed as seen (e.g. %s)" % (len(need - seen), sorted(need - seen)[:3]))
    return (not why), why


def verify(root, merge=False, legacy=False):
    out = os.path.join(root, PK)
    if legacy:   # judge the existing fresh_look.json (fresh.py's looking-agent file) by the same author rule
        fl = json.load(open(os.path.join(root, "40_checks/fresh_look/fresh_look.json")))
        bad, reason = author_is_maker({"agent": fl.get("made_by", ""), "role": "independent" if "independent" in str(fl.get("made_by", "")).lower() and "maker" not in str(fl.get("made_by", "")).lower() else "?"}, root)
        print("fresh_look.json made_by %r -> %s" % (fl.get("made_by"), ("REFUSED: " + reason) if bad else "accepted"))
        return not bad
    rp = os.path.join(out, "review.json")
    if not os.path.exists(rp):
        v = {"ok": False, "why": ["no review.json yet - hand look_request.md to an independent agent"], "at": datetime.datetime.now().isoformat(timespec="seconds")}
    else:
        rv = json.load(open(rp)); ok, why = review_ok(root, rv)
        v = {"ok": ok, "why": why, "author": rv.get("author"), "at": datetime.datetime.now().isoformat(timespec="seconds")}
        if ok and merge:
            lp = os.path.join(root, "40_checks/fresh_look/fresh_look.json")
            fl = json.load(open(lp)) if os.path.exists(lp) else {"schema": "fresh-look/1"}
            fl.update(made_by="looking-agent %s (independent, verified by fresh_packet %s)" % (rv["author"]["agent"], rv["packet_sha"]),
                      answers=rv["answers"], reasons=rv["reasons"], findings=rv.get("findings", []), packet_sha=rv["packet_sha"], checked_sha1_16=rv["checked_sha1_16"])
            json.dump(fl, open(lp, "w"), ensure_ascii=False, indent=1); v["merged_into"] = "40_checks/fresh_look/fresh_look.json"
    v.update(schema="fresh_verdict/1", made_by="eb-screen-critics fresh_packet")
    json.dump(v, open(os.path.join(out, "verdict.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(v, ensure_ascii=False, indent=1)); return v["ok"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "verify", "density", "makers"]); ap.add_argument("project")
    ap.add_argument("--merge", action="store_true"); ap.add_argument("--legacy", action="store_true", help="verify the existing fresh_look.json author instead")
    a = ap.parse_args(); root = os.path.abspath(a.project)
    if a.cmd == "build": build(root)
    elif a.cmd == "verify": sys.exit(0 if verify(root, a.merge, a.legacy) else 2)
    elif a.cmd == "density":
        rows, det = density(root)
        for r in rows:
            print("%-17s %s  %s" % (r["id"], r["result"], r["evidence"]))
            for i in r["items"]: print("    %-4s %-12s %s" % (i["severity"], i.get("tc", ""), i["problem"]))
    else:
        for k, v in sorted(makers(root).items()): print("%-50s %d files (%s)" % (k, len(v), ", ".join(v[:3])))


if __name__ == "__main__":
    main()
