#!/usr/bin/env python3
"""c_oftv.py - critic c_oftv (HARD STOP "Контролер OFTV"): writes 40_checks/c_oftv__final.json in the CONTRACTS v2 format.

    c_oftv.py <project> [--final 50_build/FINAL.mp4] [--no-frames] [--refresh]

Wraps DUCK's oftv-check (~/oftv-checker, not modified; run through scripts/oftv_dump.py in its own venv) and adds what the
editor brain needs on top:
  k_oftv_0  1920x1080+ and 16:9 (+ duration >= 2:00, size, bitrate, letterbox from oftv-check). project.json "test_slice": true
            -> duration < 2:00 is a WARN "test slice", never on a real project.
  k_oftv_1  loudness and peaks - DECISION 2026-11-22: integrated -14 LUFS +-1 AND true peak <= -6.0 dBTP (master ceiling
            -6.5 dBTP from eb-sound); oftv-check's own sample-peak / overload-by-timecode / dips / channels FAILs also fail.
  k_oftv_2  file decodes without errors (eb-assembler's full decode scan in build.json when it is for THIS file, else own decode)
  k_oftv_3  no black frames (oftv-check blackdetect + the assembler scan)
  k_oftv_4  direct upload, not a link (no Drive/Docs/Dropbox/WeTransfer link in cover/meta.json or project.json)
  k_oftv_y0 flirt in captions within the OFTV line          - text scan + LOOKING AGENT (pending until answered)
  k_ref_53  OnlyFans call only in the final part, no "subscribe" animations mid-video - text/time scan + LOOKING AGENT (pending)
  k_ref_54  no editor captions "to be continued" / "coming up" / "see u next week" - scan of every editor text (gfx specs);
            the looking agent may still FAIL it.
Looking agent (never the maker, r146/r147): fills 40_checks/oftv_look/oftv_look.json (template written here; evidence:
sheet_##.jpg = 1 frame / 2 s with timecodes, texts.md = every on-screen text with timecodes). Re-run this script after.
Outputs: 40_checks/c_oftv__final.json, 40_checks/accept/oftv_check.json (+ oftv_check.txt), 40_checks/oftv_look/*.
Exit 0 PASS, 1 FAIL, 3 PENDING (waiting for the looking agent)."""
import argparse, glob, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eblib  # noqa: E402
from eblib import ebio  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OC_PY = os.path.expanduser("~/oftv-checker/venv/bin/python")
LUFS_TARGET, LUFS_TOL, TP_MAX = -14.0, 1.0, -6.0          # DECISION 2026-11-22 (orchestrator): ceiling -6.5 dBTP in eb-sound
LINK_RE = re.compile(r"(drive\.google|docs\.google|dropbox\.com|wetransfer|we\.tl/|mega\.nz|onedrive|1drv\.ms)", re.I)
OF_RE = re.compile(r"only\s*fans|\bonlyfans\b|subscribe|link in (?:my )?bio|\bclick\b|\btap (?:the|here)|\bfollow me\b", re.I)
OF_CASE_RE = re.compile(r"\bOF\b")                       # case-sensitive, editor texts only
EDITOR_RE = re.compile(r"to be continued|continued\b|next (?:episode|video|time|week|part)|coming (?:up|soon)|see (?:u|you|ya) (?:next|soon|in)|"
                       r"stay tuned|\bpart \d|далі буде|наступн|продовження", re.I)
EXPLICIT_RE = re.compile(r"\b(nude|naked|nudes|sex|sexy time|porn|pussy|dick|cock|cum|fuck|nsfw|xxx|boobs|tits)\b", re.I)
QUESTIONS = {
    "k_oftv_y0": "Read texts.md (every subtitle and graphic text) and look at the sheets: does any caption, graphic or "
                 "subtitle cross the OFTV line (explicit sexual wording, nudity references, anything you would not show on a "
                 "SFW platform)? Light flirt is allowed. ok=true means within the line.",
    "k_ref_53": "Look at every sheet: is OnlyFans (word, logo, link, @handle) or any 'subscribe / click / follow' call or "
                "animation visible ANYWHERE before the final part (final part starts at {final_from})? ok=true means no.",
    "k_ref_54": "Is there any editor caption like 'to be continued', 'next episode', 'coming up', 'see u next week', "
                "'part 2' anywhere (graphics, inserts, end card)? Her own spoken words in subtitles do not count. ok=true means none.",
}


# ---------------------------------------------------------------- helpers
def run(cmd, timeout=3600):
    x = subprocess.run(["nice", "-n", "10"] + cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return x.returncode, x.stdout, x.stderr


def fmt(t): return eblib.fmt_tc(t)


def oftv_dump(P, final, sha, refresh, frames):
    """oftv-check findings for THIS file (cached by sha1_16 of the final)."""
    out = P.path("40_checks/accept/oftv_check.json"); os.makedirs(os.path.dirname(out), exist_ok=True)
    if not refresh and os.path.exists(out):
        try:
            d = json.load(open(out, encoding="utf-8"))
            if d.get("final_sha1_16") == sha and (d.get("frames") or not frames): return d, "reused (final unchanged)"
        except Exception: pass
    if not os.path.exists(OC_PY): raise SystemExit("oftv-checker venv missing: %s" % OC_PY)
    cmd = [OC_PY, os.path.join(HERE, "oftv_dump.py"), final, out + ".tmp", "--frames-out", P.path("40_checks/accept/oftv_frames")]
    if not frames: cmd.append("--no-frames")
    rc, so, se = run(cmd)
    if not os.path.exists(out + ".tmp"): raise SystemExit("oftv-check did not produce a report (rc %s): %s" % (rc, (so + se)[-800:]))
    d = json.load(open(out + ".tmp", encoding="utf-8")); d["final_sha1_16"] = sha; d["frames"] = frames
    json.dump(d, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.remove(out + ".tmp")
    open(P.path("40_checks/accept/oftv_check.txt"), "w", encoding="utf-8").write(d.get("text_report", ""))
    return d, "ran oftv-check now"


def F(d, *names, status=None):
    return [f for f in d["findings"] if any(f["check"].startswith(n) for n in names) and (status is None or f["status"] in status)]


def item(atom, problem, sev="fail", tl=None, fix="", route="", rule=""):
    return {"atom": atom, "tl": tl, "problem": problem, "severity": sev, "fix": fix, "route": route, "rule": rule}


# ---------------------------------------------------------------- on-screen texts with timeline times
def screen_texts(P):
    """[(kind, id, tl_s, tl_e, text)] for every subtitle cue and graphic text."""
    out, fps = [], None
    tl = P.load("50_build/timeline.json", default={}) if P.exists("50_build/timeline.json") else {}
    fps = float(tl.get("fps") or 60)
    subs = P.load("30_elements/subs/subs.json", default={}) if P.exists("30_elements/subs/subs.json") else {}
    by = {q["id"]: q for q in subs.get("cues", [])}
    rj = P.load("30_elements/subs/render.json", default={}) if P.exists("30_elements/subs/render.json") else {}
    cues = rj.get("cues") if rj.get("frames") == tl.get("frames") else None
    if cues:
        for c in cues:
            q = by.get(c["id"]) or {}
            out.append(("sub", c["id"], c["f0"] / fps, c["f1"] / fps, " / ".join(q.get("lines") or [q.get("text", "")])))
    else:   # fallback: word times from the timeline
        for q in subs.get("cues", []):
            ws = [tl.get("words", {}).get(w) for w in q.get("w", []) if w in tl.get("words", {})]
            if ws: out.append(("sub", q["id"], min(w[0] for w in ws), max(w[1] for w in ws), " / ".join(q.get("lines") or [q.get("text", "")])))
    placed = (tl.get("layers") or {}).get("placed") or {}
    pl = {r["id"]: r for k in ("gfx_over", "gfx_behind", "inserts", "vfx") for r in placed.get(k, []) or []}
    for sp in sorted(glob.glob(P.path("30_elements/gfx/G*/spec.json")) + glob.glob(P.path("30_elements/vfx/V*/spec.json"))):
        s = json.load(open(sp, encoding="utf-8")); gid = s.get("id") or os.path.basename(os.path.dirname(sp))
        t = s.get("text")
        txt = " / ".join(str(v) for v in t.values() if v) if isinstance(t, dict) else (" / ".join(map(str, t)) if isinstance(t, list) else str(t or ""))
        r = pl.get(gid)
        out.append(("gfx" if "/gfx/" in sp else "vfx", gid, r["tl_s"] if r else None, r["tl_e"] if r else None, txt))
    for ip in sorted(glob.glob(P.path("30_elements/inserts/I*.json"))):
        s = json.load(open(ip, encoding="utf-8")); iid = s.get("id") or os.path.basename(ip)[:-5]; r = pl.get(iid)
        out.append(("insert", iid, r["tl_s"] if r else None, r["tl_e"] if r else None, str(s.get("text") or s.get("desc") or "")))
    return out


def final_part(P, dur):
    """Timeline start of the final part = first A clip of a story beat with role 'final'; fallback last 15 % of the video."""
    try:
        st = P.load("20_plan/story.json"); fb = {b["id"] for b in st.get("beats", []) if b.get("role") == "final"}
        edl = {c["id"]: c for c in P.load("20_plan/edl.json")["clips"]}
        tl = P.load("50_build/timeline.json") if P.exists("50_build/timeline.json") else P.timeline(write=False)
        xs = [c["tl_s"] for c in tl["clips"] if c.get("track", "A") == "A" and (edl.get(c["id"]) or {}).get("beat") in fb]
        if xs: return min(xs), "story beat role=final starts at %s" % fmt(min(xs))
    except (Exception, SystemExit) as e:
        return dur * 0.85, "no final beat found (%s) -> last 15 %%" % str(e)[:60]
    return dur * 0.85, "no final beat in story.json -> last 15 %"


# ---------------------------------------------------------------- looking agent
def look_files(P, final, sha, texts, final_from):
    d = P.path("40_checks/oftv_look"); sd = os.path.join(d, "sheets_" + sha); os.makedirs(sd, exist_ok=True)
    if not glob.glob(os.path.join(sd, "sheet_*.jpg")):   # one folder per final (sha): nothing is overwritten or deleted
        font = "/System/Library/Fonts/Supplemental/Arial.ttf"
        vf = ("fps=0.5,scale=480:-2,drawtext=fontfile=%s:text='%%{pts\\:hms}':x=8:y=8:fontsize=22:fontcolor=yellow:borderw=2,tile=6x5"
              % font)
        rc, so, se = run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-y", "-i", final, "-vf", vf, "-q:v", "4",
                          os.path.join(sd, "sheet_%02d.jpg")])
        if rc: print("WARN: look sheets not made: %s" % se[-300:])
    L = ["# On-screen texts of %s (sha %s)" % (os.path.basename(final), sha), "", "final part starts at %s" % fmt(final_from), "",
         "| kind | id | from | to | text |", "|---|---|---|---|---|"]
    for k, i, a, b, t in sorted(texts, key=lambda x: (x[2] is None, x[2] or 0)):
        L.append("| %s | %s | %s | %s | %s |" % (k, i, fmt(a), fmt(b), t.replace("|", "/")))
    open(os.path.join(d, "texts.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    lp = os.path.join(d, "oftv_look.json")
    cur = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else {}
    if cur.get("final_sha1_16") != sha:
        tpl = {"final_sha1_16": sha, "video": final, "answered_by": "", "evidence": sorted(os.path.relpath(x, d) for x in glob.glob(os.path.join(sd, "sheet_*.jpg"))) + ["texts.md"],
               "instructions": "LOOKING AGENT (not the maker of this video): open every sheets_<sha>/sheet_##.jpg listed in evidence and texts.md, answer each "
                               "question with ok true/false, one-line reason, timecodes of problems. Put your agent name in answered_by. "
                               "Then re-run c_oftv.py.",
               "questions": {k: v.replace("{final_from}", fmt(final_from)) for k, v in QUESTIONS.items()},
               "answers": {k: {"ok": None, "reason": "", "tl": []} for k in QUESTIONS}}
        if cur.get("answers"): tpl["previous"] = {"final_sha1_16": cur.get("final_sha1_16"), "answers": cur.get("answers"), "answered_by": cur.get("answered_by")}
        json.dump(tpl, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); cur = tpl
    ok_agent = bool(str(cur.get("answered_by", "")).strip()) and not re.search(r"c_oftv|eb-acceptance|(?<!not the )(?<!not a )\bmaker", str(cur.get("answered_by")), re.I)   # round 2: '(not the maker)' is fine
    return cur, ok_agent, os.path.relpath(lp, P.root)


def look_result(k, look, ok_agent, lrel):
    a = (look.get("answers") or {}).get(k) or {}
    if not ok_agent or a.get("ok") is None: return None, "looking agent has not answered %s in %s" % (k, lrel)
    return bool(a["ok"]), "looking agent %s: %s%s" % (look.get("answered_by"), a.get("reason") or "-", (" @ " + ", ".join(map(str, a.get("tl") or []))) if a.get("tl") else "")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project"); ap.add_argument("--final", default="50_build/FINAL.mp4")
    ap.add_argument("--no-frames", action="store_true", help="skip oftv-check's 30-frame contact sheet (the look sheets are still made)")
    ap.add_argument("--refresh", action="store_true", help="re-run oftv-check even if the final is unchanged")
    a = ap.parse_args()
    P = ebio.Project(a.project)
    final_rel = os.path.relpath(os.path.abspath(a.final), P.root) if os.path.isabs(a.final) else a.final
    final = P.path(final_rel)
    if not os.path.isfile(final): raise SystemExit("no final video at %s" % final_rel)
    pj = P.load("project.json", default={}) or {}
    test_slice = bool(pj.get("test_slice"))
    sha = eblib.sha1_16(final)
    d, how = oftv_dump(P, final, sha, a.refresh, not a.no_frames)
    meta, au = d.get("meta", {}), d.get("audio", {})
    dur = float(meta.get("duration") or 0)
    checks = []

    def add(kid, label, result, ev, items=None, pending=False, warn=False):
        k = {"id": kid, "label": label, "result": result, "evidence": ev, "items": items or []}
        if pending: k["pending"] = True
        if warn: k["warn"] = True
        checks.append(k)

    B = eblib.Brain(); LAB = dict(B.checks_of("c_oftv"))
    # k_oftv_0 ---------------------------------------------------- tech spec
    it, warn = [], False
    for f in F(d, "Роздільна здатність", "Орієнтація", "Розмір файлу", "Тривалість", "Бітрейт", "Чорні поля", "Контейнер", "Відеокодек", "Частота"):
        if f["status"] == "FAIL":
            if f["check"] == "Тривалість" and test_slice:
                it.append(item("final", "test slice: " + f["message"], "warn", rule="oftv rule 3 (relaxed: project.json test_slice)")); warn = True
            else: it.append(item("final", "%s: %s" % (f["check"], f["message"]), "fail", fix=f.get("fix") or "", route="eb-assembler" if f["check"] != "Тривалість" else "eb-story/eb-cutter", rule="oftv " + f.get("rule", "")))
        elif f["status"] == "WARN":
            it.append(item("final", "%s: %s" % (f["check"], f["message"]), "warn")); warn = True
    # r48: 4K out when shot in 4K; project.json draft_1080 (DUCK's decision) -> WARN instead of FAIL
    try:
        _src = P.load("10_analysis/sources.json")["files"]; _big = max(max(x["w"], x["h"]) for x in _src)
    except Exception: _big = 0
    if _big >= 3840 and int(meta.get("width") or 0) < 3840:
        if pj.get("draft_1080"): it.append(item("final", "r48 4K out if shot in 4K: 1080p draft by DUCK's decision", "warn", rule="r48 (relaxed: project.json draft_1080)")); warn = True
        else: it.append(item("final", "r48: shot in 4K but final is %sx%s" % (meta.get("width"), meta.get("height")), "fail", fix="assemble at 3840x2160", route="eb-assembler", rule="r48"))
    fails = [x for x in it if x["severity"] == "fail"]
    add("k_oftv_0", LAB.get("k_oftv_0", "res"), "FAIL" if fails else "PASS",
        "%sx%s, %s s, %s; oftv-check findings: %s%s" % (meta.get("width"), meta.get("height"), round(dur, 2), meta.get("vcodec") or meta.get("codec") or "",
                                                    "; ".join("%s=%s" % (f["check"], f["status"]) for f in F(d, "Роздільна здатність", "Орієнтація", "Тривалість", "Розмір файлу", "Бітрейт")),
                                                    " | TEST SLICE: duration minimum reported as WARN" if test_slice else ""), it, warn=warn and not fails)
    # k_oftv_1 ---------------------------------------------------- loudness + peaks
    it = []
    I, TP, SP = au.get("lufs_i"), au.get("true_peak"), au.get("max_volume")
    if I is None or TP is None: it.append(item("final", "loudness not measured (lufs %s, tp %s)" % (I, TP), "fail", route="eb-sound"))
    else:
        if abs(I - LUFS_TARGET) > LUFS_TOL: it.append(item("final", "integrated %.1f LUFS outside %.0f +-%.0f" % (I, LUFS_TARGET, LUFS_TOL), "fail", fix="re-master", route="eb-sound", rule="k_oftv_1"))
        if TP > TP_MAX: it.append(item("final", "true peak %.1f dBTP > %.1f (master ceiling -6.5 dBTP)" % (TP, TP_MAX), "fail", fix="master ceiling -6.5 dBTP", route="eb-sound", rule="k_oftv_1"))
    for f in F(d, "Піковий рівень", "Перегруз по таймкодах", "Критичні провали гучності", "Наявність аудіо", "Канали", status=("FAIL",)):
        it.append(item("final", "oftv-check %s: %s" % (f["check"], f["message"]), "fail", tl=(f.get("timecodes") or [None])[0], fix=f.get("fix") or "", route="eb-sound"))
    for f in F(d, "Просідання гучності", "Перегучені ділянки", "Довгі тихі ділянки", "Музика vs діалог", status=("WARN",)):
        it.append(item("final", "oftv-check %s: %s" % (f["check"], f["message"]), "warn"))
    fails = [x for x in it if x["severity"] == "fail"]
    add("k_oftv_1", LAB.get("k_oftv_1", "loud"), "FAIL" if fails else "PASS",
        "I %s LUFS (need %.0f +-%.0f), true peak %s dBTP (need <= %.1f), sample peak %s dB (oftv-check <= %s), LRA %s" % (I, LUFS_TARGET, LUFS_TOL, TP, TP_MAX, SP, d.get("rules", {}).get("PEAK_MAX"), au.get("lra")),
        it, warn=bool(it) and not fails)
    # k_oftv_2 ---------------------------------------------------- decodes cleanly
    bj = P.load("50_build/build.json", default={}) if P.exists("50_build/build.json") else {}
    sc = bj.get("scan") or {}
    tl_frames = (P.load("50_build/timeline.json", default={}) or {}).get("frames") if P.exists("50_build/timeline.json") else None
    if bj.get("file") == final_rel and bj.get("file_sha1_16") == sha and sc.get("scope", "full") == "full" and sc.get("frames_decoded") is not None:
        errs, nf, src = sc.get("decoder_errors") or [], sc.get("frames_decoded"), "eb-assembler full decode scan (build.json, same sha)"
        blk = sc.get("black_frames") or []
    else:
        rc, so, se = run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-i", final, "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-progress", "pipe:1", "-"])
        m = re.findall(r"^frame=(\d+)", so, re.M); nf = int(m[-1]) if m else None
        errs = [l for l in se.splitlines() if l.strip()][:20] + ([] if rc == 0 else ["ffmpeg exit %d" % rc]); blk = None
        src = "own full decode (build.json scan not for this file%s)" % (" / scoped" if sc.get("scope") == "scoped" else "")
    errs = errs + ["oftv-check: " + e for e in d.get("errors", []) if "аналіз" in e]
    it = [item("final", "decoder: " + e, "fail", route="eb-assembler") for e in errs[:10]]
    if tl_frames and nf is not None and nf != tl_frames: it.append(item("final", "decoded %s frames, timeline has %s" % (nf, tl_frames), "fail", route="eb-assembler"))
    add("k_oftv_2", LAB.get("k_oftv_2", "decode"), "FAIL" if it else "PASS", "%s: %s frames decoded (timeline %s), %d decoder errors" % (src, nf, tl_frames, len(errs)), it)
    # k_oftv_3 ---------------------------------------------------- black frames
    it = [item("final", "oftv-check %s: %s" % (f["check"], f["message"]), "fail", tl=(f.get("timecodes") or [None])[0], route="eb-assembler")
          for f in F(d, "Чорні кадри всередині", status=("FAIL",))]
    if blk: it.append(item("final", "assembler scan: black frames %s" % blk[:8], "fail", tl=round(blk[0] / float(bj.get("fps") or 60), 2), route="eb-assembler"))
    it += [item("final", "oftv-check %s: %s" % (f["check"], f["message"]), "warn") for f in F(d, "Чорні кадри на краях", status=("WARN",))]
    fails = [x for x in it if x["severity"] == "fail"]
    add("k_oftv_3", LAB.get("k_oftv_3", "black"), "FAIL" if fails else "PASS",
        "oftv-check blackdetect: %s; assembler scan black frames: %s" % ("; ".join("%s=%s" % (f["check"], f["status"]) for f in F(d, "Чорні кадри")) or "not run", "n/a" if blk is None else len(blk)),
        it, warn=bool(it) and not fails)
    # k_oftv_4 ---------------------------------------------------- direct upload
    hits = []
    for rel in ("30_elements/cover/meta.json", "project.json"):
        if P.exists(rel):
            for m in LINK_RE.finditer(open(P.path(rel), encoding="utf-8").read()): hits.append("%s: %s" % (rel, m.group(0)))
    add("k_oftv_4", LAB.get("k_oftv_4", "upload"), "FAIL" if hits else "PASS",
        "final is a local file (%s, %.1f MB) for direct upload; no cloud-share link in cover/meta.json or project.json%s" % (final_rel, os.path.getsize(final) / 1e6, (": " + "; ".join(hits)) if hits else ""),
        [item("meta", h, "fail", fix="direct upload only; remove the link", route="oftv-title-description") for h in hits])
    # texts + looking agent -------------------------------------------
    texts = screen_texts(P)
    ff, ff_why = final_part(P, dur)
    look, ok_agent, lrel = look_files(P, final, sha, texts, ff)
    ntxt = len(texts)
    # k_oftv_y0
    it = [item(i, "explicit wording in %s: «%s»" % (k, t[:60]), "fail", tl=s, route="eb-subber" if k == "sub" else "eb-motion", rule="k_oftv_y0")
          for k, i, s, e, t in texts if EXPLICIT_RE.search(t)]
    lv, lev = look_result("k_oftv_y0", look, ok_agent, lrel)
    if lv is False: it.append(item("final", lev, "fail", route="eb-subber/eb-motion"))
    add("k_oftv_y0", LAB.get("k_oftv_y0", "flirt"), "FAIL" if it else "PASS",
        "text scan of %d on-screen texts: %d explicit hits; %s" % (ntxt, len([x for x in it if 'explicit' in x['problem']]), lev), it, pending=(lv is None and not it))
    # k_ref_53
    it = []
    for k, i, s, e, t in texts:
        hit = OF_RE.search(t) or (k != "sub" and OF_CASE_RE.search(t))
        if hit and s is not None and s < ff - 0.05:
            it.append(item(i, "«%s» at %s, before the final part (%s)" % (hit.group(0), fmt(s), fmt(ff)), "fail", tl=s,
                           route="eb-cutter" if k == "sub" else "eb-motion", rule="k_ref_53"))
    lv, lev = look_result("k_ref_53", look, ok_agent, lrel)
    if lv is False: it.append(item("final", lev, "fail", route="eb-motion"))
    of_in_final = [i for k, i, s, e, t in texts if OF_RE.search(t) and s is not None and s >= ff - 0.05]
    add("k_ref_53", LAB.get("k_ref_53", "of"), "FAIL" if it else "PASS",
        "final part from %s (%s); OnlyFans/subscribe text in the final part: %s; before it: %d; %s" % (fmt(ff), ff_why, ", ".join(of_in_final) or "none", len([x for x in it if x["rule"] == "k_ref_53"]), lev),
        it, pending=(lv is None and not it))
    # k_ref_54
    ed = [(k, i, s, e, t) for k, i, s, e, t in texts if k != "sub"]
    it = [item(i, "editor caption «%s»" % EDITOR_RE.search(t).group(0), "fail", tl=s, route="eb-motion", rule="k_ref_54") for k, i, s, e, t in ed if EDITOR_RE.search(t)]
    it += [item(i, "her words «%s» (subtitle, not an editor caption - look)" % EDITOR_RE.search(t).group(0), "doubt", tl=s) for k, i, s, e, t in texts if k == "sub" and EDITOR_RE.search(t)]
    for x in it:
        if x["severity"] == "doubt": x["doubt"] = True
    lv, lev = look_result("k_ref_54", look, ok_agent, lrel)
    if lv is False: it.append(item("final", lev, "fail", route="eb-motion"))
    fails = [x for x in it if x["severity"] == "fail"]
    add("k_ref_54", LAB.get("k_ref_54", "editor"), "FAIL" if fails else "PASS",
        "scanned %d editor texts (graphics/vfx/inserts: %s): %d banned phrases; %s" % (len(ed), ", ".join(i for _, i, _, _, _ in ed) or "none", len([x for x in fails if x["rule"] == "k_ref_54"]), lev), it)
    extra = {"video": final, "checked_sha1_16": sha, "test_slice": test_slice, "coverage": {"scope": "full", "frames": tl_frames},
             "oftv_check": {"verdict": d.get("verdict"), "how": how, "report": "40_checks/accept/oftv_check.txt", "frames": (d.get("artifacts") or {}).get("sheet")},
             "look": lrel, "rule_peak": "I %.0f +-%.0f LUFS, TP <= %.1f dBTP (DECISION 2026-11-22; master ceiling -6.5 dBTP)" % (LUFS_TARGET, LUFS_TOL, TP_MAX)}
    v = P.check("c_oftv", "final", checks, piece="final", extra=extra)
    for k in checks:
        print("%-4s %-10s %s%s" % (k["result"] + ("*" if k.get("warn") else ""), k["id"], "PENDING " if k.get("pending") else "", k["evidence"][:160]))
        for x in k["items"][:5]: print("       - [%s] %s" % (x["severity"], x["problem"][:150]))
    print("c_oftv verdict: %s -> %s%s" % (v, ebio.check_rel("c_oftv", "final"), ("  (looking agent: fill %s, then re-run)" % lrel) if v == "PENDING" else ""))
    sys.exit({"PASS": 0, "FAIL": 1, "PENDING": 3}.get(v, 1))


if __name__ == "__main__":
    main()
