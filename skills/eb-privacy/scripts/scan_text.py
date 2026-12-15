"""DETECTOR + CRITIC c_brand / c_private: Apple Vision (local, on-device) OCR + image classification on sampled frames.

    python scan_text.py <project> --f F20 [--s 0 --e 20] [--every 0.5]     # scan one raw clip (proxy) -> cache
    python scan_text.py <project> --video any.mp4 --label v28 [--s --e]      # scan any render
    python scan_text.py <project> --write                                    # 40_checks/c_brand.json + c_private.json from all scans

What is automatic and what is not (honest):
  AUTO   readable text: OCR boxes, size, head-on (quad skew), plate regex, address/room/ticket words, flight/booking codes,
         known-brand list, logo-like text (short, big, head-on), text on a person (clothing) / on bottle-can scenes (packaging),
         screens (classifier: computer_monitor/laptop/phone/television/screenshot + dense small text), flags/banners/graffiti/statue
         labels, political/religious keywords in OCR text and in words.json.
  MANUAL logos without letters, religious symbols without text (cross, star of David, crescent, hamsa), yellow ribbons, hostage
         posters without readable text, plates too small for OCR but readable by a human. Procedure: the agent opens the saved
         frames 50_build/cache/privacy/text/<label>_*.jpg (every candidate) + one frame per 2 s of each used shot and decides.
Decisions: 30_elements/blur/privacy_decisions.json {"items":{"<key>":{"verdict":"ok|drop|cover|blur","why":"..."}}}.
A candidate without a decision keeps the check FAILED (the agent must look).
"""
import argparse, glob, json, os, re, sys, tempfile, time
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import plib

BRANDS = """adidas nike puma reebok apple iphone samsung google microsoft sony lg huawei xiaomi coca cola coca-cola pepsi fanta sprite
redbull red bull monster starbucks mcdonald's mcdonalds burger king kfc subway dominos domino's pizza hut aroma cafe cafe greg
landwer elite strauss tnuva osem tempo goldstar maccabi carlsberg heineken corona stella artois budweiser jack daniels johnnie walker
absolut smirnoff bacardi jameson chanel dior gucci prada louis vuitton zara h&m hm mango uniqlo gap levi's levis calvin klein tommy
hilfiger lacoste ralph lauren victoria's secret sephora mac loreal l'oreal nivea dove gillette marlboro camel winston iqos
el al elal israir arkia lufthansa ryanair wizz wizzair easyjet emirates turkish airlines delta united aegean airbnb booking uber gett
wolt yango bolt visa mastercard amazon ikea toyota hyundai kia mazda bmw mercedes audi volkswagen tesla ford chevrolet honda nissan
skoda renault peugeot fiat vespa netflix spotify instagram tiktok youtube facebook whatsapp telegram onlyfans canon nikon gopro dji
super-pharm superpharm shufersal rami levy yochananof victory am:pm ampm castro fox golf honigman renuar bershka pull&bear
stradivarius massimo dutti lindt nespresso nescafe lavazza illy""".split()
GENERIC = set("el al red bull coca cola pizza hut burger king cafe greg jack daniels johnnie walker stella artois louis vuitton calvin klein "
              "ralph lauren victoria's secret turkish airlines rami levy massimo dutti united delta golf fox gap mac victory elite tempo "
              "mango dove monster camel booking visa bolt aroma tommy corona apple".split())   # plain words / halves of 2-word brands
BRANDS = (set(BRANDS) - GENERIC) | {"coca cola", "red bull", "burger king", "pizza hut", "johnnie walker", "jack daniels", "louis vuitton", "calvin klein",
                        "ralph lauren", "el al", "turkish airlines", "rami levy", "massimo dutti", "cafe greg"}
POLIT = re.compile(r"bring them home|hostage|kidnapped|free palestin|palestin|idf|hamas|hezbollah|zionis|intifada|netanyahu|bibi|"
                   r"protest|democracy|ceasefire|genocide|allah|jesus|christ|torah|messiah|mashiach|chabad|"
                   r"חטופ|הביתה|משיח|חב״ד", re.I)
PLATE = re.compile(r"(?<!\d)(\d{2,3}[-‐‑.· ]\d{2,3}[-‐‑.· ]\d{2,3})(?!\d)|(?<!\d)\d{7,8}(?!\d)")
ADDR = re.compile(r"\b(st\.?|street|str\.|rd\.?|road|ave\.?|avenue|blvd|boulevard|room|suite|apt|apartment|floor|passenger|"
                  r"boarding|seat|gate|booking|reservation|ticket|name|mr|mrs|ms)\b|רחוב|שדרות|חדר", re.I)
SPEED = {"20", "30", "40", "50", "60", "70", "80", "90", "100", "110", "120"}
PHONE = re.compile(r"(?:\+\d{1,3}[ -]?)?(?:\(?\d{2,4}\)?[ -]?)\d{3}[ -]?\d{3,4}\b")
FLIGHT = re.compile(r"\b[A-Z]{2}\s?\d{3,4}\b")
SCREEN_L = {"computer_monitor", "laptop", "phone", "television", "screenshot", "computer"}
SYMBOL_L = {"flag", "flagpole", "banner", "graffiti", "statue", "candlestick"}
PACK_L = {"bottle", "beer", "wine_bottle", "cigarette", "can", "trash_can"}

ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--f"); ap.add_argument("--video"); ap.add_argument("--label")
ap.add_argument("--s", type=float, default=0.0); ap.add_argument("--e", type=float); ap.add_argument("--every", type=float, default=0.5)
ap.add_argument("--write", action="store_true")
a = ap.parse_args()
P = os.path.abspath(a.project); E = plib.ebio(); PR = E.Project(P)
TD = os.path.join(P, "50_build/cache/privacy/text"); os.makedirs(TD, exist_ok=True)


def vision(path):
    import Vision
    from Foundation import NSURL
    h = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(path), None)
    rt = Vision.VNRecognizeTextRequest.alloc().init(); rt.setRecognitionLevel_(0); rt.setUsesLanguageCorrection_(False)
    try: rt.setAutomaticallyDetectsLanguage_(True)
    except Exception: pass
    rc = Vision.VNClassifyImageRequest.alloc().init()
    rh = Vision.VNDetectHumanRectanglesRequest.alloc().init()
    h.performRequests_error_([rt, rc, rh], None)
    texts = []
    for o in rt.results() or []:
        c = o.topCandidates_(1)[0]
        q = [o.topLeft(), o.topRight(), o.bottomRight(), o.bottomLeft()]
        texts.append({"s": str(c.string()), "conf": float(c.confidence()), "q": [[float(p.x), 1 - float(p.y)] for p in q]})
    labels = {str(c.identifier()): float(c.confidence()) for c in rc.results() or [] if c.confidence() >= 0.3}
    hum = []
    for o in rh.results() or []:
        b = o.boundingBox(); hum.append([b.origin.x, 1 - b.origin.y - b.size.height, b.size.width, b.size.height])
    return texts, labels, hum


def head_on(q):
    """quad (normalised, y down): text line roughly parallel to the frame and not foreshortened."""
    q = np.array(q); top = q[1] - q[0]; bot = q[2] - q[3]; lh = np.linalg.norm(q[3] - q[0]); rh = np.linalg.norm(q[2] - q[1])
    ang = abs(np.degrees(np.arctan2(top[1], top[0] + 1e-9)))
    return bool(ang < 20 and min(lh, rh) / (max(lh, rh) + 1e-9) > 0.6)


def classify(t, labels, hum, W, H):
    s = t["s"].strip(); low = s.lower(); q = np.array(t["q"]) * [W, H]
    hpx = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2 * 1080.0 / H
    ho = head_on(t["q"]); kinds = []
    words = re.findall(r"[\w'&-]+", low)
    if PLATE.search(s.replace("O", "0")) and t["conf"] >= 0.5: kinds.append("plate")
    # house / room number: a lone 1-4 digit token (speed-limit values excluded) -> agent decides
    if re.fullmatch(r"\d{1,4}[a-zA-Z]?", s) and t["conf"] >= 0.8 and hpx >= 15 and s not in SPEED: kinds.append("number_maybe")
    # Apple Vision has NO Hebrew: Hebrew signs come back as low-confidence garbage. Big unreadable text = a sign/logo the
    # agent must read by eye (shop names, bus companies, street plates).
    if t["conf"] < 0.5 and hpx >= 30: kinds.append("text_unreadable")
    if ADDR.search(s) or FLIGHT.search(s): kinds.append("address_ticket")
    if PHONE.search(s) and sum(ch.isdigit() for ch in s) >= 9 and t["conf"] >= 0.5: kinds.append("phone_number")
    if POLIT.search(s): kinds.append("religion_politics")
    if any(w in BRANDS for w in words) or any(b in low for b in BRANDS if " " in b): kinds.append("brand_known")
    elif ho and hpx >= 22 and 2 <= len(s) <= 20 and len(words) <= 3 and t["conf"] >= 0.8 and sum(ch.isalpha() for ch in s) >= 0.6 * len(s):
        kinds.append("logo_like")          # >= 2% of frame height (22px@1080), short, head-on: sign or logo -> agent decides
    cx, cy = q[:, 0].mean() / W, q[:, 1].mean() / H
    on_person = any(x < cx < x + w and y + 0.15 * h < cy < y + h for x, y, w, h in hum)
    if on_person and ("brand_known" in kinds or "logo_like" in kinds or hpx >= 15): kinds.append("on_clothing")
    if (labels.keys() & PACK_L) and ("brand_known" in kinds or "logo_like" in kinds): kinds.append("packaging")
    return kinds, round(float(hpx), 1), ho


def scan(video, s, e, label):
    info = plib.probe(video); W, H = info["w"], info["h"]; e = e if e is not None else info["dur"]
    step = max(1, int(round(info["fps"] * a.every))); tmp = os.path.join(tempfile.gettempdir(), "ebp_%d.jpg" % os.getpid())
    out = {"label": label, "video": video, "s": s, "e": e, "every": a.every, "samples": []}
    t0 = time.time()
    for i, t, f in plib.read_frames(video, s, e, step):
        cv2.imwrite(tmp, f, [cv2.IMWRITE_JPEG_QUALITY, 92])
        texts, labels, hum = vision(tmp)
        cands = []
        for tx in texts:
            kinds, hpx, ho = classify(tx, labels, hum, W, H)
            if kinds: cands.append({"s": tx["s"], "conf": round(tx["conf"], 2), "kinds": kinds, "h_px": hpx, "head_on": ho, "q": [[round(x, 4), round(y, 4)] for x, y in tx["q"]]})
        dense = len([tx for tx in texts if tx["conf"] > 0.5])
        scr = sorted(labels.keys() & SCREEN_L); sym = sorted(labels.keys() & SYMBOL_L)
        if (scr and dense >= 4) or (labels.get("screenshot", 0) > 0.3): cands.append({"s": "screen (%s, %d text lines)" % (",".join(scr), dense), "kinds": ["screen"], "h_px": 0, "head_on": None})
        elif scr: cands.append({"s": "screen? (%s)" % ",".join(scr), "kinds": ["screen_maybe"], "h_px": 0, "head_on": None})
        if sym: cands.append({"s": "symbol? (%s)" % ",".join(sym), "kinds": ["symbol_maybe"], "h_px": 0, "head_on": None})
        if "license_plate" in labels and not any("plate" in c["kinds"] for c in cands): cands.append({"s": "plate? (classifier)", "kinds": ["plate_maybe"], "h_px": 0, "head_on": None})
        row = {"t": round(t, 2), "labels": {k: round(v, 2) for k, v in labels.items() if k in SCREEN_L | SYMBOL_L | PACK_L | {"license_plate", "car", "sign", "billboards", "document", "ticket"}},
               "n_text": len(texts), "cands": cands}
        if cands:
            g = f.copy()
            for c in cands:
                if "q" in c: cv2.polylines(g, [np.round(np.array(c["q"]) * [W, H]).astype(np.int32)], True, (0, 0, 255), 3)
            fp = os.path.join(TD, "%s_%07.2f.jpg" % (label, t)); cv2.imwrite(fp, cv2.resize(g, (1280, int(1280 * H / W)))); row["frame"] = os.path.relpath(fp, P)
        out["samples"].append(row)
    out["sec"] = round(time.time() - t0, 1)
    # B35 (2026-11-22): one cache file per raw label MERGES scans of different ranges (a 2nd range used to overwrite the 1st)
    fp_ = os.path.join(P, "50_build/cache/privacy/%s.text.json" % label)
    out["spans"] = [[round(s, 2), round(e, 2)]]
    if os.path.exists(fp_):
        old = json.load(open(fp_))
        keep = [r for r in old.get("samples", []) if not (s - 1e-3 <= r["t"] <= e + 1e-3)]
        out["samples"] = sorted(keep + out["samples"], key=lambda r: r["t"])
        out["spans"] = sorted([sp for sp in old.get("spans", [[old.get("s", 0), old.get("e", 0)]]) if not (sp[0] >= s - 1e-3 and sp[1] <= e + 1e-3)] + out["spans"])
        out["s"], out["e"] = min(x[0] for x in out["spans"]), max(x[1] for x in out["spans"])
    json.dump(out, open(fp_, "w"), ensure_ascii=False, indent=0)
    n = sum(len(r["cands"]) for r in out["samples"])
    print("%s: %d samples, %d candidates, %.0fs" % (label, len(out["samples"]), n, out["sec"]))
    return out


def merge(scans):
    """group the same text (fuzzy: OCR variants like WHISKY/WHISHY/HISKY) of the same kind within 2 s -> one item with a span + frame"""
    import difflib
    items = []
    for sc in scans:
        open_ = []
        for r in sc["samples"]:
            for c in r["cands"]:
                norm = re.sub(r"\W+", "", c["s"].lower())
                hit = None
                for it in open_:
                    if it["kinds"] == c["kinds"] and r["t"] - it["t1"] <= 2.0 and (
                            norm in it["norm"] or it["norm"] in norm or difflib.SequenceMatcher(None, norm, it["norm"]).ratio() >= 0.7):
                        hit = it; break
                if hit is None:
                    hit = {"key": "%s|%s|%s@%.1f" % (sc["label"], "+".join(sorted(c["kinds"])), norm[:24], r["t"]), "atom": sc["label"], "text": c["s"],
                           "norm": norm, "kinds": c["kinds"], "t0": r["t"], "t1": r["t"], "h_px_max": 0, "head_on": False, "frame": r.get("frame")}
                    items.append(hit); open_.append(hit)
                hit["t1"] = r["t"]; hit["h_px_max"] = max(hit["h_px_max"], c["h_px"]); hit["head_on"] = hit["head_on"] or bool(c.get("head_on"))
                if len(c["s"]) > len(hit["text"]): hit["text"] = c["s"]; hit["norm"] = norm
    return items


if a.write:
    scans = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(P, "50_build/cache/privacy/*.text.json")))]
    dec = PR.load("30_elements/blur/privacy_decisions.json", default={"items": {}})["items"]
    items = merge(scans); cover = ", ".join("%s %s" % (s["label"], "+".join("%.0f-%.0fs" % tuple(sp) for sp in s.get("spans", [[s["s"], s["e"]]]))) for s in scans)

    def chk(cid, kid, label, pred, note):
        its = [dict(i, decision=dec.get(i["key"])) for i in items if pred(i)]
        open_ = [i for i in its if not i["decision"] or i["decision"].get("verdict") not in ("ok",)]
        unresolved = [i for i in open_ if not (i["decision"] and i["decision"].get("verdict") in ("drop", "cover", "blur") and i["decision"].get("done"))]
        # findings the agent made by eye (no OCR item): keys "manual|..." with "check": "<this check id>"
        man = [{"key": k_, "atom": k_.split("|")[1] if k_.count("|") >= 1 else "?", "text": v.get("why", ""), "kinds": ["manual"], "t0": None, "t1": None,
                "h_px_max": 0, "head_on": None, "frame": v.get("frame"), "decision": v} for k_, v in dec.items()
               if k_.startswith("manual|") and v.get("check") == kid and not (v.get("verdict") == "ok" or v.get("done"))]
        unresolved = unresolved + man
        res = "FAIL" if unresolved else "PASS"
        ev = "scanned: %s every %.1fs (Apple Vision OCR+classifier). %d candidates, %d confirmed ok by agent, %d unresolved (%d of them found by eye). %s" % (
            cover or "nothing", a.every, len(its), len(its) - len(open_), len(unresolved), len(man), note)
        return {"id": kid, "label": label, "result": res if scans else "FAIL", "evidence": ev if scans else "nothing scanned",
                "items": [{"atom": i["atom"], "raw_t": [i["t0"], i["t1"]], "problem": "%s: '%s' h=%spx head_on=%s" % ("+".join(i["kinds"]), i["text"][:40], i["h_px_max"], i["head_on"]),
                           "frame": i["frame"], "key": i["key"], "decision": i["decision"], "rule": rule_of(kid)} for i in unresolved][:150]}

    def rule_of(k): return {"k_brand_0": "r4/r5", "k_brand_1": "r4/r5", "k_brand_2": "r4/r5", "k_brand_3": "r37",
                            "k_private_0": "r108", "k_private_1": "r108", "k_private_2": "r109", "k_private_3": "r110", "k_private_4": "r110"}[k]
    LB = dict(zip(["k_brand_0", "k_brand_1", "k_brand_2", "k_brand_3"], E.required_checks("c_brand")))
    LP = dict(zip(["k_private_%d" % i for i in range(5)], E.required_checks("c_private")))
    big = lambda i: i["head_on"] and i["h_px_max"] >= 22
    brand = [
        chk("c_brand", "k_brand_0", LB["k_brand_0"], lambda i: "brand_known" in i["kinds"] and big(i) and "on_clothing" not in i["kinds"],
            "Logos WITHOUT letters are not detected: manual - agent looks at the saved frames + 1 frame / 2 s of every used shot."),
        chk("c_brand", "k_brand_1", LB["k_brand_1"], lambda i: ("logo_like" in i["kinds"] or "text_unreadable" in i["kinds"]) and "on_clothing" not in i["kinds"] and "packaging" not in i["kinds"],
            "logo_like = short head-on text >=22px@1080 (2% of height); shop names, signs - agent marks plain place names ok."),
        chk("c_brand", "k_brand_2", LB["k_brand_2"], lambda i: ("on_clothing" in i["kinds"] or "packaging" in i["kinds"]) and ("brand_known" in i["kinds"] or "logo_like" in i["kinds"]),
            "clothing = text inside a Vision human box below the head; packaging = bottle/can scene label + brand text."),
    ]
    # k_brand_3: explicit advertising in speech -> words.json
    if PR.exists("10_analysis/words.json"):
        W_ = PR.load("10_analysis/words.json"); ph = W_.get("phrases", [])
        ad = re.compile(r"promo ?code|use (my )?code|discount|sponsor|link in (my )?bio|affiliate|\b\d+% off", re.I)
        bad = [p for p in ph if ad.search(p.get("text", ""))]
        brand.append({"id": "k_brand_3", "label": LB["k_brand_3"], "result": "FAIL" if bad else "PASS",
                      "evidence": "words.json phrases %d scanned for ad patterns (promo code/discount/sponsor/link in bio/%% off); spoken brands alone are fine (r37)" % len(ph),
                      "items": [{"atom": p["id"], "problem": "explicit ad: " + p["text"][:80], "rule": "r37"} for p in bad]})
    else:
        brand.append({"id": "k_brand_3", "label": LB["k_brand_3"], "result": "NA", "evidence": "10_analysis/words.json not written yet - re-run --write after the analyst", "items": []})
    priv = [
        chk("c_private", "k_private_0", LP["k_private_0"], lambda i: "plate" in i["kinds"] or "plate_maybe" in i["kinds"],
            "plates OCR-readable only; plates a human can read but OCR cannot = manual on frames with car labels."),
        chk("c_private", "k_private_1", LP["k_private_1"], lambda i: "address_ticket" in i["kinds"] or "number_maybe" in i["kinds"], "street/room/ticket words, flight codes, lone 1-4 digit numbers (house/room numbers; speed limits excluded). Hebrew street plates are NOT readable by Vision (no Hebrew) = manual."),
        chk("c_private", "k_private_2", LP["k_private_2"], lambda i: "screen" in i["kinds"] or "screen_maybe" in i["kinds"], "screen = classifier label + >=4 text lines; agent checks for chats/names."),
        chk("c_private", "k_private_3", LP["k_private_3"], lambda i: "religion_politics" in i["kinds"] or "symbol_maybe" in i["kinds"],
            "MANUAL part: symbols without text (cross, star of David, crescent, yellow ribbon, hostage posters) - agent looks at frames."),
    ]
    if PR.exists("10_analysis/words.json"):
        ph = PR.load("10_analysis/words.json").get("phrases", [])
        bad = [p for p in ph if POLIT.search(p.get("text", ""))]
        priv.append({"id": "k_private_4", "label": LP["k_private_4"], "result": "FAIL" if bad else "PASS",
                     "evidence": "%d phrases scanned for political/religious keywords (agent judges if neutral)" % len(ph),
                     "items": [{"atom": p["id"], "problem": p["text"][:80], "rule": "r110"} for p in bad]})
    else:
        priv.append({"id": "k_private_4", "label": LP["k_private_4"], "result": "NA", "evidence": "10_analysis/words.json not written yet", "items": []})
    # ---- B34 (2026-11-22) brain checks k_ref_55 / 57 / 59 from the same scans
    def rows_in(pred): return [i for i in items if pred(i)]
    def undecided(its): return [i for i in its if not (dec.get(i["key"]) and (dec[i["key"]].get("verdict") == "ok" or dec[i["key"]].get("done")))]
    # k_ref_55: brand/logo of the location must not be head-on under a section title or the final card -> beats title/section/final
    titled = []
    try:
        st_ = PR.load("20_plan/story.json"); ed_ = PR.load("20_plan/edl.json"); W_ = PR.words()
        roles = {b["id"]: b.get("role") for b in st_.get("beats", [])}
        for c in ed_["clips"]:
            if roles.get(c.get("beat")) in ("title", "section", "final"):
                rs_, re_ = PR.clip_raw_range(c, W_); titled.append((c["id"], c["f"], rs_, re_, roles[c["beat"]]))
    except SystemExit: pass
    def under_title(i):
        return [t for t in titled if t[1] == i["atom"] and i["t0"] is not None and i["t0"] <= t[3] + 0.5 and i["t1"] >= t[2] - 0.5]
    b55 = undecided(rows_in(lambda i: ("brand_known" in i["kinds"] or "logo_like" in i["kinds"]) and big(i) and under_title(i)))
    unscanned = [t for t in titled if not any(sc["label"] == t[1] and any(sp[0] <= t[2] + 0.5 and sp[1] >= t[3] - 0.5 for sp in sc.get("spans", [[sc["s"], sc["e"]]])) for sc in scans)]
    brand.append({"id": "k_ref_55", "label": "Бренд локації не стоїть у лоб як титр розділу або фон фіналу.", "result": "FAIL" if (b55 or unscanned) else ("PASS" if titled else "NA"),
                  "evidence": ("title/section/final clips %s; head-on brand/logo candidates there: %d; not scanned: %s" % ([t[0] for t in titled], len(b55), [t[0] for t in unscanned])) if titled
                  else "no title/section/final beat clip in the EDL yet",
                  "items": [{"atom": i["atom"], "raw_t": [i["t0"], i["t1"]], "problem": "head-on '%s' under %s" % (i["text"][:40], under_title(i)[0][4]), "frame": i["frame"], "key": i["key"], "rule": "r4"} for i in b55] +
                           [{"atom": t[0], "problem": "%s %.1f-%.1f not scanned: scan_text.py --f %s --s %.1f --e %.1f" % (t[1], t[2], t[3], t[1], t[2], t[3])} for t in unscanned]})
    p57 = undecided(rows_in(lambda i: "phone_number" in i["kinds"] or "screen" in i["kinds"] or "screen_maybe" in i["kinds"]))
    priv.append({"id": "k_ref_57", "label": "Номери телефонів на техніці, екрани ноутбуків і застосунків у кадрі приховано.", "result": "FAIL" if p57 else "PASS",
                 "evidence": "scanned %s: phone-number OCR (>= 9 digits) + screen classifier candidates %d, undecided %d" % (cover or "nothing", len(rows_in(lambda i: "phone_number" in i["kinds"] or "screen" in i["kinds"] or "screen_maybe" in i["kinds"])), len(p57)),
                 "items": [{"atom": i["atom"], "raw_t": [i["t0"], i["t1"]], "problem": "+".join(i["kinds"]) + ": " + i["text"][:40], "frame": i["frame"], "key": i["key"], "rule": "r109"} for i in p57]})
    pl = rows_in(lambda i: "plate" in i["kinds"] or "plate_maybe" in i["kinds"])
    p59 = [i for i in pl if not (dec.get(i["key"]) and (dec[i["key"]].get("verdict") == "ok" or (dec[i["key"]].get("verdict") == "blur" and dec[i["key"]].get("done")) or dec[i["key"]].get("verdict") in ("drop", "cover")))]
    priv.append({"id": "k_ref_59", "label": "Номерні знаки машин розмиті на кожному кадрі, крім персональних номерів, що є змістом відео.", "result": "FAIL" if p59 else "PASS",
                 "evidence": "plate candidates %d (OCR regex + classifier) in %s; each needs blur done / drop / cover or ok (personal plate as content); open %d. Per-frame hold of a plate blur = c_face-style coverage of its B track" % (len(pl), cover or "nothing", len(p59)),
                 "items": [{"atom": i["atom"], "raw_t": [i["t0"], i["t1"]], "problem": "plate '%s' not blurred/decided" % i["text"][:30], "frame": i["frame"], "key": i["key"], "rule": "r108"} for i in p59]})
    for name, ch in (("c_brand", brand), ("c_private", priv)):
        v = PR.check(name, "shots(raw)", ch, coverage=[sc["label"] for sc in scans]); print(name, v)
        for c in ch: print("  %-11s %-4s %3d  %s" % (c["id"], c["result"], len(c["items"]), c["evidence"][:150]))
    sys.exit()

if a.video:
    scan(a.video, a.s, a.e, a.label or os.path.splitext(os.path.basename(a.video))[0][:20])
elif a.f:
    vid = os.path.join(P, "50_build/cache/proxy/%s.mp4" % a.f)
    scan(vid, a.s, a.e, a.label or a.f)
