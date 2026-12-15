---
name: oftv-drop-ready
description: One pre-drop gate for an OFTV video folder before upload - final file, oftv-check, sound (LUFS/peaks), colour (skin/WB/shot match), 1920x1080 cover, title <=40 and description <=600, drop date set and not past, direct upload (no Drive link). Writes _drop_check.md and says READY / NOT READY with what is missing. Triggers - "чи готово до дропу", "перевір перед заливкою", "drop check", "що бракує для дропу", before oftv-upload, and for every video on the OFTV board due in the next 2 days.
---
Talk to DUCK in Ukrainian (one line per missing item); notes in English.

```bash
~/Apps/_venvs/engine/bin/python ~/.claude/skills/oftv-drop-ready/scripts/drop_ready.py "/Users/lest/U/01_OFTV/Моделі/<MODEL>/<YYYY-MM-DD_topic>" [--fast]
```
`--fast` skips the colour pass (~1 min). Exit 0 = READY.

Fixing what is missing:
- title/description -> `oftv-title-description`, save as `Title:` / `Description:` lines in `_status.md` (or a `*title*.md` file).
- drop date -> calendar sheet "Календар дропів OFTV" (nearest allowed date rule), write `Drop: YYYY-MM-DD` to `_status.md`.
- cover -> `oftv-cover`. sound -> `oftv-sound --level-only`. colour -> `oftv-color`.
- READY -> `oftv-upload` (DUCK Browser, direct file upload only), then update the OFTV board (see org notes: board.json stage).
