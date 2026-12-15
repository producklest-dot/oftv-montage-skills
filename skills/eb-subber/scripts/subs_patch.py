#!/usr/bin/env python3
"""subs_patch.py <project> Q008 --text "It's ice cream with goat's milk" [--lines "line 1|line 2"] [--why "..."] [--no-render]

Change the TEXT of ONE cue (DUCK note, c_text finding) and re-render only that cue's overlay chunk.
The spoken words (`w`) and therefore the timing do not change; new tokens are aligned to the cue's spoken words
(equal -> same anchor, replaced -> proportional, inserted -> previous anchor) so the word highlight still follows her voice.
Refuses: > 2 lines / > 42 chars per line, a line break inside a protected pair (name, article+noun, number+unit).
History is kept in the cue (`history`). Afterwards: re-run c_text (its review becomes stale by design), c_split, c_hl.
"""
import argparse, datetime, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sublib as L  # noqa: E402


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("cue"); ap.add_argument("--text", required=True)
    ap.add_argument("--lines"); ap.add_argument("--why", default=""); ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()
    cx = L.Ctx(a.project)
    subs = cx.load("subs.json"); st = cx.load("style.json")
    q = next((x for x in subs["cues"] if x["id"] == a.cue), None)
    if q is None: raise SystemExit("no cue %s" % a.cue)
    new = a.text.split()
    if st.get("case") == "upper": new = [t.upper() for t in new]
    fixes = (cx.load("corrections.json", default={}).get("words") or {})
    old_spoken = [(w, L.display_word(cx, w, fixes)) for w in q["w"]]      # align to the SPOKEN words, not the old text
    al = L.align_tokens(old_spoken, new)
    olde = {(L.norm(t["t"]), t["a"]): t.get("e", 0) for t in q["tok"]}
    for t in al: t["e"] = olde.get((L.norm(t["t"]), t["a"]), 1 if L.is_number(t["t"]) else 0)
    names2 = L.multiword_names()
    flags = [tuple(cx.W[t["a"]].get("flags", [])) for t in al]
    if a.lines:
        lines = [l.strip() for l in a.lines.split("|")]
        if " ".join(lines).split() != new: raise SystemExit("--lines do not match --text")
        if len(lines) > L.MAX_LINES or any(len(l) > L.MAX_LINE for l in lines): raise SystemExit("more than 2 lines or a line > 42 chars")
        k = len(lines[0].split())
        if len(lines) == 2 and L.protected(new[k - 1], new[k], names2, flags[k - 1], flags[k]): raise SystemExit("line break inside a protected pair: %s | %s" % (new[k - 1], new[k]))
    else:
        lines = L.split_lines(new, names2, flags)
        if lines is None: raise SystemExit("text does not fit 2 lines x 42 chars without tearing a phrase - shorten it (r24)")
    q.setdefault("history", []).append({"at": datetime.datetime.now().isoformat(timespec="seconds"), "old": q["text"], "new": " ".join(new), "why": a.why})
    q["text"] = " ".join(new); q["lines"] = lines; q["tok"] = al
    q["emph"] = sorted({t["a"] for t in al if t["e"]})
    q["corrected"] = [L.norm(x) for x in q["said"].split()] != [L.norm(x) for x in new]
    cx.save("subs.json", subs, "subs/1")
    print("%s: %s" % (q["id"], " | ".join(lines)))
    if not a.no_render:
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "subs_render.py"), a.project, "--expect", q["id"]], capture_output=True, text=True)
        print("\n".join(l for l in (r.stdout + r.stderr).splitlines() if "objc" not in l))
        if r.returncode: sys.exit(r.returncode)


if __name__ == "__main__":
    main()
