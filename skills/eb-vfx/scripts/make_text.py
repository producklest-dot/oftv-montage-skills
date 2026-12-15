#!/usr/bin/env python3
"""make_text.py - TEST helper: render a big word as an RGBA PNG (fill/outline/glow). Real titles come from eb-motion's
renderer in the video's style pack; this exists so eb-vfx can be tested and so a quick placeholder can be judged.

  make_text.py "TEL AVIV" --out word.png [--font <ttf>] [--height 400] [--fill "#f4ead8"] [--outline "#000000" --outline-w 0]
               [--glow "#ff3d7f" --glow-r 0] [--tracking 0.02] [--outline-only]
"""
import argparse
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

LIB = "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/library/fonts"


def hexrgb(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def render(text, font, height, fill, outline, ow, glow, gr, tracking, outline_only):
    f = ImageFont.truetype(font, height)
    widths = [f.getbbox(ch)[2] - f.getbbox(ch)[0] if ch != " " else height * 0.3 for ch in text]
    pad = int(height * 0.4) + gr * 3 + ow * 2
    W = int(sum(widths) + tracking * height * len(text)) + 2 * pad; H = int(height * 1.35) + 2 * pad
    mask = Image.new("L", (W, H), 0); ol = Image.new("L", (W, H), 0)
    d, do = ImageDraw.Draw(mask), ImageDraw.Draw(ol)
    x = pad
    for ch, cw in zip(text, widths):
        if ch != " ":
            bx = f.getbbox(ch)[0]
            d.text((x - bx, pad), ch, font=f, fill=255)
            if ow: do.text((x - bx, pad), ch, font=f, fill=255, stroke_width=ow, stroke_fill=255)
        x += cw + tracking * height
    m = np.asarray(mask, np.float32) / 255; o = np.asarray(ol, np.float32) / 255 if ow else m
    rgb = np.zeros((H, W, 3), np.float32); a = np.zeros((H, W), np.float32)
    if gr:
        g = cv2.GaussianBlur(o, (0, 0), gr) * 1.6
        rgb += np.float32(hexrgb(glow))[None, None] * np.clip(g, 0, 1)[..., None]; a = np.maximum(a, np.clip(g * 0.85, 0, 1))
    if ow:
        ring = np.clip(o - (0 if outline_only else m), 0, 1) if not outline_only else np.clip(o - cv2.erode(m, np.ones((3, 3))) * 0 - m + m, 0, 1)
        rgb = rgb * (1 - o[..., None]) + np.float32(hexrgb(outline))[None, None] * o[..., None]; a = np.maximum(a, o)
    if not outline_only:
        rgb = rgb * (1 - m[..., None]) + np.float32(hexrgb(fill))[None, None] * m[..., None]; a = np.maximum(a, m)
    else:
        inner = cv2.erode(m, np.ones((max(3, ow), max(3, ow)), np.uint8))
        a = np.clip(a - inner * (1 - (np.clip(cv2.GaussianBlur(o, (0, 0), gr), 0, 1) if gr else 0)), 0, 1)
    ys, xs = np.nonzero(a > 0.01)
    return np.dstack([np.clip(rgb, 0, 255), a * 255]).astype(np.uint8)[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("text"); ap.add_argument("--out", required=True)
    ap.add_argument("--font", default=LIB + "/anton/Anton-Regular.ttf"); ap.add_argument("--height", type=int, default=400)
    ap.add_argument("--fill", default="#f4ead8"); ap.add_argument("--outline", default="#000000"); ap.add_argument("--outline-w", type=int, default=0)
    ap.add_argument("--glow", default="#ff3d7f"); ap.add_argument("--glow-r", type=int, default=0); ap.add_argument("--tracking", type=float, default=0.02)
    ap.add_argument("--outline-only", action="store_true")
    a = ap.parse_args()
    im = render(a.text, a.font, a.height, a.fill, a.outline, a.outline_w, a.glow, a.glow_r, a.tracking, a.outline_only)
    cv2.imwrite(a.out, cv2.cvtColor(im, cv2.COLOR_RGBA2BGRA)); print(a.out, im.shape)
