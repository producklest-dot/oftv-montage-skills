#!/usr/bin/env python3
"""Final acceptance gate (critic c_accept). Writes 40_checks/c_accept.json, 40_checks/acceptance.md,
40_checks/delivery_uk.md and (with --run-skills) 40_checks/accept/final_skills.json.

usage: accept.py <project> [--final 50_build/FINAL.mp4] [--run-skills] [--skip video-critic,colour] [--drop-folder <OFTV video folder>]
                 [--link URL] [--strong "..."] [--weak "..."] [--json]

Order: 1) hard stops c_child, c_sync, c_oftv  2) every other critic from brain.json  3) existing final skills
(oftv-check, oftv-sound check, oftv-color check, video-critic, oftv-drop-ready)  4) DUCK notes table  5) c_accept's own 8 checks.
A critic FAILS the gate if its file is missing, stale (target changed after the critic ran: mtime, or sha1 when the critic
stored "checked_sha1_16"), says FAIL, lacks a required check, or has PASS/NA without evidence.
Results accepted per check: PASS, WARN (= PASS + warn), FAIL, NA / N/A ("not applicable to this video" - needs a reason in
evidence, never blocks). A report with a `coverage` field ({"atoms": [...], "scope": "full|scoped"}) that covers fewer clips
than the project has for that piece is STALE (B35: a scoped re-run must merge, not replace). Hard stops need scope "full".
project.json "test_slice": true -> banner in acceptance.md; the OFTV 2:00 minimum is a WARN inside c_oftv (c_oftv.py).
--run-skills runs c_oftv.py (writes the hard stop c_oftv__final.json) BEFORE the critics are judged.
Exit 0 = READY, 1 = NOT READY, 2 = STOP (a hard stop failed)."""
import argparse, glob, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eblib  # noqa: E402
from eblib import ebio  # noqa: E402

PY = os.path.expanduser("~/Apps/_venvs/engine/bin/python")
SK = eblib.SKILLS
OC_PY, OC = os.path.expanduser("~/oftv-checker/venv/bin/python"), os.path.expanduser("~/oftv-checker/oftv-check.py")


# ---------------------------------------------------------------- critic files
def norm_result(r):
    """PASS | FAIL | NA | WARN (WARN counts as PASS); N/A, n/a, 'not applicable' -> NA. Anything else returned as is (= odd)."""
    x = str(r or "").strip().upper().replace(" ", "")
    if x in ("N/A", "NA", "NOTAPPLICABLE", "N.A."): return "NA"
    return x


PER_CLIP_DIR = {"voice": None, "color": ("color", "K"), "stab": ("stab", "T"), "look": ("look", "L"), "blur": None}


def expected_atoms(P, piece):
    """Clip numbers a full report on `piece` must cover: per-clip element files (K/T/L ###.json) or voice.json rows; edl/final
    critics -> every non-retired EDL clip. Returns (set of 'C###', source description) or (None, why) when unknown."""
    try: edl = [c["id"] for c in P.load("20_plan/edl.json").get("clips", []) if not c.get("retired")]
    except (Exception, SystemExit): edl = []
    if piece in ("color", "stab", "look"):
        sub, pre = PER_CLIP_DIR[piece]
        ids = {"C" + os.path.basename(f)[1:-5] for f in glob.glob(P.path("30_elements/%s/%s[0-9]*.json" % (sub, pre)))}
        return (ids & set(edl) if edl else ids), "%d %s files" % (len(ids), pre)
    if piece == "voice" and P.exists("30_elements/voice/voice.json"):
        ids = set((P.load("30_elements/voice/voice.json").get("clips") or {}).keys())
        return (ids & set(edl) if edl else ids), "voice.json rows"
    if piece in ("edl", "final") and edl: return set(edl), "EDL clips"
    return None, "no atom list for piece %s" % piece


# round 2 (2026-11-22): a test_slice project has no cover / title / drop date -> these are N/A with reason (never on a real project)
OK_STATES = ("PASS", "N/A")
TEST_SLICE_NA = {"c_cover": "N/A (test_slice): тестовий шматок не має обкладинки - на справжньому проєкті це жорстка перевірка"}


def coverage_problem(P, d, piece, hard_stop):
    """B35: report covering fewer atoms than exist -> 'STALE (partial)' text, else None."""
    cov = d.get("coverage")
    if not isinstance(cov, dict):
        return None
    if hard_stop and cov.get("scope", "full") != "full":
        return "звіт неповний (scope=%s): потрібен повний прогін на фіналі (assemble.py --final)" % cov.get("scope")
    atoms = cov.get("atoms")
    if atoms is None: return None
    want, src = expected_atoms(P, piece)
    if not want: return None
    got = {("C" + a[1:]) if a[:1] in "KTLC" and a[1:].isdigit() else a for a in atoms}
    miss = sorted(want - got)
    if miss:
        return "STALE (неповне покриття): звіт покриває %d з %d кліпів (%s), бракує %s - перезапустити критика на всіх або з --merge" % (
            len(want & got), len(want), src, " ".join(miss[:12]) + (" ..." if len(miss) > 12 else ""))
    return None


def judge_report(P, B, cid, rel, d, final_rel, r):
    """Problems of ONE report file (one critic on one piece) -> appended to r["problems"]."""
    r["test"] = r["test"] or bool(d.get("test")) or "TEST" in str(d.get("made_by", "")).upper()
    piece = d.get("piece") or ebio.piece_of(d.get("checked"))
    tag = "[%s] " % piece if r.get("multi") else ""
    # staleness: target changed after the critic ran
    tgt_rel = final_rel if piece == "final" else (eblib.CHECKED_TARGET.get(piece) or eblib.CHECKED_TARGET.get(d.get("checked")))
    t_c = eblib.iso_to_ts(d.get("at", "")) or os.path.getmtime(P.path(rel))
    if tgt_rel:
        tgt = P.path(tgt_rel); mt = eblib.newest_mtime(tgt)
        if mt is None: r["problems"].append(tag + "нема того, що перевіряли: %s" % tgt_rel)
        elif d.get("checked_sha1_16") and os.path.isfile(tgt):
            if eblib.sha1_16(tgt) != d["checked_sha1_16"]: r["problems"].append(tag + "застарів: %s змінився після перевірки (sha1)" % tgt_rel)
        elif mt > t_c + 1: r["problems"].append(tag + "застарів: %s новіший за звіт (%s)" % (tgt_rel, d.get("at")))
    else:
        r["problems"].append(tag + "невідомо, що перевіряли (checked=%r)" % d.get("checked"))
    cp = coverage_problem(P, d, piece, cid in eblib.HARD_STOPS)
    if cp: r["problems"].append(tag + cp); r["stale_partial"] = True
    if d.get("verdict") != "PASS":
        r["problems"].append(tag + ("чекає відповіді агента, що дивиться (PENDING)" if d.get("verdict") == "PENDING" else "вердикт %s" % d.get("verdict")))
    return piece


def _child_spans_used(P, d):
    try: clips = P.load("20_plan/edl.json").get("clips", [])
    except Exception as e: return ["EDL unreadable: %s" % e]
    bad = {x.get("f"): x.get("spans", []) for x in d.get("flagged_files", [])}
    hit = []
    for c in clips:
        if c.get("retired") or c.get("f") not in bad: continue
        s0, e0 = c.get("s"), c.get("e")
        if s0 is None or e0 is None: hit.append("%s %s (no bounds)" % (c.get("id"), c.get("f"))); continue
        for sp in bad[c["f"]]:
            if s0 < sp.get("e", 1e9) + 1 and e0 > sp.get("s", 0) - 1: hit.append("%s %s %.1f-%.1f vs %s" % (c.get("id"), c["f"], s0, e0, sp.get("cand"))); break
    return hit


def judge_critic(P, B, cid, final_rel):
    """CONTRACTS v2: one report per critic AND piece (40_checks/<critic>__<piece>.json; v1 <critic>.json still read).
    Every report found must be fresh and PASS; the required checks of the critic must appear across its reports; a critic
    whose brain pieces include `final` must have a report on the final."""
    rels = P.check_candidates(cid)
    r = {"critic": cid, "label": B.N[cid]["label"], "stop": cid in eblib.HARD_STOPS, "file": ", ".join(rels) or ebio.check_rel(cid, "final"),
         "problems": [], "test": False, "multi": len(rels) > 1, "pieces": []}
    if not rels:
        if cid in TEST_SLICE_NA and (P.load("project.json", default={}) or {}).get("test_slice"):
            r["state"] = "N/A"; r["na"] = ["%s: %s" % (cid, TEST_SLICE_NA[cid])]; r["problems"] = []; return r
        r["problems"].append("нема звіту критика"); r["state"] = "MISSING"; return r
    docs = []
    for rel in rels:
        try: d = P.load(rel)
        except Exception as e:
            r["problems"].append("звіт не читається (%s): %s" % (rel, e)); continue
        if cid == "c_child" and ebio.piece_of(d.get("checked")) == "shots" and d.get("verdict") != "PASS":
            # raw mode FAIL = the list of raw spans with a child (drop list), not a verdict on the video: the gate is
            # "no EDL clip uses a flagged span (+-1 s)" here, plus the mandatory final-mode report below.
            hit = _child_spans_used(P, d)
            if hit: r["problems"].append("[shots] EDL uses child spans: " + "; ".join(hit[:4]))
            else: r.setdefault("info", []).append("[shots] raw drop list (%d files) - no EDL clip uses a flagged span" % len(d.get("flagged_files", [])))
            continue
        if rel == "40_checks/%s.json" % cid and any(x != rel for x in rels):
            pc = ebio.piece_of(d.get("checked"))
            if any(ebio.piece_of(P.load(x).get("checked")) == pc for x in rels if x != rel): continue   # v1 file superseded by a v2 file
        d["_rel"] = rel
        r["pieces"].append(judge_report(P, B, cid, rel, d, final_rel, r)); docs.append(d)
    if not docs:
        r["state"] = "BROKEN"; return r
    last = max(docs, key=lambda d: d.get("at", ""))
    r["verdict_in_file"] = "PASS" if all(d.get("verdict") == "PASS" for d in docs) else "FAIL"
    # a report whose only FAIL-like reason is a NA check must not be blocked: ebio stores NA as is, verdict stays PASS
    r["at"] = last.get("at"); r["checked"] = ", ".join(sorted(set(r["pieces"])))
    if "final" in B.pieces_of(cid) and cid in eblib.HARD_STOPS and "final" not in r["pieces"]:
        r["problems"].append("нема звіту на фінал (%s)" % ebio.check_rel(cid, "final"))
    allk = [k for d in docs for k in d.get("checks", [])]
    got = {}; got_lab = {}
    for k in allk:   # a check FAILED in any report stays failed
        if k.get("id") not in got or k.get("result") == "FAIL": got[k.get("id")] = k
        if k.get("label") not in got_lab or k.get("result") == "FAIL": got_lab[k.get("label")] = k
    r["missing_checks"] = []; r["na"] = []; r["warn"] = []
    files = ", ".join(sorted(set(d.get("_rel", "") for d in docs if d.get("_rel"))))
    for kid, lab in B.checks_of(cid):
        k = got.get(kid) or got_lab.get(lab)
        if not k:
            r["missing_checks"].append(kid)
            r["problems"].append("критик %s не видає перевірку %s «%s» (у звітах %s її нема; власник: скіл %s)" % (cid, kid, lab[:60], files or "-", eblib.critic_skill_hint(cid)))
            continue
        ev = str(k.get("evidence", "")).strip(); res = norm_result(k.get("result"))
        if res == "FAIL": r["problems"].append("FAIL %s «%s»: %s" % (kid, lab, ev[:80]))
        elif res == "NA":
            if not ev: r["problems"].append("N/A без причини: %s «%s» (N/A = не стосується цього відео, причина обов'язкова)" % (kid, lab))
            else: r["na"].append("%s: %s" % (kid, ev[:80]))
        elif res in ("PASS", "WARN"):
            if not ev: r["problems"].append("%s без доказу: %s «%s»" % (res, kid, lab))
            elif res == "WARN" or k.get("warn"): r["warn"].append("%s: %s" % (kid, ev[:80]))
        else: r["problems"].append("дивний результат %r у %s (дозволено PASS/WARN/FAIL/NA)" % (k.get("result"), kid))
        if k.get("pending") and res != "FAIL": r["problems"].append("%s «%s»: агент, що дивиться, ще не відповів" % (kid, lab))
    r["doubts"] = [dict(i, critic=cid, check=k.get("id")) for k in allk for i in k.get("items", []) if i.get("doubt")]
    only_missing = r["problems"] and all(p.startswith("критик %s не видає" % cid) for p in r["problems"])
    r["state"] = "PASS" if not r["problems"] else ("STALE" if r.get("stale_partial") else ("NO-EMITTER" if only_missing else "FAIL"))
    return r


# ---------------------------------------------------------------- existing final skills
def run(cmd, timeout=1800):
    try:
        x = subprocess.run(["nice", "-n", "10"] + cmd, capture_output=True, text=True, timeout=timeout)
        return x.returncode, x.stdout, x.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def final_skills(P, final, skip, drop_folder):
    out, d = [], P.path("40_checks/accept"); os.makedirs(d, exist_ok=True)
    def add(name, verdict, detail, ev=""): out.append({"skill": name, "verdict": verdict, "detail": detail[:300], "evidence": ev})
    coftv = P.load(ebio.check_rel("c_oftv", "final"), default=None) if P.exists(ebio.check_rel("c_oftv", "final")) else None
    if "oftv-check" not in skip:
        # B32: oftv-check runs inside c_oftv.py (main() calls it before judging) with the project rules (peak -6.0 dBTP,
        # test_slice duration WARN); here only its verdict is listed.
        if coftv:
            add("oftv-check (c_oftv)", coftv.get("verdict", "?"), "; ".join("%s=%s%s" % (k["id"], k["result"], "(pending)" if k.get("pending") else "") for k in coftv.get("checks", [])),
                "40_checks/c_oftv__final.json, 40_checks/accept/oftv_check.txt")
        else: add("oftv-check (c_oftv)", "NOT RUN", "c_oftv.py did not write 40_checks/c_oftv__final.json")
    if "sound" not in skip:
        rc, so, se = run([PY, SK + "/oftv-sound/scripts/sound_check.py", final])
        try:
            j = json.loads(so); open(os.path.join(d, "sound_check.json"), "w").write(so)
            add("oftv-sound check", j["verdict"], "I %s LUFS, TP %s dBTP, LRA %s; %s" % (j["I"], j["TP"], j["LRA"], "; ".join(j["fails"]) or "ok"), "40_checks/accept/sound_check.json")
        except Exception: add("oftv-sound check", "ERROR", (so + se)[-200:])
    if "colour" not in skip:
        rc, so, se = run([PY, SK + "/oftv-color/scripts/color_check.py", final, "--max", "16", "--json", os.path.join(d, "color_check.json")])
        last = so.strip().splitlines()[-1] if so.strip() else se[-200:]
        add("oftv-color check", "PASS" if last.startswith("PASS") else ("FAIL" if last.startswith("FAIL") else "ERROR"), last, "40_checks/accept/color_check.json")
    if "video-critic" not in skip:
        vc = os.path.join(d, "video_critic")
        rc, so, se = run([PY, SK + "/video-critic/scripts/critic.py", final, "--out", vc], timeout=3600)
        try:
            j = json.load(open(os.path.join(vc, "report.json")))
            af = list(j["auto_fails"])
            if coftv and coftv.get("verdict") == "PASS":   # video-critic re-runs plain oftv-check (2:00 min, sample peak): c_oftv judged it already
                af = [x for x in af if "oftv" not in x.lower()]
            add("video-critic (auto part)", "PASS" if not af else "FAIL", "; ".join(af) or ("автоматичні гейти пройдені" + (" (oftv-check частина - див. c_oftv)" if len(af) != len(j["auto_fails"]) else "") + "; огляд кадрів свіжим оком - окремо (c_fresh)"),
                "40_checks/accept/video_critic/report.md")
        except Exception: add("video-critic (auto part)", "ERROR", (so + se)[-200:])
    if "drop" not in skip:
        if (P.load("project.json", default={}) or {}).get("test_slice"):
            add("oftv-drop-ready", "N/A", "test_slice: нема обкладинки/назви/дати дропу для тесту - на справжньому проєкті жорстко")
        elif drop_folder:
            rc, so, se = run([PY, SK + "/oftv-drop-ready/scripts/drop_ready.py", drop_folder] + (["--fast"] if "colour" in skip else []))
            add("oftv-drop-ready", "PASS" if rc == 0 else "FAIL", " | ".join(l for l in so.splitlines() if l.startswith("- [ ]"))[:300] or "READY", os.path.join(drop_folder, "_drop_check.md"))
        else: add("oftv-drop-ready", "NOT RUN", "нема папки здачі OFTV (--drop-folder): обкладинка/назва/дата перевіряються там")
    for s in skip: add(s, "SKIPPED", "пропущено прапорцем --skip")
    P.save("40_checks/accept/final_skills.json", {"final": final, "at": eblib.now(), "skills": out}, schema="final_skills/1", made_by="eb-acceptance")
    return out


# ---------------------------------------------------------------- c_accept own checks
def own_checks(P, B, notes, final_rel, link, kit, doubts_written):
    K = dict(B.checks_of("c_accept")); ck = []
    def add(kid, ok, ev, items=None):
        ck.append({"id": kid, "label": K.get(kid, kid), "result": "PASS" if ok else "FAIL", "evidence": ev, "items": items or []})
    closed = [n for n in notes if n["status"] in ("fixed", "removed")]
    add("k_accept_0", True if notes is not None else False, "%d правок DUCK = %d рядків у таблиці (40_checks/acceptance.md)" % (len(notes), len(notes)))
    no_ev = [n["id"] for n in notes if n["status"] == "fixed" and not (n.get("compare") and P.exists(n["compare"]))]
    add("k_accept_1", not no_ev, "рядків без кадру-доказу: %d" % len(no_ev) + (" (%s)" % " ".join(no_ev) if no_ev else ""))
    opn = [n for n in notes if n["status"] not in ("fixed", "removed")]
    add("k_accept_2", not opn, "відкритих: %d з %d" % (len(opn), len(notes)), [{"atom": n["id"], "tl": n["tl"], "problem": n["status"]} for n in opn][:60])
    finals = sorted(glob.glob(P.path("50_build/FINAL*.mp4")))
    fd = (P.load("project.json", default={}) or {}).get("final_dir")
    fd_mp4 = [f for f in glob.glob(os.path.join(fd, "*.mp4")) if "preview" not in f.lower() and not os.path.basename(f).startswith("._")] if fd and os.path.isdir(fd) else []
    add("k_accept_3", len(finals) == 1 and len(fd_mp4) <= 1, "50_build: %d FINAL*.mp4; папка здачі %s: %d mp4" % (len(finals), fd or "-", len(fd_mp4)))
    no_ba = [n["id"] for n in notes if n["status"] != "removed" and not n.get("compare")]
    add("k_accept_y0", not no_ba, "без кадру «до і після»: %d" % len(no_ba) + (" (%s)" % " ".join(no_ba[:15]) if no_ba else ""))
    no_sw = [n["id"] for n in notes if n["status"] != "removed" and not (n.get("sweep") and all(s["done"] for s in n["sweep"]))]
    add("k_accept_y1", not no_sw, "не перевірено по всьому відео: %d (notes.py sweep)" % len(no_sw))
    no_nc = [n["id"] for n in notes if not (n.get("new_check") and n["new_check"] in B.N)]
    add("k_accept_y2", not no_nc, "правок без перевірки в мозку: %d (eb-librarian)" % len(no_nc))
    miss = [x for x, ok in [("посилання", bool(link)), ("звіт", True), ("обкладинка", kit["cover"]), ("назва<=40", kit["title_ok"]), ("опис<=600", kit["desc_ok"]), ("сумнівні місця", doubts_written)] if not ok]
    add("k_accept_y3", not miss, "бракує: " + ", ".join(miss) if miss else "посилання, звіт, обкладинка, назва, опис, сумнівні місця - є")
    return ck


def cover_kit(P):
    covers = [os.path.basename(p) for p in glob.glob(P.path("30_elements/cover/cover_*.jpg"))]
    meta = P.load("30_elements/cover/meta.json", default={}) if P.exists("30_elements/cover/meta.json") else {}
    t, d = meta.get("title") or "", meta.get("description") or ""
    return {"cover": bool(covers), "covers": covers, "title": t, "desc_len": len(d), "title_ok": 0 < len(t) <= 40, "desc_ok": 0 < len(d) <= 600}


# ---------------------------------------------------------------- report
def write_reports(P, B, crit, skills, notes, ck, kit, a, verdict, stop, doubts, test_data):
    L = []
    w = L.append
    w("# Приймання - %s / %s  (мозок v%s, %s)" % (P.load("project.json", default={}).get("model", "?"), P.load("project.json", default={}).get("slug", "?"), B.version, eblib.now()))
    if test_data: w("\n> **ТЕСТОВІ ДАНІ**: частина звітів критиків має позначку test/TEST. Це не справжнє приймання.")
    if (P.load("project.json", default={}) or {}).get("test_slice"): w("\n> **ТЕСТОВИЙ ШМАТОК** (project.json test_slice): мінімум 2:00 OFTV - лише попередження. Не справжня здача.")
    w("\n**Вердикт: %s**" % verdict)
    w("\n## 1. Стоп-крани")
    for r in crit:
        if r["stop"]: w("- %s %s [%s]%s" % ("PASS" if r["state"] in OK_STATES else "**FAIL**", r["label"], r["critic"], ": " + "; ".join(r["problems"][:4]) if r["problems"] else ""))
    w("\n## 2. Критики (%d)" % sum(1 for r in crit if not r["stop"]))
    w("| критик | стан | що не так |\n|---|---|---|")
    for r in crit:
        if not r["stop"]: w("| %s [%s]%s | %s | %s |" % (r["label"], r["critic"], " (test)" if r["test"] else "", r["state"], "; ".join(r["problems"][:3]).replace("|", "/") or "-"))
    me = [(r["critic"], r.get("missing_checks")) for r in crit if r.get("missing_checks")]
    if me:
        w("\n### Перевірки, яких не видає жоден звіт (власник - скіл критика)")
        for c, ks in me: w("- %s (%s): %s" % (c, eblib.critic_skill_hint(c), " ".join(ks)))
    na = [(r["critic"], x) for r in crit for x in r.get("na", [])]
    if na:
        w("\n### N/A (не стосується цього відео; не блокує)")
        for c, x in na: w("- %s %s" % (c, x))
    w("\n## 3. Готові фінальні скіли")
    if skills: w("| скіл | вердикт | деталі |\n|---|---|---|")
    for s in skills: w("| %s | %s | %s |" % (s["skill"], s["verdict"], s["detail"].replace("|", "/")))
    if not skills: w("- не запускались (без --run-skills)")
    w("\n## 4. Правки DUCK (%d)" % len(notes))
    w("| # | таймкод | правка | власник | перевірка | спроби (r125) | що зроблено | до / після | статус |\n|---|---|---|---|---|---|---|---|---|")
    for n in notes:
        att = "; ".join("%d:%s=%s" % (x["n"], x["method"][:20], x["result"]) for x in n.get("attempts", [])) or "-"
        ba = "[порівняння](%s)" % os.path.relpath(P.path(n["compare"]), P.path("40_checks")) if n.get("compare") else "-"
        txt = re.sub(r"\s*\[уточнення.*$", "", n["text"])[:70].replace("|", "/")
        w("| %s | %s | %s | %s | %s%s | %s | %s | %s | %s |" % (n["id"], eblib.fmt_tc(n["tl"]), txt, n.get("owner") or "?", n.get("check") or "?",
                                                         " (+%s)" % ",".join(n["also"]) if n.get("also") else "", att, (n.get("did") or "-")[:50], ba, n["status"]))
    w("\n## 5. Приймальник [c_accept]")
    for k in ck: w("- %s %s: %s" % (k["result"], k["label"], k["evidence"]))
    w("\n## 6. Сумнівні місця")
    w("\n".join("- %s %s (%s)" % (eblib.fmt_tc(x.get("tl")), x.get("problem", ""), x.get("critic")) for x in doubts) or "- нема")
    open(P.path("40_checks/acceptance.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

    # delivery message for DUCK: short, link first
    removed = [n for n in notes if n["status"] == "removed"]
    passed = [r for r in crit if r["state"] in OK_STATES]; failed = [r for r in crit if r["state"] not in OK_STATES]
    strong = a.strong or ("усі %d критиків пройшли" % len(crit) if not failed else "пройшли %d з %d критиків" % (len(passed), len(crit)))
    weak = a.weak or (("не пройшли: " + ", ".join(r["label"] for r in failed[:4]) + (" і ще %d" % (len(failed) - 4) if len(failed) > 4 else "")) if failed else "слабких місць критики не знайшли")
    M = [a.link or "Посилання: ще не залито на Drive"]
    if test_data: M.append("ТЕСТ, не справжня здача.")
    if verdict != "READY": M.append("Не готово: %s." % ("стоп-кран" if stop else "див. нижче"))
    M.append("Сильне: %s." % strong)
    M.append("Слабке: %s." % weak)
    M.append("Прибрано: %s." % ("; ".join("%s %s (%s)" % (n["id"], re.sub(r"\s*\[уточнення.*$", "", n["text"])[:40], n.get("removed_why", "3 спроби")) for n in removed[:3]) or "нічого"))
    M.append("Обкладинка: %s · Назва: %s · Опис: %s." % ("є" if kit["cover"] else "нема", ("«%s» (%d/40)" % (kit["title"], len(kit["title"]))) if kit["title"] else "нема",
                                                    "%d/600" % kit["desc_len"] if kit["desc_len"] else "нема"))
    M.append("Сумнівні місця: %s." % (", ".join("%s %s" % (eblib.fmt_tc(x.get("tl")), x.get("problem", "")[:30]) for x in doubts[:6]) or "нема"))
    open(P.path("40_checks/delivery_uk.md"), "w", encoding="utf-8").write("\n".join(M) + "\n")
    return "\n".join(M)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project"); ap.add_argument("--final", default="50_build/FINAL.mp4"); ap.add_argument("--run-skills", action="store_true")
    ap.add_argument("--skip", default=""); ap.add_argument("--drop-folder"); ap.add_argument("--link"); ap.add_argument("--strong"); ap.add_argument("--weak")
    a = ap.parse_args()
    P, B = ebio.Project(a.project), eblib.Brain()
    final_rel = os.path.relpath(os.path.abspath(a.final), P.root) if os.path.isabs(a.final) else a.final
    pj = P.load("project.json", default={}) or {}
    if not a.drop_folder and pj.get("drop_dir"): a.drop_folder = pj["drop_dir"]
    if a.run_skills and P.exists(final_rel) and "oftv-check" not in a.skip.split(","):
        rc, so, se = run([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "c_oftv.py"), P.root, "--final", final_rel], timeout=3600)
        print("c_oftv.py (rc %d): %s" % (rc, (so.strip().splitlines() or [se.strip()[-200:]])[-1]))
    crit = [judge_critic(P, B, c, final_rel) for c in B.critics()]
    stop = [r for r in crit if r["stop"] and r["state"] not in OK_STATES]
    for r in crit:
        if r["stop"]: print("%-5s STOP %-9s %s" % (r["state"], r["critic"], "; ".join(r["problems"][:3])))
    for r in crit:
        if not r["stop"] and r["state"] not in OK_STATES: print("%-10s %-10s %s" % (r["state"], r["critic"], "; ".join(r["problems"][:2])[:220]))
    me = ["%s(%s): %s" % (r["critic"], eblib.critic_skill_hint(r["critic"]), " ".join(r["missing_checks"])) for r in crit if r.get("missing_checks")]
    if me: print("checks no report emits -> " + " | ".join(me))
    if stop: print("HARD STOP failed -> nothing else matters until it passes (skills still listed for the record)")
    skills = []
    if a.run_skills:
        if not P.exists(final_rel): print("no final video at %s - final skills not run" % final_rel)
        else: skills = final_skills(P, P.path(final_rel), [s for s in a.skip.split(",") if s], a.drop_folder)
    elif P.exists("40_checks/accept/final_skills.json") and P.exists(final_rel):
        fs = P.load("40_checks/accept/final_skills.json")  # reuse only if run on the current final
        if os.path.getmtime(P.path("40_checks/accept/final_skills.json")) >= os.path.getmtime(P.path(final_rel)):
            skills = fs["skills"]; print("final skills: reusing results of %s (final unchanged since)" % fs["at"])
        else: print("final skills: old results are STALE (final changed) - rerun with --run-skills")
    notes = P.load("40_checks/duck_notes.json", default=[]) if P.exists("40_checks/duck_notes.json") else []
    kit = cover_kit(P)
    doubts = [x for r in crit for x in r.get("doubts", [])] + \
             [{"tl": n["tl"], "problem": "правка %s без уточнення" % n["id"], "critic": "c_accept"} for n in notes if n["status"] == "needs_clarification" and n["tl"] is not None]
    ck = own_checks(P, B, notes, final_rel, a.link, kit, True)
    test_data = any(r["test"] for r in crit)
    bad_skills = [s for s in skills if s["verdict"] in ("FAIL", "ERROR")]
    verdict = "STOP" if stop else ("READY" if all(r["state"] in OK_STATES for r in crit) and not bad_skills and all(k["result"] == "PASS" for k in ck) and not test_data else "NOT READY")
    P.check("c_accept", "final", ck)  # writes 40_checks/c_accept.json (ebio turns PASS-without-evidence into FAIL)
    msg = write_reports(P, B, crit, skills, notes, ck, kit, a, verdict, stop, doubts, test_data)
    nf = sum(1 for r in crit if r["state"] not in OK_STATES)
    print("critics: %d, not passing: %d | final skills: %s | notes: %d (open %d) | c_accept checks failing: %d"
          % (len(crit), nf, ", ".join("%s=%s" % (s["skill"], s["verdict"]) for s in skills) or "not run", len(notes),
             sum(1 for n in notes if n["status"] not in ("fixed", "removed")), sum(1 for k in ck if k["result"] != "PASS")))
    print("VERDICT:", verdict, "->", P.path("40_checks/acceptance.md"))
    print("--- delivery_uk.md ---\n" + msg)
    sys.exit(0 if verdict == "READY" else (2 if stop else 1))


if __name__ == "__main__":
    main()
