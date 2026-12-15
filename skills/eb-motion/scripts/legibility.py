"""legibility.py - ONE contrast definition for the maker (eb-motion readability guard) and the critic (eb-gfx-critics measure.py).

Round 3 (2026-11-22). The round-2 guard compared the sprite's fill colour with the MEAN plate luminance of a 480p box at one
frame; it passed "SAKURA" at 1.05:1 on a white wall. Now both sides measure the RENDERED composite (graphic over the real
plate, plate-match floor applied, matte applied for behind_model) on the actual pixels, over several frames of the hold:

  ink   = the glyph pixels of the line (maker: the text layer's own pixels whose colour = its fill; critic: the larger
          luminance cluster of the alpha > 0.85 pixels inside the OCR box of the graphic's alpha layer)
  ring  = composite pixels within 0.35 x line height around the glyphs (this INCLUDES the graphic's own soft shade / outline,
          i.e. what the eye sees right next to the letters)
  ratio = WCAG 2.x (L1 + 0.05) / (L2 + 0.05) between the median ink luminance and the ring luminance at the 80th percentile
          toward the ink (light ink: the brightest fifth of the ring decides; dark ink: the darkest fifth)
  limit = 4.5:1 for small text, 3:1 for display text (cap height >= 34 px at 1080p, ~ WCAG "large" scaled to a 1080p frame
          watched on a phone) - per frame; the line's verdict = its worst hold frame (10th percentile over >= 5 frames).
"""
import numpy as np, cv2

SMALL_MIN = 4.5
LARGE_MIN = 3.0
DISPLAY_CAP_1080 = 34.0


def rel_lum(rgb01):
    c = np.clip(np.asarray(rgb01, np.float64), 0, 1)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return lin[..., 0] * 0.2126 + lin[..., 1] * 0.7152 + lin[..., 2] * 0.0722


def wcag(l1, l2):
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def limit_for(cap_px_1080):
    return LARGE_MIN if cap_px_1080 >= DISPLAY_CAP_1080 else SMALL_MIN


def glyph_contrast(comp01, ink_mask, line_h_px, ring_frac=0.35, min_px=12):
    """comp01: HxWx3 float composite 0..1; ink_mask: bool HxW glyph pixels; line_h_px: line height in THIS image's px.
    -> dict(ratio, ink_L, ring_L, n_ink, n_ring) or None when too few pixels."""
    ink = ink_mask.astype(np.uint8)
    if int(ink.sum()) < min_px: return None
    r = max(3, int(round(line_h_px * ring_frac)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    near = cv2.dilate(ink, np.ones((3, 3), np.uint8))
    ring = (cv2.dilate(ink, k) > 0) & (near == 0)
    if int(ring.sum()) < min_px: return None
    L = rel_lum(comp01)
    li = float(np.median(L[ink > 0])); lr = L[ring]
    lb = float(np.percentile(lr, 80)) if li >= float(np.median(lr)) else float(np.percentile(lr, 20))
    return {"ratio": round(wcag(li, lb), 2), "ink_L": round(li, 4), "ring_L": round(lb, 4), "n_ink": int(ink.sum()), "n_ring": int(ring.sum())}


def ink_candidates(rgb01, alpha, box=None):
    """Critic side, round 3b: both luminance clusters of the alpha > 0.9 pixels (fill vs light-wrap / contact-shadow edge);
    the caller scores both and keeps the one the eye reads as the letter (the higher contrast). The 'larger cluster' rule
    picked the light-wrapped edges of thin dark text and under-read it 2x vs the maker."""
    m = alpha > 0.9
    if box is not None:
        x0, y0, x1, y1 = [int(v) for v in box]; bm = np.zeros_like(m); bm[max(0, y0):y1, max(0, x0):x1] = True; m &= bm
    if m.sum() < 12: return [m]
    L = rel_lum(rgb01)[m]; lo, hi = np.percentile(L, 10), np.percentile(L, 90)
    if hi - lo < 0.08: return [m]
    thr = (lo + hi) / 2; ys, xs = np.nonzero(m); out = []
    for keep in (L >= thr, L < thr):
        o = np.zeros_like(m); o[ys[keep], xs[keep]] = True; out.append(o)
    return out


def ink_from_alpha(rgb01, alpha, box=None):
    """Critic side: glyph pixels of a text box from the graphic's own RGBA (alpha > 0.85, the larger of two luminance
    clusters = the fill; the smaller is the contact shadow / outline)."""
    m = alpha > 0.85
    if box is not None:
        x0, y0, x1, y1 = [int(v) for v in box]; bm = np.zeros_like(m); bm[max(0, y0):y1, max(0, x0):x1] = True; m &= bm
    if m.sum() < 12: return m
    L = rel_lum(rgb01)[m]
    lo, hi = np.percentile(L, 10), np.percentile(L, 90)
    if hi - lo < 0.08: return m
    thr = (lo + hi) / 2
    light = L >= thr
    keep = light if light.sum() >= (~light).sum() else ~light
    out = np.zeros_like(m); ys, xs = np.nonzero(m); out[ys[keep], xs[keep]] = True
    return out
