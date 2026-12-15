"""Shared paths and helpers for eb-motion scripts."""
import hashlib, json, os, sys, datetime

EDITOR = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain"
LIB_FONTS = os.path.join(EDITOR, "library/fonts")
LIB_GFX = os.path.join(EDITOR, "library/graphics")
TEMPLATES = os.path.join(LIB_GFX, "templates")
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-motion"
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(EDITOR, "tools"))
VISION_DIR = os.path.expanduser("~/.claude/skills/eb-screen-critics/scripts")
MATTE_SCRIPT = os.path.expanduser("~/.claude/skills/eb-vfx/scripts/matte.py")


def load_index(d):
    p = os.path.join(d, "index.json")
    if not os.path.exists(p): return {}
    j = json.load(open(p, encoding="utf-8"))
    return j.get("items", j)


def save_index(d, items):
    p = os.path.join(d, "index.json"); os.makedirs(d, exist_ok=True)
    data = {"schema": "library-index/1", "made_by": "eb-motion", "saved": datetime.datetime.now().isoformat(timespec="seconds"),
            "items": items}
    tmp = p + ".tmp"; json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, p)


def abs_lib(rel):
    """'library/fonts/x/y.ttf' -> absolute path under ~/Editor."""
    return rel if os.path.isabs(rel) else os.path.join(EDITOR, rel)


def spec_hash(spec, extra=None):
    """Hash of everything that changes the pixels: spec (minus bookkeeping) + style pack + template source."""
    s = {k: v for k, v in spec.items() if k not in ("saved", "made_by", "render", "sfx", "facts", "beat", "anchor")}
    blob = json.dumps([s, extra], sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha1(blob).hexdigest()[:16]


def hexrgb(h, a=1.0):
    h = h.lstrip("#"); return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(round(a * 255)))
