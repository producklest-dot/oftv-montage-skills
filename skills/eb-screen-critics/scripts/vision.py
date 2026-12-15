"""Apple Vision (on-device, Neural Engine) wrappers: OCR, faces, people, hands, salient objects, person matte.
Why Apple Vision: already part of macOS (no model download, nothing leaves the Mac), ~10x faster than easyocr on CPU,
and one framework gives every detector both critics need. Needs pyobjc-framework-Vision in the engine venv.
All boxes returned in PIXELS of the given frame, top-left origin: [x0, y0, x1, y1]."""
import numpy as np, cv2
import Vision, Quartz
from Foundation import NSData


def _handler(img_bgr):
    ok, buf = cv2.imencode(".png", img_bgr)   # png: no jpeg ringing around thin subtitle strokes
    data = NSData.dataWithBytes_length_(buf.tobytes(), len(buf))
    return Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)


def _box(bb, W, H):
    (x, y), (w, h) = bb.origin, bb.size          # normalized, bottom-left origin
    return [round(x * W, 1), round((1 - y - h) * H, 1), round((x + w) * W, 1), round((1 - y) * H, 1)]


def detect(img_bgr, ocr=True, faces=True, people=True, hands=True, salient=True, fast_ocr=False):
    H, W = img_bgr.shape[:2]
    h = _handler(img_bgr)
    reqs = {}
    if ocr:
        r = Vision.VNRecognizeTextRequest.alloc().init()
        r.setRecognitionLevel_(1 if fast_ocr else 0)       # 0 = accurate
        r.setUsesLanguageCorrection_(False)                 # we want what is burned in, not a spell-fixed guess
        r.setRecognitionLanguages_(["en-US"])
        r.setMinimumTextHeight_(0.012)
        reqs["ocr"] = r
    if faces: reqs["faces"] = Vision.VNDetectFaceRectanglesRequest.alloc().init()
    if people:
        r = Vision.VNDetectHumanRectanglesRequest.alloc().init(); r.setUpperBodyOnly_(False); reqs["people"] = r
    if hands:
        r = Vision.VNDetectHumanHandPoseRequest.alloc().init(); r.setMaximumHandCount_(4); reqs["hands"] = r
    if salient: reqs["salient"] = Vision.VNGenerateObjectnessBasedSaliencyImageRequest.alloc().init()
    ok, err = h.performRequests_error_(list(reqs.values()), None)
    out = {"w": W, "h": H}
    if "ocr" in reqs:
        L = []
        for o in reqs["ocr"].results() or []:
            c = o.topCandidates_(1)
            if not c: continue
            c = c[0]
            L.append({"t": str(c.string()), "c": round(float(c.confidence()), 3), "b": _box(o.boundingBox(), W, H)})
        out["text"] = L
    if "faces" in reqs:
        out["faces"] = [{"b": _box(o.boundingBox(), W, H), "c": round(float(o.confidence()), 3)} for o in reqs["faces"].results() or []]
    if "people" in reqs:
        out["people"] = [{"b": _box(o.boundingBox(), W, H), "c": round(float(o.confidence()), 3)} for o in reqs["people"].results() or []]
    if "hands" in reqs:
        HB = []
        for o in reqs["hands"].results() or []:
            pts, err = o.recognizedPointsForGroupKey_error_(Vision.VNRecognizedPointGroupKeyAll, None)
            xs, ys = [], []
            for k in (pts or {}):
                p = pts[k]
                if p.confidence() > 0.3: xs.append(p.location().x); ys.append(p.location().y)
            if len(xs) >= 5:
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                pad = 0.15 * max(x1 - x0, y1 - y0)   # joints sit inside the hand; pad to the skin outline
                HB.append({"b": [round((x0 - pad) * W, 1), round((1 - y1 - pad) * H, 1), round((x1 + pad) * W, 1), round((1 - y0 + pad) * H, 1)]})
        out["hands"] = HB
    if "salient" in reqs:
        S = []
        for o in reqs["salient"].results() or []:
            for so in o.salientObjects() or []:
                S.append({"b": _box(so.boundingBox(), W, H), "c": round(float(so.confidence()), 3)})
        out["salient"] = S
    return out


def person_mask(img_bgr, quality=1):
    """Person segmentation matte, float32 HxW in 0..1 (quality 0 fast, 1 balanced, 2 accurate)."""
    H, W = img_bgr.shape[:2]
    h = _handler(img_bgr)
    r = Vision.VNGeneratePersonSegmentationRequest.alloc().initWithCompletionHandler_(None)
    r.setQualityLevel_(quality)
    r.setOutputPixelFormat_(0x4C303066)   # kCVPixelFormatType_OneComponent32Float "L00f"
    h.performRequests_error_([r], None)
    res = r.results()
    if not res: return np.zeros((H, W), np.float32)
    pb = res[0].pixelBuffer()
    Quartz.CVPixelBufferLockBaseAddress(pb, 0)
    try:
        w, hh = Quartz.CVPixelBufferGetWidth(pb), Quartz.CVPixelBufferGetHeight(pb)
        bpr = Quartz.CVPixelBufferGetBytesPerRow(pb)
        base = Quartz.CVPixelBufferGetBaseAddress(pb)
        raw = base.as_buffer(bpr * hh)
        a = np.frombuffer(raw, dtype=np.float32).reshape(hh, bpr // 4)[:, :w].copy()
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pb, 0)
    return cv2.resize(a, (W, H), interpolation=cv2.INTER_LINEAR)
