#!/usr/bin/env python3
"""Add one check to a critic (r128: DUCK's note becomes a check), optionally with the DUCK note node it now catches.

usage: add_check.py <critic_id> "<check label, Ukrainian>" [--note "<DUCK's note, short, Ukrainian>"] [--why "..."]
                    [--brain-dir ~/Editor] [--dry-run] [--memory-file PATH] [--project P --note-id N05]
If the label already exists under that critic and --note is given, only the note node is added and linked to the
existing check (no duplicate check). Check id = k_<critic>_y<next>. With --project/--note-id (not in dry-run) the
note in 40_checks/duck_notes.json gets new_check = the check id (via eb-acceptance notes.py set)."""
import argparse, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brainedit as be

RUSSIAN_ONLY = set("ыэъёЫЭЪЁ")
NOTES_PY = os.path.expanduser("~/.claude/skills/eb-acceptance/scripts/notes.py")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("critic"); ap.add_argument("label"); ap.add_argument("--note"); ap.add_argument("--why", default="")
    ap.add_argument("--brain-dir", default=be.LIVE); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--memory-file", default=be.MEMORY)
    ap.add_argument("--project"); ap.add_argument("--note-id")
    a = ap.parse_args()
    d = os.path.realpath(os.path.expanduser(a.brain_dir)); B = be.Brain(d)
    src = open(os.path.join(d, "build_brain.py"), encoding="utf-8").read()
    lab = a.label.strip().rstrip(".")
    errs = []
    if B.group(a.critic) not in ("crit", "stop"): errs.append("%s is not a critic (%s)" % (a.critic, B.group(a.critic)))
    for t in (lab, a.note or "", a.why):
        if RUSSIAN_ONLY & set(t): errs.append("Russian letters in %r - write Ukrainian" % t[:40])
    same = [i for i, n in B.N.items() if n["g"] == "check" and n["label"].strip().lower() == lab.lower()]
    mine = [i for i in same if any(l["source"] == a.critic and l["target"] == i and l["t"] == "has" for l in B.L)]
    if same and not mine: errs.append("label already used by check %s of another critic - K[label] would collide; reword it" % same)
    if mine and not a.note: errs.append("check exists: %s - nothing to add (give --note to attach DUCK's note to it)" % mine[0])
    if errs: sys.exit("REFUSED:\n  " + "\n  ".join(errs))
    today = be.datetime.date.today().isoformat()
    if mine:
        kid, new_ids = mine[0], []
        block = "# ---------- librarian %s: DUCK note -> existing check %s%s\n" % (today, kid, (" (" + a.why + ")") if a.why else "")
    else:
        kid = be.next_check_id(B, src, a.critic); new_ids = [kid]
        block = ("# ---------- librarian %s %s: %s%s\nfor kid, cid, label in [(%s, %s, %s)]:\n"
                 "    K[label] = kid; n(kid, label, \"check\", \"Окрема перевірка.\"); e(cid, kid, \"has\")\n") % (
            today, kid, lab, (" (" + a.why + ")") if a.why else "", be.q(kid), be.q(a.critic), be.q(lab))
    if a.note:
        nid = be.next_note_id(B, src); new_ids.append(nid)
        block += "n(%s, %s, \"note\", %s); e(%s, %s, \"caught\")\n" % (be.q(nid), be.q(a.note.strip()), be.q("Твоє зауваження. Тепер його ловить перевірка «%s»." % B.N.get(kid, {}).get("label", lab)), be.q(nid), be.q(kid))
    probe = [(["critic", a.critic], B.N.get(kid, {}).get("label", lab)), (["node", kid], "[%s]" % kid)]
    ok = be.apply(d, block, new_ids, probe, a.dry_run,
                  "check %s «%s» under %s%s%s" % (kid, lab, a.critic, ("; note «%s»" % a.note) if a.note else "", ("; " + a.why) if a.why else ""), a.memory_file)
    if ok and a.project and a.note_id and not a.dry_run:
        subprocess.run([sys.executable, NOTES_PY, "set", a.project, a.note_id, "--new-check", kid], env=dict(os.environ, EB_BRAIN=os.path.join(d, "brain.json")))
    elif ok and a.project and a.note_id:
        print("(dry-run) would run: notes.py set %s %s --new-check %s" % (a.project, a.note_id, kid))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
