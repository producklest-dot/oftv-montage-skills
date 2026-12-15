"""BiRefNet-lite foreground matting (torch, MPS). Weights: ~/Apps/_resources/models/birefnet_lite (ZhengPeng7/BiRefNet_lite, MIT).
Salient-object matte, NOT person-specific: it also keeps objects she holds and sometimes furniture -> intersect with a person mask.
"""
import os
import numpy as np
import torch

MODEL_DIR = "/Volumes/CLAUDE/2_Apps/_resources/models/birefnet_lite"
_M = {}


def _model():
    if "m" not in _M:
        from transformers import AutoModelForImageSegmentation
        dev = "mps" if torch.backends.mps.is_available() else "cpu"
        m = AutoModelForImageSegmentation.from_pretrained(MODEL_DIR, trust_remote_code=True, local_files_only=True)
        m.to(dev).eval()
        if dev == "mps": m.half()
        _M["m"], _M["dev"] = m, dev
    return _M["m"], _M["dev"]


def seg(rgb, size=1024):
    """rgb uint8 HxWx3 -> float32 alpha (size x size*aspect is NOT kept: model runs square, result resized by caller)."""
    import cv2
    m, dev = _model()
    x = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    x = (x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    t = torch.from_numpy(x.transpose(2, 0, 1))[None].to(dev)
    if dev == "mps": t = t.half()
    with torch.no_grad():
        p = m(t)[-1].sigmoid()[0, 0].float().cpu().numpy()
    return p
