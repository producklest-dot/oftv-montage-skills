#!/usr/bin/env python3
"""ref_status.py [--category <cat>] [--brief] [--days 7]  - what is done in the reference pipeline, what is missing.

Scans /Volumes/CLAUDE/3_Work/downloads/references/<category>/<id>/ (made by ~/Editor/tools/ref_analyze.py) and
~/Editor/references/{cards,synthesis}/. Per video: video.mp4, meta.json, stats.json, sheets (intro/body), card, stale .lock.
Also: ids from DUCK's list / batch lists never downloaded, cards without a download, stray folders (bad URL parsing),
synthesis older than the newest card, trend freshness per category (weekly refresh rule, t_trends / r79).
--genre <g_travel|...>  only the categories holding that genre's best_refs (synthesis/genres.json) - use before a video
--brief  prints a ready-to-paste agent brief for every video that has stats+sheets but no card (groups of 4).
Read-only. stdlib only.
"""
import glob, html, json, os, re, sys, time

DL = "/Volumes/CLAUDE/3_Work/downloads/references"
REF = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/references"
CARDS, SYN = os.path.join(REF, "cards"), os.path.join(REF, "synthesis")
SYN_FILES = ["dials.json", "rules.json", "genres.json", "recipes.json"]
CAT_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def listed_ids():
    """(category, id) pairs DUCK / the batch lists asked for."""
    want = set()
    p = os.path.join(REF, "duck_oftv_references.md")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            m = re.match(r"^([a-z][a-z-]+):\s+(.+)$", line.strip())
            if m and "/" not in m.group(2):
                for i in m.group(2).split(): want.add((m.group(1), i))
    for f in glob.glob(os.path.join(DL, "*.txt")):
        for line in open(f, encoding="utf-8"):
            parts = line.split()
            if len(parts) == 2:
                vid = re.sub(r"[^A-Za-z0-9_-]", "", parts[1].rstrip("/").split("/")[-1].split("=")[-1])
                want.add((parts[0], vid))
    return want


def scan(only=None):
    rows, stray = [], []
    for cat in sorted(os.listdir(DL)):
        d = os.path.join(DL, cat)
        if not os.path.isdir(d): continue
        if not CAT_RE.match(cat): stray.append(d); continue
        if only and cat != only: continue
        for vid in sorted(os.listdir(d)):
            v = os.path.join(d, vid)
            if not os.path.isdir(v) or vid.startswith("."): continue
            sh = os.path.join(v, "sheets")
            sheets = sorted(os.listdir(sh)) if os.path.isdir(sh) else []
            card = os.path.join(CARDS, "%s_%s.md" % (cat, vid))
            r = {"cat": cat, "id": vid, "video": os.path.exists(os.path.join(v, "video.mp4")),
                 "meta": os.path.exists(os.path.join(v, "meta.json")), "stats": os.path.exists(os.path.join(v, "stats.json")),
                 "intro": sum(1 for s in sheets if s.startswith("intro_")), "body": sum(1 for s in sheets if s.startswith("body_")),
                 "card": os.path.exists(card), "lock": os.path.isdir(os.path.join(v, ".lock")), "title": "", "dur": None,
                 "cpm": None, "measured": os.path.getmtime(os.path.join(v, "stats.json")) if os.path.exists(os.path.join(v, "stats.json")) else None}
            if r["meta"]:
                m = json.load(open(os.path.join(v, "meta.json"), encoding="utf-8"))
                r["title"], r["dur"] = html.unescape(m.get("title") or "")[:44], m.get("duration")
            if r["stats"]:
                r["cpm"] = json.load(open(os.path.join(v, "stats.json")))["stats"].get("cuts_per_min")
            if r["stats"] and r["intro"] and r["body"] and r["card"]: r["state"] = "COMPLETE"
            elif r["stats"] and r["intro"] and r["body"]: r["state"] = "NEEDS CARD"
            elif r["stats"]: r["state"] = "NEEDS SHEETS"
            elif r["lock"]: r["state"] = "FAILED (stale .lock, no stats)"
            else: r["state"] = "NOT MEASURED"
            rows.append(r)
    return rows, stray


def main():
    a = sys.argv[1:]
    only = a[a.index("--category") + 1] if "--category" in a else None
    days = float(a[a.index("--days") + 1]) if "--days" in a else 7.0
    rows, stray = scan(only)
    if "--genre" in a:
        key = a[a.index("--genre") + 1]
        try: G = {g.get("key"): g for g in json.load(open(os.path.join(SYN, "genres.json"), encoding="utf-8"))["genres"]}
        except Exception: G = {}
        best = [str(b).split()[0] for b in (G.get(key) or {}).get("best_refs", [])]
        cats = {r["cat"] for r in rows if r["id"] in best or "%s_%s" % (r["cat"], r["id"]) in best}
        print("genre %s: best_refs %s -> categories %s" % (key, " ".join(best) or "none (genre not in genres.json)", " ".join(sorted(cats)) or "-"))
        rows = [r for r in rows if r["cat"] in cats]
    print("# REFERENCES STATUS  %s   (%s)" % (DL, time.strftime("%Y-%m-%d %H:%M")))
    print("%-24s %-12s %-5s %-5s %-6s %-4s %-6s %-5s %s" % ("category", "id", "video", "stats", "sheets", "card", "cuts/m", "min", "state / title"))
    for r in rows:
        print("%-24s %-12s %-5s %-5s %2d+%-3d %-4s %-6s %-5s %s  %s" % (
            r["cat"], r["id"], "y" if r["video"] else "-", "y" if r["stats"] else "-", r["intro"], r["body"],
            "y" if r["card"] else "-", r["cpm"] if r["cpm"] is not None else "-",
            "%.1f" % (r["dur"] / 60) if r["dur"] else "-", r["state"], r["title"]))
    from collections import Counter
    c = Counter(r["state"] for r in rows)
    print("\nTOTAL %d videos: %s" % (len(rows), ", ".join("%s %d" % kv for kv in sorted(c.items()))))

    have = {(r["cat"], r["id"]) for r in rows}
    if not only and "--genre" not in a:
        missing = sorted(listed_ids() - have)
        print("\nLISTED BUT NEVER DOWNLOADED (%d): %s" % (len(missing), " ".join("%s/%s" % m for m in missing) or "none"))
        cards = {os.path.basename(f)[:-3] for f in glob.glob(os.path.join(CARDS, "*.md"))}
        orphan = sorted(x for x in cards if tuple(x.rsplit("_", 1)) not in have and tuple(x.split("_", 1)) not in have)
        print("CARDS WITHOUT A DOWNLOAD (%d): %s" % (len(orphan), " ".join(orphan) or "none"))
        print("STRAY FOLDERS (bad URL parsing, not a category; leave for DUCK to approve deletion): %s" % (" ".join(stray) or "none"))
        stale = [r for r in rows if r["lock"] and not r["stats"]]
        if stale: print("RETRY: %s  -> a failed run left .lock; ref_analyze.py skips locked ids, so the .lock dir must go first (ask DUCK)." % " ".join("%s/%s" % (r["cat"], r["id"]) for r in stale))

        print("\n## SYNTHESIS  %s" % SYN)
        newest_card = max([os.path.getmtime(f) for f in glob.glob(os.path.join(CARDS, "*.md"))] or [0])
        for f in SYN_FILES:
            p = os.path.join(SYN, f)
            if not os.path.exists(p): print("- %-13s MISSING" % f); continue
            try: json.load(open(p, encoding="utf-8")); ok = "valid json"
            except Exception as e: ok = "BROKEN json: %s" % str(e)[:50]
            note = "  older than newest card -> re-synthesise" if os.path.getmtime(p) < newest_card else ""
            print("- %-13s %s, %s%s" % (f, time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(p))), ok, note))

    print("\n## TREND FRESHNESS (rule: weekly refresh + fresh examples before each video; t_trends, r79)")
    by = {}
    for r in rows:
        if r["measured"]: by[r["cat"]] = max(by.get(r["cat"], 0), r["measured"])
    for cat, t in sorted(by.items()):
        age = (time.time() - t) / 86400
        print("- %-24s newest measured %4.1f days ago%s" % (cat, age, "  -> REFRESH DUE" if age > days else ""))

    if "--brief" in a:
        todo = [r for r in rows if r["state"] == "NEEDS CARD"]
        print("\n## AGENT BRIEFS for %d videos without a card (paste one block per Agent call)" % len(todo))
        for i in range(0, len(todo), 4):
            grp = todo[i:i + 4]
            print("\n---\nRead /Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/references/AGENT_BRIEF.md and follow it exactly.")
            print("Your videos: " + ", ".join("%s/%s (%.0f min)" % (r["cat"], r["id"], (r["dur"] or 0) / 60) for r in grp))
            print("Write only their cards. You cannot hear. Final message as the brief says.")


if __name__ == "__main__":
    main()
