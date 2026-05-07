"""Image processing pipeline: crop -> resize -> tone -> binarize -> pack.

All functions are pure (no GUI, no IO) and operate on numpy arrays.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import cv2
import numpy as np


# ---------------------------------------------------------------------------
# Parameter container
# ---------------------------------------------------------------------------

@dataclass
class ProcessParams:
    target_w: int = 128
    target_h: int = 64
    # tone
    brightness: int = 0          # -100 .. +100
    contrast: float = 1.0        # 0.5 .. 2.0
    gamma: float = 1.0           # 0.3 .. 3.0
    invert: bool = False
    # binarize
    method: str = "threshold"    # "threshold" | "floyd" | "bayer"
    threshold: int = 128         # 0..255  (only for "threshold" + as bias for dithers)


# ---------------------------------------------------------------------------
# Crop / resize
# ---------------------------------------------------------------------------

def crop_bgr(frame: np.ndarray, x: int, y: int, w: int, h: int) -> np.ndarray:
    H, W = frame.shape[:2]
    x = max(0, min(x, W - 1))
    y = max(0, min(y, H - 1))
    w = max(1, min(w, W - x))
    h = max(1, min(h, H - y))
    return frame[y : y + h, x : x + w]


def to_gray_resized(bgr: np.ndarray, tw: int, th: int) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Use INTER_AREA for downscale (better for small OLED), INTER_LANCZOS4 for upscale
    if tw * th < gray.shape[0] * gray.shape[1]:
        interp = cv2.INTER_AREA
    else:
        interp = cv2.INTER_LANCZOS4
    return cv2.resize(gray, (tw, th), interpolation=interp)


# ---------------------------------------------------------------------------
# Tone mapping
# ---------------------------------------------------------------------------

def apply_tone(gray: np.ndarray, p: ProcessParams) -> np.ndarray:
    g = gray.astype(np.float32)
    # contrast around 128
    g = (g - 128.0) * float(p.contrast) + 128.0
    g += float(p.brightness)
    g = np.clip(g, 0, 255)

    if abs(p.gamma - 1.0) > 1e-3:
        g = 255.0 * np.power(g / 255.0, 1.0 / max(0.01, float(p.gamma)))
        g = np.clip(g, 0, 255)

    g = g.astype(np.uint8)

    if p.invert:
        g = 255 - g
    return g


# ---------------------------------------------------------------------------
# Binarization
# ---------------------------------------------------------------------------

def binarize_threshold(gray: np.ndarray, thr: int) -> np.ndarray:
    return (gray >= thr).astype(np.uint8) * 255


def binarize_floyd(gray: np.ndarray, thr: int = 128) -> np.ndarray:
    """Floyd-Steinberg error diffusion. thr acts as a bias (default 128)."""
    g = gray.astype(np.float32).copy()
    h, w = g.shape
    for y in range(h):
        for x in range(w):
            old = g[y, x]
            new = 255.0 if old >= thr else 0.0
            g[y, x] = new
            err = old - new
            if x + 1 < w:
                g[y, x + 1] += err * 7 / 16
            if y + 1 < h:
                if x > 0:
                    g[y + 1, x - 1] += err * 3 / 16
                g[y + 1, x] += err * 5 / 16
                if x + 1 < w:
                    g[y + 1, x + 1] += err * 1 / 16
    return np.clip(g, 0, 255).astype(np.uint8)


_BAYER_4 = np.array([
    [ 0,  8,  2, 10],
    [12,  4, 14,  6],
    [ 3, 11,  1,  9],
    [15,  7, 13,  5],
], dtype=np.float32)


def binarize_bayer(gray: np.ndarray, thr: int = 128) -> np.ndarray:
    h, w = gray.shape
    # tile 4x4 pattern, scaled to 0..255
    pattern = (_BAYER_4 + 0.5) * (255.0 / 16.0)
    # threshold offset around chosen thr (so slider still influences brightness)
    offset = thr - 128.0
    tile = np.tile(pattern, (h // 4 + 1, w // 4 + 1))[:h, :w] + offset
    return ((gray.astype(np.float32) > tile) * 255).astype(np.uint8)


def binarize(gray: np.ndarray, p: ProcessParams) -> np.ndarray:
    if p.method == "floyd":
        return binarize_floyd(gray, p.threshold)
    if p.method == "bayer":
        return binarize_bayer(gray, p.threshold)
    return binarize_threshold(gray, p.threshold)


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------

def process_frame(
    bgr: np.ndarray,
    crop_xywh: Tuple[int, int, int, int],
    p: ProcessParams,
) -> np.ndarray:
    """Returns a binary uint8 image (values 0 or 255) at p.target_w x p.target_h."""
    x, y, w, h = crop_xywh
    cropped = crop_bgr(bgr, x, y, w, h)
    gray = to_gray_resized(cropped, p.target_w, p.target_h)
    toned = apply_tone(gray, p)
    return binarize(toned, p)


# ---------------------------------------------------------------------------
# Packing for SSD1306-style display
# ---------------------------------------------------------------------------

def pack_horizontal_msb(binary: np.ndarray) -> bytes:
    """Pack 1bpp image into row-major bytes, 8 pixels per byte, MSB = leftmost.

    This is the most common convention for monochrome bitmaps used with
    Adafruit_GFX's drawBitmap() helper.

    binary: uint8 array with values 0 or 255, shape (H, W).
    Output length = H * ceil(W / 8).
    """
    if binary.dtype != np.uint8:
        binary = binary.astype(np.uint8)
    bits = (binary > 127).astype(np.uint8)
    h, w = bits.shape
    pad = (-w) % 8
    if pad:
        bits = np.concatenate([bits, np.zeros((h, pad), dtype=np.uint8)], axis=1)
    bits = bits.reshape(h, -1, 8)
    weights = np.array([128, 64, 32, 16, 8, 4, 2, 1], dtype=np.uint8)
    bytes_arr = (bits * weights).sum(axis=2).astype(np.uint8)
    return bytes_arr.tobytes()
