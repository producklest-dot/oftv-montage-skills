#!/usr/bin/env python3
"""object_asset.py - get the synthetic OBJECT (never her) as an RGBA cut-out with its licence recorded.

  object_asset.py search "<english query>" [--n 12] --out <dir>        Wikimedia Commons, free licences only, contact sheet
  object_asset.py fetch <commons File:title> --out <dir>                 download one + licence json (asset.json)
  object_asset.py cutout <image> --out <obj.png> [--source URL --licence TEXT --kind cc0|cc_by|ai_object|code|own_photo]
                                                                         background removal: Apple Vision foreground mask
                                                                         (local, any object), cropped to the object, asset.json beside it
  object_asset.py procedural orb|crystal|spark --out <obj_dir> [--frames 90] [--color "#ffcc55"]  code-rendered animated
                                                                         emissive object (RGBA png sequence)
Rules: nothing that depicts the model; no famous characters / logos (r76: similar but own); licence must allow
commercial reuse (CC0, PD, CC BY, CC BY-SA - BY needs credit in the description, record it).
"""
import argparse, json, os, sys, urllib.parse, urllib.request
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

UA = {"User-Agent": "eb-vfx-asset-fetch/1.0 (local video editing tool)"}
OK_LIC = ("cc0", "public domain", "pd", "cc by", "cc-by", "cc by-sa", "cc-by-sa")


def _get(url):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read())


def commons_search(q, n, out):
    url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search&gsrnamespace=6&gsrlimit=%d"
           "&gsrsearch=%s&prop=imageinfo&iiprop=url|extmetadata|size&iiurlwidth=400" % (n * 2, urllib.parse.quote(q + " filetype:bitmap")))
    pages = _get(url).get("query", {}).get("pages", {})
    os.makedirs(out, exist_ok=True); rows, thumbs = [], []
    for p in pages.values():
        ii = p["imageinfo"][0]; md = ii.get("extmetadata", {})
        lic = md.get("LicenseShortName", {}).get("value", "")
        if not any(lic.lower().startswith(x) for x in OK_LIC): continue
        rows.append({"title": p["title"], "licence": lic, "artist": md.get("Artist", {}).get("value", "")[:120],
                     "url": ii["url"], "page": ii.get("descriptionurl"), "w": ii.get("width"), "h": ii.get("height")})
        try:
            b = urllib.request.urlopen(urllib.request.Request(ii["thumburl"], headers=UA), timeout=30).read()
            im = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
            im = cv2.resize(im, (300, int(300 * im.shape[0] / im.shape[1])))[:300]
            im = cv2.copyMakeBorder(im, 0, 300 - im.shape[0], 0, 0, cv2.BORDER_CONSTANT)
            cv2.putText(im, str(len(rows) - 1), (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 255), 2)
            thumbs.append(im)
        except Exception:
            thumbs.append(np.zeros((300, 300, 3), np.uint8))
        if len(rows) >= n: break
    C.save_json(os.path.join(out, "search.json"), {"query": q, "results": rows})
    if thumbs:
        while len(thumbs) % 4: thumbs.append(np.zeros((300, 300, 3), np.uint8))
        cv2.imwrite(os.path.join(out, "sheet.jpg"), np.vstack([np.hstack(thumbs[i:i + 4]) for i in range(0, len(thumbs), 4)]))
    for i, r in enumerate(rows): print(i, r["licence"], r["title"], r["w"], r["h"])


def commons_fetch(title, out):
    url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&titles=%s&prop=imageinfo&iiprop=url|extmetadata&iiurlwidth=1920" % urllib.parse.quote(title))
    p = list(_get(url)["query"]["pages"].values())[0]; ii = p["imageinfo"][0]; md = ii["extmetadata"]
    lic = md.get("LicenseShortName", {}).get("value", "")
    if not any(lic.lower().startswith(x) for x in OK_LIC): raise SystemExit("licence not allowed: " + lic)
    os.makedirs(out, exist_ok=True)
    src = ii.get("thumburl") or ii["url"]   # Wikimedia refuses bulk originals (429); 1920-px thumbnails are allowed
    fn = os.path.join(out, "source" + os.path.splitext(urllib.parse.urlparse(src).path)[1].lower())
    open(fn, "wb").write(urllib.request.urlopen(urllib.request.Request(src, headers=UA), timeout=60).read())
    C.save_json(os.path.join(out, "asset.json"), {"schema": "asset/1", "kind": "cc0" if "cc0" in lic.lower() or "public" in lic.lower() else "cc_by",
                                                  "title": title, "source": ii.get("descriptionurl"), "file_url": ii["url"], "licence": lic,
                                                  "artist": md.get("Artist", {}).get("value", ""), "credit_needed": "by" in lic.lower(),
                                                  "depicts_model": False, "file": os.path.basename(fn)})
    print(fn, lic)


def cutout(img, out_png, meta):
    import vision_seg as V
    bgr = cv2.imread(img); rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    a = V.seg_foreground(rgb)
    a = cv2.resize(a, (rgb.shape[1], rgb.shape[0]))
    m = a > 0.5
    if not m.any(): raise SystemExit("no foreground object found")
    ys, xs = np.nonzero(m); pad = 6
    y0, y1, x0, x1 = max(0, ys.min() - pad), ys.max() + pad, max(0, xs.min() - pad), xs.max() + pad
    # decontaminate edge colours: replace RGB in the soft edge by the nearest solid object colour (no background fringe)
    solid = (a > 0.95).astype(np.uint8)
    inp = cv2.inpaint(rgb, (1 - solid).astype(np.uint8) * 255, 3, cv2.INPAINT_TELEA) if solid.any() else rgb
    rgbx = np.where((a > 0.95)[..., None], rgb, inp)
    rgba = np.dstack([rgbx, (a * 255).astype(np.uint8)])[y0:y1, x0:x1]
    cv2.imwrite(out_png, cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    meta.update({"schema": "asset/1", "file": os.path.basename(out_png), "from": os.path.abspath(img), "cutout": "apple_vision_foreground",
                 "size": [int(x1 - x0), int(y1 - y0)], "depicts_model": False})
    C.save_json(os.path.splitext(out_png)[0] + ".json", meta)
    print(out_png, rgba.shape)


def procedural(kind, out, frames, color):
    """Emissive animated objects (light needs no shadow realism): glowing orb, crystal, spark burst. RGBA 512x512."""
    os.makedirs(out, exist_ok=True)
    c = np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
    S = 512; yy, xx = np.mgrid[0:S, 0:S].astype(np.float32); cx = cy = S / 2
    rng = np.random.default_rng(7)
    sparks = rng.uniform(0, 2 * np.pi, 40), rng.uniform(0.3, 1.0, 40)
    for f in range(frames):
        t = f / 30.0
        r = np.hypot(xx - cx, yy - cy)
        if kind == "orb":
            R = 120 * (1 + 0.04 * np.sin(t * 6))
            core = np.clip(1 - r / R, 0, 1) ** 0.6
            glow = np.exp(-(r / (R * 1.6)) ** 2) * 0.8
            a = np.clip(core + glow, 0, 1)
            rgb = c[None, None] * (0.6 + 0.4 * glow[..., None]) + 255 * core[..., None] ** 2 * 0.9
        elif kind == "crystal":
            ang = np.arctan2(yy - cy, xx - cx)
            shape = r < 150 * (0.55 + 0.45 * np.abs(np.cos(3 * ang + t)))
            a = cv2.GaussianBlur(shape.astype(np.float32), (0, 0), 3)
            facet = 0.5 + 0.5 * np.cos(6 * ang + t * 2)
            rgb = c[None, None] * (0.5 + 0.5 * facet[..., None]) + 60 * facet[..., None]
            a = np.clip(a + np.exp(-(r / 220) ** 2) * 0.35, 0, 1)
        else:  # spark burst
            a = np.zeros((S, S), np.float32)
            for th, sp in zip(*sparks):
                d = min(1.0, t * 1.5) * 230 * sp
                px, py = cx + d * np.cos(th), cy + d * np.sin(th)
                cv2.circle(a, (int(px), int(py)), 5, 1.0, -1)
            a = np.clip(cv2.GaussianBlur(a, (0, 0), 4) * 3 * max(0.0, 1 - t / 2.5), 0, 1)
            rgb = np.ones((S, S, 3), np.float32) * c[None, None] + 80
        a = a * np.clip((S / 2 - 4 - r) / 60.0, 0, 1)   # fade to 0 before the square border (no visible box)
        rgba = np.dstack([np.clip(rgb, 0, 255), a * 255]).astype(np.uint8)
        cv2.imwrite(os.path.join(out, "%06d.png" % f), cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    C.save_json(os.path.join(out, "asset.json"), {"schema": "asset/1", "kind": "code", "recipe": kind, "color": color, "frames": frames,
                                                  "licence": "own (generated by code)", "depicts_model": False, "emissive": True})
    print(out, frames, "frames")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("arg"); ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=12); ap.add_argument("--frames", type=int, default=90); ap.add_argument("--color", default="#ffcc55")
    ap.add_argument("--source", default=""); ap.add_argument("--licence", default=""); ap.add_argument("--kind", default="")
    a = ap.parse_args()
    if a.cmd == "search": commons_search(a.arg, a.n, a.out)
    elif a.cmd == "fetch": commons_fetch(a.arg, a.out)
    elif a.cmd == "cutout": cutout(a.arg, a.out, {"source": a.source, "licence": a.licence, "kind": a.kind})
    elif a.cmd == "procedural": procedural(a.arg, a.out, a.frames, a.color)
