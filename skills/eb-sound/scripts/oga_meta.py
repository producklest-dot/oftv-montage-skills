#!/usr/bin/env python3
"""Read licence/author/files of OpenGameArt pages (no download). usage: oga_meta.py slug [slug...] -> JSON lines.
Keeps the exact licence list shown on the page; a track is acceptable for the library only if licences == ["CC0"]."""
import sys, re, json, html, urllib.request
UA = {"User-Agent": "Mozilla/5.0 (eb-sound library builder)"}
def meta(slug):
    url = "https://opengameart.org/content/" + slug
    s = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf8", "replace")
    title = html.unescape(re.search(r"<title>(.*?)\s*\|", s).group(1))
    lic = re.findall(r"<div class='license-name'>([^<]+)</div>", s)
    lic_urls = re.findall(r"<div class='license-icon'><a href='([^']+)'", s)
    author = re.findall(r"field-name-author-submitter.*?<a href=\"/users/[^\"]+\">([^<]+)</a>", s, re.S)
    notice = re.search(r"Copyright/Attribution Notice:&nbsp;</div><div class=\"field-items\"><div class=\"field-item even\">(.*?)</div>", s, re.S)
    files = re.findall(r'<a href="(https://opengameart.org/sites/default/files/[^"]+)" type="([^";]+)[^"]*"', s)
    tags = re.findall(r"field_art_tags_tid=([^\"&]+)\"", s)
    body = re.search(r'property="content:encoded">(.*?)</div>', s, re.S)
    return {"slug": slug, "page": url, "title": title, "author": author[0] if author else None, "licences": lic, "licence_urls": lic_urls,
            "notice": html.unescape(re.sub("<[^>]+>", " ", notice.group(1))).strip() if notice else None,
            "files": [{"url": u, "type": t} for u, t in files], "tags": sorted(set(tags)),
            "body": html.unescape(re.sub("<[^>]+>", " ", body.group(1))).strip()[:400] if body else ""}
if __name__ == "__main__":
    for sl in sys.argv[1:]:
        try: print(json.dumps(meta(sl), ensure_ascii=False))
        except Exception as e: print(json.dumps({"slug": sl, "error": str(e)}))
