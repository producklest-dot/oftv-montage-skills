#!/usr/bin/env python3
"""cover.py - c_cover "Критик обкладинки". Measured: size 1920x1080, OCR at full size and at thumbnail 320 px wide,
text contrast (WCAG), text vs her person matte (behind / in front / beside, letters hidden), face size + sharpness,
AI/generator metadata (C2PA / IPTC trainedAlgorithmicMedia / tool names), match to her real footage when a source frame
or the project's proxies are given. Judgement (a LOOKING agent): cover_look.json questionnaire on cover_full.jpg,
cover_320.png (as a phone shows it) and cover_matte.jpg (red = her matte, boxes = text).

  python cover.py <project> [--cover 30_elements/cover/cover_A.jpg]
  python cover.py --cover FILE.jpg --out DIR [--theme "tel aviv israel travel"] [--source-frame frame.jpg]
"""
import argparse, json, os, re, sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

AI_MARKERS = [b"c2pa", b"jumbf", b"trainedAlgorithmicMedia", b"compositeWithTrainedAlgorithmicMedia", b"Made with Google AI",
              b"SynthID", b"xAI", b"Grok", b"Gemini", b"OpenAI", b"DALL", b"Midjourney", b"Firefly", b"Stable Diffusion", b"Imagen"]
QUESTIONS = [
    ("readable", "k_cover_0", "Title readable on cover_320.png (phone grid size)? yes/no"),
    ("theme", "k_cover_1", "Title is about THIS video (place / story), not generic? yes/no"),
    ("behind", "k_cover_2", "Title sits behind her (she covers 1-2 letters) and still reads? yes/no/not used"),
    ("pro_photo", "k_cover_3", "Looks like a pro photo of the real her, not AI (skin, hands, hair, background, light)? yes/no"),
    ("not_template", "k_cover_4", "Not a template (own idea, own type, not a stock layout)? yes/no"),
    ("strong", "k_cover_x0", "Model AND idea both strong (face/expression/pose + one clear idea)? yes/no"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?"); ap.add_argument("--cover"); ap.add_argument("--out"); ap.add_argument("--theme", default="")
    ap.add_argument("--source-frame")
    a = ap.parse_args()
    P = C.ebio.Project(a.target) if a.target and os.path.isdir(os.path.join(a.target, "10_analysis")) else None
    cover = a.cover or (P.path("30_elements/cover/cover_A.jpg") if P else None)
    if P and cover and not os.path.isabs(cover): cover = P.path(cover)
    if not cover or not os.path.exists(cover): raise SystemExit("no cover file")
    out = P.root if P else os.path.abspath(a.out or os.path.join(C.SCRATCH, "cover_" + os.path.splitext(os.path.basename(cover))[0]))
    ld = os.path.join(out, "40_checks", "cover_look"); os.makedirs(ld, exist_ok=True)
    L = dict(C.brain_checks("c_cover"))
    bgr = cv2.imread(cover); H, W = bgr.shape[:2]; rgb = bgr[..., ::-1].copy()
    sys.path.insert(0, C.EDITOR_TOOLS)
    import ebvision as vision   # shared Apple Vision helper (CONTRACTS v2)
    work = cv2.resize(bgr, (1920, 1080), interpolation=cv2.INTER_AREA) if (W, H) != (1920, 1080) else bgr
    d = vision.detect(work, ocr=True, faces=True, people=True, hands=False, salient=False)
    texts = [x for x in d.get("text", []) if x["c"] >= 0.3]
    th = cv2.resize(cv2.resize(work, (320, 180), interpolation=cv2.INTER_AREA), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    d320 = vision.detect(th, ocr=True, faces=False, people=False, hands=False, salient=False)
    t320 = [x for x in d320.get("text", []) if x["c"] >= 0.3]
    matte = vision.person_mask(work, quality=2)
    if matte.shape != (1080, 1920): matte = cv2.resize(matte, (1920, 1080), interpolation=cv2.INTER_LINEAR)
    m = matte > 0.5
    K = []
    words = lambda L_: {w.lower() for x in L_ for w in re.findall(r"[A-Za-z]{2,}", x["t"])}
    wf, w3 = words(texts), words(t320)
    # k_cover_0 readable (+ size)
    it0 = []
    if (W, H) != (1920, 1080): it0.append({"atom": "cover", "problem": "size %dx%d (OFTV 1920x1080)" % (W, H), "rule": "OFTV cover 1920x1080", "fix": "export 1920x1080", "route": "oftv-cover", "severity": "fail"})
    if not texts: it0.append({"atom": "cover", "problem": "no text found by OCR", "rule": "k_cover_0", "fix": "title must read", "route": "oftv-cover", "severity": "doubt"})
    import difflib
    kept = {w for w in wf if any(difflib.SequenceMatcher(None, w, v).ratio() >= 0.7 for v in w3)}   # OCR spelling noise on stylised type is not 'unreadable'
    if wf and len(kept) < 0.7 * len(wf):
        it0.append({"atom": "cover", "problem": "at 320 px wide OCR keeps %d of %d words (lost %s)" % (len(kept), len(wf), sorted(wf - kept)), "rule": "readable small", "fix": "bigger/bolder title, fewer words", "route": "oftv-cover", "severity": "fail"})
    con = []
    for x in texts:
        x0, y0, x1, y1 = [int(v) for v in x["b"]]
        box = work[max(0, y0):y1, max(0, x0):x1].reshape(-1, 3).astype(np.float32)
        if len(box) < 50: continue
        from sklearn.cluster import KMeans
        km = KMeans(2, n_init=3, random_state=0).fit(box); c0, c1 = km.cluster_centers_
        def lum(c):
            c = c[::-1] / 255.0; c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        r = (max(lum(c0), lum(c1)) + 0.05) / (min(lum(c0), lum(c1)) + 0.05)
        con.append({"text": x["t"], "ratio": round(float(r), 2), "h_px": y1 - y0, "h_at_320": round((y1 - y0) / 6.0, 1)})
        if r < 3.0: it0.append({"atom": "cover", "problem": "'%s' contrast %.1f:1" % (x["t"], r), "rule": "WCAG AA large text 3:1", "fix": "outline/shadow or other colour", "route": "oftv-cover", "severity": "fail"})
    K.append(C.check_row("k_cover_0", L["k_cover_0"], it0, "size %dx%d; OCR full %s; OCR@320 %s; contrast %s" % (W, H, [x["t"] for x in texts], [x["t"] for x in t320], con)))
    # k_cover_1 theme (keyword evidence, judgement by the agent)
    theme = set(re.findall(r"[a-z]{3,}", a.theme.lower()))
    if P and P.exists("10_analysis/words.json"):
        theme |= {(w.get("fix") or w["t"]).lower() for w in P.load("10_analysis/words.json")["words"] if set(w.get("flags") or []) & {"place", "name", "brand"}}
    hit = sorted(wf & theme)
    # k_cover_2 behind her
    rel = []
    for x in texts:
        x0, y0, x1, y1 = [int(v) for v in x["b"]]
        x0, y0 = max(0, x0), max(0, y0)
        bm = m[y0:y1, x0:x1]
        if bm.size == 0: continue
        ov = float(bm.mean())
        state = "beside"
        if ov > 0.02:
            box = work[y0:y1, x0:x1].astype(np.float32)
            out_px = box[~bm]; in_px = box[bm]
            if len(out_px) > 50 and len(in_px) > 20:
                from sklearn.cluster import KMeans
                km = KMeans(2, n_init=3, random_state=0).fit(out_px)
                border = np.concatenate([box[0], box[-1], box[:, 0], box[:, -1]]).mean(0)
                glyph = km.cluster_centers_[int(np.argmax([np.linalg.norm(c - border) for c in km.cluster_centers_]))]
                near = lambda px: float((np.linalg.norm(px - glyph, axis=1) < 40).mean())
                fo, fi = near(out_px), near(in_px)
                state = "behind" if fi < 0.35 * max(fo, 1e-6) else "in_front"
                rel.append({"text": x["t"], "overlap": round(ov, 3), "glyph_out": round(fo, 3), "glyph_in": round(fi, 3), "state": state}); continue
        rel.append({"text": x["t"], "overlap": round(ov, 3), "state": state})
    it2 = []
    for r in rel:
        if r["state"] == "in_front" and r["overlap"] > 0.05:
            it2.append({"atom": "cover", "problem": "'%s' is drawn ON her (%.0f%% of the box on her matte)" % (r["text"], 100 * r["overlap"]), "rule": "x_12 text behind the model, not on her", "fix": "put the title behind her matte", "route": "oftv-cover", "severity": "fail"})
        if r["state"] == "behind" and r["overlap"] > 0.35:
            it2.append({"atom": "cover", "problem": "'%s' hidden %.0f%% by her" % (r["text"], 100 * r["overlap"]), "rule": "x_12 (still readable)", "fix": "she covers 1-2 letters at most", "route": "oftv-cover", "severity": "fail"})
    if rel and not any(r["state"] == "behind" for r in rel):
        it2.append({"atom": "cover", "problem": "title not behind her (classic DUCK style: title behind the model)", "rule": "memory cover-depth-layering", "fix": "move/scale the title so she covers 1-2 letters", "route": "oftv-cover", "severity": "warn"})
    K.append(C.check_row("k_cover_2", L["k_cover_2"], it2, "text vs her matte: %s" % rel))
    # k_cover_3 real photo / not AI: metadata + footage match + face sharpness
    raw = open(cover, "rb").read()
    marks = sorted({mk.decode() for mk in AI_MARKERS if mk.lower() in raw.lower()})
    exif_model = re.findall(rb"(iPhone[ \w]{0,12}|Canon[ \w]{0,12}|SONY[ \w]{0,12})", raw[:65536])
    faces = d.get("faces", [])
    fs = []
    for f in faces:
        x0, y0, x1, y1 = [int(v) for v in f["b"]]
        roi = cv2.cvtColor(work[max(0, y0):y1, max(0, x0):x1], cv2.COLOR_BGR2GRAY)
        if roi.size: fs.append({"h_share": round((y1 - y0) / 1080, 3), "h_at_320": round((y1 - y0) / 6.0, 1), "sharp_lapvar": round(float(cv2.Laplacian(roi, cv2.CV_64F).var()), 1)})
    it3 = []
    if marks: it3.append({"atom": "cover", "problem": "generator/C2PA markers in the file: %s" % marks, "rule": "r118 she is never AI-generated (edit of her real photo allowed)", "fix": "agent: confirm it is an EDIT of her real frame (oftv-cover makes Grok/Flow edits); if her face/body were generated -> redo from her photo", "route": "oftv-cover", "severity": "doubt"})
    src_match = None
    if a.source_frame and os.path.exists(a.source_frame) and faces:
        s = cv2.imread(a.source_frame); s = cv2.resize(s, (1920, 1080))
        ds = vision.detect(s, ocr=False, faces=True, people=False, hands=False, salient=False).get("faces", [])
        if ds:
            def crop(img, b):
                x0, y0, x1, y1 = [int(v) for v in b]; return cv2.resize(cv2.cvtColor(img[max(0, y0):y1, max(0, x0):x1], cv2.COLOR_BGR2GRAY), (128, 128))
            A_, B_ = crop(work, faces[0]["b"]), crop(s, ds[0]["b"])
            src_match = round(float(cv2.matchTemplate(A_, B_, cv2.TM_CCOEFF_NORMED)[0, 0]), 3)
    K.append(C.check_row("k_cover_3", L["k_cover_3"], it3, "markers %s; camera tags %s; faces %s; source-frame face match %s" % (marks or "none", [e.decode(errors="ignore") for e in exif_model[:3]] or "none", fs, src_match),
                         manual="the agent compares her face/hands/hair on cover_full.jpg with 3 frames of the video (ffmpeg -ss) - same person, real skin texture, no extra fingers"))
    # k_cover_x0 strong (evidence)
    person_share = round(float(m.mean()), 3)
    # judgement merge
    lp = os.path.join(ld, "cover_look.json")
    look = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else {"schema": "cover-look/1", "made_by": "looking-agent", "cover": cover,
        "answers": {q: None for q, _, _ in QUESTIONS}, "reasons": {q: "" for q, _, _ in QUESTIONS}, "questions": {q: t for q, _, t in QUESTIONS}, "fix": ""}
    full = os.path.join(ld, "cover_full.jpg"); cv2.imwrite(full, work, [cv2.IMWRITE_JPEG_QUALITY, 92])
    p320 = os.path.join(ld, "cover_320.png"); cv2.imwrite(p320, cv2.resize(work, (320, 180), interpolation=cv2.INTER_AREA))
    vis = work.copy(); vis[m] = (0.55 * vis[m] + 0.45 * np.array([0, 0, 255])).astype(np.uint8)
    for x in texts:
        x0, y0, x1, y1 = [int(v) for v in x["b"]]; cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 255, 255), 3)
    for f in faces:
        x0, y0, x1, y1 = [int(v) for v in f["b"]]; cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 255, 0), 3)
    pm = os.path.join(ld, "cover_matte.jpg"); cv2.imwrite(pm, vis, [cv2.IMWRITE_JPEG_QUALITY, 85])
    look.update(files={"full": full, "thumb320": p320, "matte": pm}, measured={"ocr": [x["t"] for x in texts], "ocr_320": [x["t"] for x in t320],
                "theme_hits": hit, "person_share": person_share, "faces": fs, "text_vs_matte": rel, "markers": marks})
    json.dump(look, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    by = {r["id"]: r for r in K}
    for q, cid, _ in QUESTIONS:
        v, why = look["answers"].get(q), look["reasons"].get(q, "")
        auto = {"k_cover_1": "theme keyword hits %s (theme words %d)" % (hit, len(theme)), "k_cover_x0": "her matte %.0f%% of frame, faces %s" % (100 * person_share, fs),
                "k_cover_4": "no automatic measure"}.get(cid, "")
        row = by.get(cid); created = row is None
        if row is None:
            if v is None: row = C.check_row(cid, L[cid], [], "", na="looking agent has not answered (%s); measured: %s" % (lp, auto))
            else: row = C.check_row(cid, L[cid], [], "agent: %s - %s; %s" % (v, why, auto))
            K.append(row)
        if v is False or (isinstance(v, str) and v.lower() == "no"):
            row.setdefault("items", []).append({"atom": "cover", "problem": "agent: %s" % why, "rule": cid, "fix": look.get("fix", ""), "route": "oftv-cover", "severity": "fail"})
            row["result"] = "FAIL"
        elif v is not None and row["result"] != "FAIL" and not created:
            row["evidence"] += "; agent: %s - %s" % (v, why)
        elif v is None and row["result"] == "PASS" and cid in ("k_cover_0", "k_cover_2", "k_cover_3"):
            row["evidence"] += "; agent look pending"
    K.sort(key=lambda r: [q[1] for q in QUESTIONS].index(r["id"]) if r["id"] in [q[1] for q in QUESTIONS] else 99)
    v, p = C.write_check(out, "c_cover", "cover:" + os.path.basename(cover), K)
    print("c_cover", v, p)
    for k in K: print("  %-11s %-4s %s" % (k["id"], k["result"], k["evidence"][:150]))


if __name__ == "__main__":
    main()
