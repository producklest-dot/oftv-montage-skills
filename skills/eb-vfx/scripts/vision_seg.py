"""Apple Vision person segmentation backends (pyobjc). Local, Neural Engine, no download.

seg_person(rgb uint8 HxWx3, quality="accurate") -> float32 alpha HxW (0..1) at the mask's native resolution
seg_instance(rgb) -> float32 alpha from VNGeneratePersonInstanceMaskRequest (macOS 14+), all instances merged
"""
import numpy as np
import Quartz
import Vision
from Foundation import NSData, NSDictionary

_QUAL = {"fast": 2, "balanced": 1, "accurate": 0}


def _cgimage(rgb):
    h, w, _ = rgb.shape
    rgba = np.dstack([rgb, np.full((h, w), 255, np.uint8)]).copy()
    data = NSData.dataWithBytes_length_(rgba.tobytes(), rgba.nbytes)
    prov = Quartz.CGDataProviderCreateWithCFData(data)
    cs = Quartz.CGColorSpaceCreateDeviceRGB()
    return Quartz.CGImageCreate(w, h, 8, 32, w * 4, cs, Quartz.kCGImageAlphaNoneSkipLast, prov, None, False,
                                Quartz.kCGRenderingIntentDefault)


def _pb_to_np(pb):
    Quartz.CVPixelBufferLockBaseAddress(pb, 1)
    try:
        w = Quartz.CVPixelBufferGetWidth(pb); h = Quartz.CVPixelBufferGetHeight(pb)
        bpr = Quartz.CVPixelBufferGetBytesPerRow(pb)
        fmt = Quartz.CVPixelBufferGetPixelFormatType(pb)
        base = Quartz.CVPixelBufferGetBaseAddress(pb)
        buf = base.as_buffer(bpr * h)
        if fmt == 0x4C303066:  # 'L00f' OneComponent32Float
            a = np.frombuffer(buf, np.float32).reshape(h, bpr // 4)[:, :w].copy()
        elif fmt == 0x4C303068:  # 'L00h' half
            a = np.frombuffer(buf, np.float16).reshape(h, bpr // 2)[:, :w].astype(np.float32)
        else:  # OneComponent8
            a = np.frombuffer(buf, np.uint8).reshape(h, bpr)[:, :w].astype(np.float32) / 255.0
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pb, 1)
    return a


def seg_person(rgb, quality="accurate"):
    req = Vision.VNGeneratePersonSegmentationRequest.alloc().initWithCompletionHandler_(None)
    req.setQualityLevel_(_QUAL[quality])
    req.setOutputPixelFormat_(0x4C303066)  # float32
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(_cgimage(rgb), NSDictionary.dictionary())
    ok, err = h.performRequests_error_([req], None)
    if not ok: raise RuntimeError(str(err))
    res = req.results()
    if not res: return np.zeros(rgb.shape[:2], np.float32)
    return _pb_to_np(res[0].pixelBuffer())


def seg_instance(rgb):
    req = Vision.VNGeneratePersonInstanceMaskRequest.alloc().initWithCompletionHandler_(None)
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(_cgimage(rgb), NSDictionary.dictionary())
    ok, err = h.performRequests_error_([req], None)
    if not ok: raise RuntimeError(str(err))
    res = req.results()
    if not res: return np.zeros(rgb.shape[:2], np.float32)
    obs = res[0]
    pb, err = obs.generateScaledMaskForImageForInstances_fromRequestHandler_error_(obs.allInstances(), h, None)
    if pb is None: raise RuntimeError(str(err))
    return _pb_to_np(pb)


def seg_foreground(rgb):
    """Generic salient-object mask (objects, animals, products - not only people). macOS 14+. Full image resolution."""
    req = Vision.VNGenerateForegroundInstanceMaskRequest.alloc().initWithCompletionHandler_(None)
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(_cgimage(rgb), NSDictionary.dictionary())
    ok, err = h.performRequests_error_([req], None)
    if not ok: raise RuntimeError(str(err))
    res = req.results()
    if not res: return np.zeros(rgb.shape[:2], np.float32)
    obs = res[0]
    pb, err = obs.generateScaledMaskForImageForInstances_fromRequestHandler_error_(obs.allInstances(), h, None)
    if pb is None: raise RuntimeError(str(err))
    return np.clip(_pb_to_np(pb), 0, 1)
