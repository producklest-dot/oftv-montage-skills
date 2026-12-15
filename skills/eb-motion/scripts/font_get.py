#!/usr/bin/env python3
"""font_get.py - download a free-licence font family from the Google Fonts repository into ~/Editor/library/fonts/
and register it in library/fonts/index.json (id, files, licence, source, tags, where used).

Only `ofl/` (SIL Open Font License) and `apache/` families are accepted: both allow use in videos and embedding.
Source: https://github.com/google/fonts (official Google Fonts repo; METADATA.pb gives the category).

  python font_get.py "Bricolage Grotesque" "Instrument Serif" ...     (family names as on fonts.google.com)
  python font_get.py --list                                         (what is in the library)
"""
import json, os, re, sys, urllib.request, urllib.parse, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import LIB_FONTS, load_index, save_index

API = "https://api.github.com/repos/google/fonts/contents/%s/%s"
UA = {"User-Agent": "eb-motion-font-fetch"}


def _get(url, binary=False):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60)
    b = r.read()
    return b if binary else b.decode("utf-8", "replace")


def fetch(family):
    slug = re.sub(r"[^a-z0-9]", "", family.lower())
    listing, lic_dir = None, None
    for d in ("ofl", "apache"):
        try:
            listing = json.loads(_get(API % (d, slug))); lic_dir = d; break
        except Exception:
            continue
    if not listing:
        raise SystemExit("not found in google/fonts ofl|apache: %s (only free-licence families are allowed)" % family)
    dst = os.path.join(LIB_FONTS, slug); os.makedirs(dst, exist_ok=True)
    files, meta = [], ""
    for it in listing:
        n = it["name"]
        if n.endswith(".ttf") or n.endswith(".otf") or n in ("OFL.txt", "LICENSE.txt", "METADATA.pb"):
            p = os.path.join(dst, n)
            if not os.path.exists(p):
                open(p, "wb").write(_get(it["download_url"], binary=True))
            if n.endswith((".ttf", ".otf")): files.append(n)
            if n == "METADATA.pb": meta = open(p, encoding="utf-8").read()
    cat = (re.search(r'category:\s*"([A-Z_]+)"', meta) or [None, "?"])[1]
    subsets = re.findall(r'subsets:\s*"([a-z\-]+)"', meta)
    variable = [f for f in files if "[" in f]
    upright = [f for f in files if "Italic" not in f]
    main = (variable and [f for f in variable if "Italic" not in f] or upright or files)[0]
    idx = load_index(LIB_FONTS)
    rec = idx.get(slug, {})
    rec.update({"id": slug, "family": family, "dir": "library/fonts/" + slug, "main": "library/fonts/%s/%s" % (slug, main),
                "files": files, "variable": bool(variable), "category": cat.lower(), "subsets": subsets,
                "licence": "SIL OFL 1.1" if lic_dir == "ofl" else "Apache 2.0",
                "licence_file": "library/fonts/%s/%s" % (slug, "OFL.txt" if lic_dir == "ofl" else "LICENSE.txt"),
                "source": "https://github.com/google/fonts/tree/main/%s/%s" % (lic_dir, slug),
                "fetched": rec.get("fetched") or datetime.date.today().isoformat(), "used_in": rec.get("used_in", [])})
    idx[slug] = rec
    save_index(LIB_FONTS, idx)
    return rec


if __name__ == "__main__":
    if len(sys.argv) < 2: print(__doc__); sys.exit(0)
    if sys.argv[1] == "--list":
        for k, v in sorted(load_index(LIB_FONTS).items()):
            print("%-24s %-12s %-12s %s" % (k, v["category"], v["licence"], ",".join(v.get("used_in", [])) or "-"))
        sys.exit(0)
    for fam in sys.argv[1:]:
        r = fetch(fam); print("ok", r["id"], r["main"], r["licence"], r["category"], "hebrew" in r["subsets"] and "hebrew" or "")
