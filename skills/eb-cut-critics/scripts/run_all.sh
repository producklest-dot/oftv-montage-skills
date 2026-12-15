#!/bin/zsh
# run_all.sh <project> - the four cut critics in order; prints verdicts. c_picword needs the looking agent's review first
# (run `c_picword.py <p> --sheets-only`, have a DIFFERENT agent fill picword_review.json, then run this).
P="$1"; S="${0:A:h}"; PY=~/Apps/_venvs/engine/bin/python
for c in c_seam c_dup c_picword c_contin; do
  nice -n 10 $PY "$S/$c.py" "$P" 2>&1 | grep -v '^objc\['
done
