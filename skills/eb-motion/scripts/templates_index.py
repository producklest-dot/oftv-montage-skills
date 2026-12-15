#!/usr/bin/env python3
"""templates_index.py - (re)build ~/Editor/library/graphics/index.json from the template folders.

Each template = library/graphics/templates/<recipe-id>/template.py (+ template.json: id, recipe, tags, fields, timing, sfx,
licence, used_in). The index keeps `used_in` (project slugs) across rebuilds.

  python templates_index.py            rebuild and print
  python templates_index.py --use <recipe> <project-slug>   record a use
"""
import json, os, sys, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import TEMPLATES, LIB_GFX, load_index, save_index


def implemented():
    return sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(TEMPLATES, "*", "template.py")))


def rebuild():
    old = load_index(LIB_GFX); items = {}
    for p in sorted(glob.glob(os.path.join(TEMPLATES, "*", "template.json"))):
        t = json.load(open(p, encoding="utf-8")); rid = t["id"]
        t["path"] = "library/graphics/templates/%s/" % rid
        t["used_in"] = old.get(rid, {}).get("used_in", [])
        items[rid] = t
    save_index(LIB_GFX, items); return items


def use(rid, slug):
    items = load_index(LIB_GFX)
    if rid in items and slug not in items[rid].setdefault("used_in", []):
        items[rid]["used_in"].append(slug); save_index(LIB_GFX, items)


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] == "--use": use(sys.argv[2], sys.argv[3]); sys.exit(0)
    for k, v in rebuild().items(): print("%-24s %-28s %s" % (k, ",".join(v.get("tags", [])), ",".join(v.get("used_in", [])) or "-"))
