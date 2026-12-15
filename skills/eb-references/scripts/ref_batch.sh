#!/bin/zsh
# ref_batch.sh <list.txt>  - run ~/Editor/tools/ref_analyze.py for every line "<category> <url>" of a list, one by one.
# Lines starting with # are skipped. Holds (exit 3) while World of Tanks runs. Log: <list>.log next to the list.
# Example list: /Volumes/CLAUDE/3_Work/downloads/references/trend_2026-11-28.txt
#   travel https://of.tv/v/abcde
#   travel https://www.youtube.com/watch?v=XXXXXXXXXXX
set -u
[ $# -eq 1 ] && [ -f "$1" ] || { echo "usage: ref_batch.sh <list.txt>"; exit 1; }
PY=~/Apps/_venvs/engine/bin/python; RA=/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools/ref_analyze.py
GUARD=~/.claude/skills/eb-conductor/scripts/heavy_guard.sh
LOG="${1%.txt}.log"
while read -r cat url rest; do
  [[ -z "$cat" || "$cat" == \#* ]] && continue
  [[ -z "${url:-}" ]] && { echo "BAD LINE (no url): $cat" | tee -a "$LOG"; continue; }
  [[ "$cat" =~ '^[a-z][a-z0-9-]*$' ]] || { echo "BAD CATEGORY: $cat" | tee -a "$LOG"; continue; }
  if [ -x "$GUARD" ]; then "$GUARD" >/dev/null || { echo "HOLD: game running - stopped before $cat $url" | tee -a "$LOG"; exit 3; }; fi
  "$PY" "$RA" "$cat" "$url" 2>&1 | tail -1 | tee -a "$LOG"
done < "$1"
echo "done -> $LOG ; next: ref_status.py --brief"
