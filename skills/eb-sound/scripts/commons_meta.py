#!/usr/bin/env python3
"""Licence + URL of Wikimedia Commons audio files (no download).
usage: commons_meta.py search "<CirrusSearch query>" [limit] | commons_meta.py file "File:Name.ogg" ...  -> JSON lines"""
import sys, json, time, urllib.request, urllib.parse, urllib.error
UA = {"User-Agent": "eb-sound/1.0 (OFTV editor library builder)"}
API = "https://commons.wikimedia.org/w/api.php?"
def get(**p):
    p["format"] = "json"
    for i in range(5):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(API + urllib.parse.urlencode(p), headers=UA), timeout=30))
        except urllib.error.HTTPError as e:
            if e.code != 429: raise
            time.sleep(5 * (i + 1))
    raise SystemExit("commons API keeps answering 429")
def info(titles):
    d = get(action="query", titles="|".join(titles), prop="imageinfo", iiprop="url|extmetadata|size|mime")
    out = []
    for pg in d["query"]["pages"].values():
        ii = (pg.get("imageinfo") or [{}])[0]; em = ii.get("extmetadata", {})
        g = lambda k: (em.get(k) or {}).get("value")
        out.append({"title": pg["title"], "url": ii.get("url"), "page": ii.get("descriptionurl"), "mime": ii.get("mime"), "size": ii.get("size"),
                    "licence": g("LicenseShortName"), "licence_url": g("LicenseUrl"), "attribution_required": g("AttributionRequired"),
                    "artist": g("Artist"), "credit": g("Credit"), "desc": (g("ImageDescription") or "")[:300], "categories": g("Categories")})
    return out
if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "search":
        r = get(action="query", list="search", srnamespace=6, srlimit=int(a[2]) if len(a) > 2 else 30, srsearch=a[1])
        titles = [x["title"] for x in r["query"]["search"]]
    else: titles = a[1:]
    for i in range(0, len(titles), 40):
        for x in info(titles[i:i+40]): print(json.dumps(x, ensure_ascii=False))
