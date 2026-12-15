#!/usr/bin/env python3
"""Add one if-then rule to the editor brain (r128/r35: DUCK's note becomes a rule).

usage: add_rule.py "<if: situation, Ukrainian>" "<then: what to do, Ukrainian>" --trig ID [ID..] --react ROLE [ROLE..]
                   --recheck ID [ID..] [--why "DUCK note N05, Sakura 2026-11-21"] [--brain-dir ~/Editor] [--dry-run]
                   [--memory-file PATH]
Rule id = next free r### (brain.json + source). trig: any existing node; react: role ids; recheck: critic/stop/check ids."""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brainedit as be

RUSSIAN_ONLY = set("ыэъёЫЭЪЁ")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label"); ap.add_argument("then")
    ap.add_argument("--trig", nargs="+", required=True); ap.add_argument("--react", nargs="+", required=True); ap.add_argument("--recheck", nargs="+", required=True)
    ap.add_argument("--why", default=""); ap.add_argument("--brain-dir", default=be.LIVE); ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--memory-file", default=be.MEMORY)
    a = ap.parse_args()
    d = os.path.realpath(os.path.expanduser(a.brain_dir)); B = be.Brain(d)
    src = open(os.path.join(d, "build_brain.py"), encoding="utf-8").read()
    errs = []
    for t in (a.label, a.then, a.why):
        if RUSSIAN_ONLY & set(t): errs.append("Russian letters in %r - write Ukrainian" % t[:40])
    if not a.label.strip() or not a.then.strip(): errs.append("empty label/then")
    lab = a.label.strip().rstrip(".")
    dup = [i for i, n in B.N.items() if n["g"] == "rule" and n["label"].strip().lower() == lab.lower()]
    if dup: errs.append("a rule with this label exists: %s (edit it instead)" % dup)
    errs += ["trig %s: unknown id" % i for i in a.trig if i not in B.N]
    errs += ["react %s: not a role (%s)" % (i, B.group(i)) for i in a.react if B.group(i) != "role"]
    errs += ["recheck %s: not a critic/check (%s)" % (i, B.group(i)) for i in a.recheck if B.group(i) not in ("crit", "stop", "check")]
    if errs: sys.exit("REFUSED:\n  " + "\n  ".join(errs))
    rid = be.next_rule_id(B, src); var = "RULES_LIB_" + rid
    block = ("# ---------- librarian %s %s: %s%s\n%s = [\n (%s, %s, %s, %s, %s, %s),\n]\n"
             "for rid, label, desc, trig, react, rechk in %s:\n"
             "    n(rid, label, \"rule\", \"Якщо: \" + label + \". То: \" + desc)\n"
             "    for t in trig: e(t, rid, \"trig\")\n    for r in react: e(rid, r, \"react\")\n    for c in rechk: e(rid, c, \"recheck\")\n") % (
        be.datetime.date.today().isoformat(), rid, lab, (" (" + a.why + ")") if a.why else "", var,
        be.q(rid), be.q(lab), be.q(a.then.strip()), be.q(a.trig), be.q(a.react), be.q(a.recheck), var)
    words = [w for w in lab.replace(",", " ").split() if len(w) >= 4][:4] or lab.split()[:2]
    ok = be.apply(d, block, [rid], [(["if"] + words, "%s:" % rid), (["node", rid], "[%s]" % rid)], a.dry_run,
                  "rule %s «%s» -> %s (trig %s; react %s; recheck %s)%s" % (rid, lab, a.then.strip(), ",".join(a.trig), ",".join(a.react), ",".join(a.recheck), ("; " + a.why) if a.why else ""),
                  a.memory_file)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
