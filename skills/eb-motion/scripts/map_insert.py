#!/usr/bin/env python3
"""map_insert.py - stylised route map from coordinates, in THIS video's palette, without commercial map tiles.

  python map_insert.py --style style_pack.json --stops "Jaffa Clock Tower:32.0553,34.7563" "Carmel Market:32.0686,34.7686" ...
        --out DIR [--source osm|ne|none] [--sea west] [--size 3840x2160] [--pad 0.18]

Data + licence (stated in map.json and burned on screen where required):
- `osm`  : coastline + main roads fetched once from the OpenStreetMap Overpass API for the bbox. Data (c) OpenStreetMap
           contributors, licence ODbL 1.0 -> the attribution "(c) OpenStreetMap contributors" is drawn in the map corner
           (ODbL "produced work" rule: attribution must be visible; our drawing itself is our own style, no tiles).
- `ne`   : Natural Earth 10m land polygons (public domain, no attribution needed) - coarse (~1 km), fine for country/city scale.
- `none` : no geography at all, stops + route only on the palette background (no data licence involved).
Outputs: DIR/map.png (background, no route), DIR/map.json {stops: [{name, lat, lon, x, y}] in 1920x1080 design px, licence,
attribution, source, bbox}. The animated route is drawn by the route-line template (data.route_json = map.json).
Coordinates must come from a reliable source (the agent states it in --coords-source); they are not invented here.
"""
import argparse, json, math, os, sys, urllib.request, urllib.parse
import numpy as np, cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gfxkit as K
from common import abs_lib

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]


def fetch_osm(bbox, cache):
    if os.path.exists(cache): return json.load(open(cache))
    s, w, n, e = bbox
    q = """[out:json][timeout:60];(way["natural"="coastline"](%f,%f,%f,%f);way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"](%f,%f,%f,%f););out geom;""" % (s, w, n, e, s, w, n, e)
    err = None
    for url in OVERPASS:                      # public Overpass mirrors (same OSM data, same ODbL licence)
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": q}).encode(), headers={"User-Agent": "eb-motion-map/1"})
            d = json.loads(urllib.request.urlopen(req, timeout=90).read()); break
        except Exception as e:
            err = e
    else:
        raise err
    json.dump(d, open(cache, "w")); return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", required=True); ap.add_argument("--stops", nargs="+", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--source", default="osm", choices=["osm", "ne", "none"]); ap.add_argument("--sea", default="west")
    ap.add_argument("--look", default="light", choices=["light", "dark"], help="light = paper map in the pack (White City), dark = night map")
    ap.add_argument("--route", default="osrm", choices=["osrm", "none"], help="osrm = street-snapped walking route (OSRM demo server, OSM data ODbL)")
    ap.add_argument("--size", default="3840x2160"); ap.add_argument("--pad", type=float, default=0.22); ap.add_argument("--coords-source", default="")
    a = ap.parse_args()
    st = json.load(open(a.style)); pal = st["palette"]; W, H = map(int, a.size.split("x")); S = W / 1920
    stops = []
    for s in a.stops:
        name, ll = s.rsplit(":", 1); lat, lon = map(float, ll.split(",")); stops.append({"name": name, "lat": lat, "lon": lon})
    lat0 = np.mean([s["lat"] for s in stops]); lon0 = np.mean([s["lon"] for s in stops]); cl = math.cos(math.radians(lat0))
    xs = [(s["lon"] - lon0) * cl for s in stops]; ys = [-(s["lat"] - lat0) for s in stops]
    spanx, spany = max(xs) - min(xs) or 0.01, max(ys) - min(ys) or 0.01
    sc = min(1920 * (1 - 2 * a.pad) / spanx, 1080 * (1 - 2 * a.pad) / spany)
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2

    def proj(lat, lon): return (960 + ((lon - lon0) * cl - cx) * sc, 540 + (-(lat - lat0) - cy) * sc)
    # bbox of the visible frame in lat/lon
    lon_min = lon0 + (cx - 960 / sc) / cl; lon_max = lon0 + (cx + 960 / sc) / cl
    lat_max = lat0 - (cy - 540 / sc); lat_min = lat0 - (cy + 540 / sc)
    os.makedirs(a.out, exist_ok=True)
    if a.look == "light":   # paper map of this video's world: land = pack paper, sea = pale accent wash, roads/coast = ink
        land = np.array(K.rgb(pal["paper"])[:3]); sea = np.array(K.rgb(pal["paper"])[:3]) * 0.72 + np.array(K.rgb(pal["accent"])[:3]) * 0.28
        ink = np.array(K.rgb(pal["main"])[:3])
    else:
        land = np.array(K.rgb(pal["shadow"])[:3]) * 0.85 + np.array(K.rgb(pal["main"])[:3]) * 0.15
        sea = np.array(K.rgb(pal["shadow"])[:3]) * 0.7 + np.array(K.rgb(pal["accent"])[:3]) * 0.22
        ink = np.array(K.rgb(pal["text"])[:3])
    img = np.ones((H, W, 3), np.float32) * land
    licence, attribution, src = "none (drawn from coordinates only)", None, "none"
    if a.source == "osm":
        try:
            d = fetch_osm((lat_min, lon_min, lat_max, lon_max), os.path.join(a.out, "osm_cache.json"))
            coast = np.zeros((H, W), np.uint8); roads = np.zeros((H, W), np.uint8)
            for el in d.get("elements", []):
                g = el.get("geometry") or []
                if len(g) < 2: continue
                pts = np.array([[proj(p["lat"], p["lon"])[0] * S, proj(p["lat"], p["lon"])[1] * S] for p in g]) * 16
                tag = el.get("tags", {})
                if tag.get("natural") == "coastline": cv2.polylines(coast, [pts.astype(np.int32)], False, 255, int(3 * S), cv2.LINE_AA, shift=4)
                else:
                    wdt = {"motorway": 3.2, "trunk": 3.0, "primary": 2.4, "secondary": 1.8, "tertiary": 1.2}.get(tag.get("highway"), 1.0)
                    cv2.polylines(roads, [pts.astype(np.int32)], False, 255, max(1, int(wdt * S)), cv2.LINE_AA, shift=4)
            # sea = flood fill from the sea-side edge, bounded by the coastline
            if coast.any():
                ff = (coast > 60).astype(np.uint8) * 255; mask = np.zeros((H + 2, W + 2), np.uint8)
                seed = {"west": (2, H // 2), "east": (W - 3, H // 2), "north": (W // 2, 2), "south": (W // 2, H - 3)}[a.sea]
                cv2.floodFill(ff, mask, seed, 128)
                seam = (ff == 128).astype(np.float32)
                seam = cv2.GaussianBlur(seam, (0, 0), 1.2)[..., None]
                img = img * (1 - seam) + sea * seam
                cl_ = (coast.astype(np.float32) / 255)[..., None]
                img = img * (1 - cl_ * 0.55) + ink * cl_ * 0.55   # coast = ink line; accent is kept for the route
            r_ = (roads.astype(np.float32) / 255)[..., None] * (0.30 if a.look == "light" else 0.22)
            img = img * (1 - r_) + ink * r_
            licence, attribution, src = "ODbL 1.0 (OpenStreetMap data)", "© OpenStreetMap contributors", "https://www.openstreetmap.org/copyright (Overpass API)"
        except Exception as e:
            print("osm failed (%s) - falling back to no geography" % e)
    # subtle grid (bauhaus / editorial) + vignette
    if st.get("world") in ("bauhaus", "editorial", "film"):
        g = np.zeros((H, W), np.float32)
        for x in range(0, W, int(120 * S)): g[:, x:x + max(1, int(S))] = 1
        for y in range(0, H, int(120 * S)): g[y:y + max(1, int(S)), :] = 1
        img = img * (1 - g[..., None] * 0.05) + ink * g[..., None] * 0.05
    yy, xx = np.mgrid[0:H, 0:W]; v = ((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2
    img *= (1 - (0.18 if a.look == "light" else 0.35) * np.clip(v - 0.3, 0, 1))[..., None]
    out = (np.clip(img, 0, 1) * 255).astype(np.uint8)[..., ::-1].copy()
    if attribution:
        from PIL import Image, ImageDraw
        pil = Image.fromarray(out[..., ::-1]); dr = ImageDraw.Draw(pil)
        f = K.font(abs_lib(st["fonts"]["body"]["file"]), 15 * S, 500)
        tw = dr.textlength(attribution, font=f); dr.text((W - tw - 24 * S, H - 30 * S), attribution, font=f,
                                                       fill=(60, 50, 40) if a.look == "light" else (220, 220, 220))
        out = np.asarray(pil)[..., ::-1].copy()
    cv2.imwrite(os.path.join(a.out, "map.png"), out)
    for s in stops: s["x"], s["y"] = [round(v, 1) for v in proj(s["lat"], s["lon"])]
    route, route_src = None, None
    if a.route == "osrm":
        try:   # street-snapped walking route between the stops (OSRM demo server, data (c) OpenStreetMap contributors, ODbL)
            coords = ";".join("%.6f,%.6f" % (s["lon"], s["lat"]) for s in stops)
            url = "https://router.project-osrm.org/route/v1/foot/%s?overview=full&geometries=geojson" % coords
            rj = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "eb-motion-map/1"}), timeout=60).read())
            g = rj["routes"][0]["geometry"]["coordinates"]
            route = [[round(v, 1) for v in proj(lat, lon)] for lon, lat in g]
            route_src = "OSRM foot route (router.project-osrm.org), OSM data ODbL"
        except Exception as e:
            print("osrm failed (%s) - straight smoothed route" % e)
    meta = {"schema": "map-insert/1", "made_by": "eb-motion", "stops": stops, "source": src, "licence": licence, "attribution": attribution,
            "coords_source": a.coords_source, "route": route, "route_source": route_src, "look": a.look, "bbox": [lat_min, lon_min, lat_max, lon_max], "size": [W, H], "file": "map.png"}
    json.dump(meta, open(os.path.join(a.out, "map.json"), "w"), ensure_ascii=False, indent=1)
    print(os.path.join(a.out, "map.png"), licence)


if __name__ == "__main__":
    main()
