"""Synthetic high-resolution fluorescence-like sample (4096x4096 px, 0.25 um/px = 1024 um square).

This is a *procedurally generated* sample, NOT real biological data. A handful of planted
morphological outliers give the investigation scenario something measurable to find. The planted
ground truth is written to a sidecar JSON used only by tests/evaluation, never by the agents.
A user-supplied image can replace it via MICROPILOT_SAMPLE_IMAGE.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import cv2
import numpy as np

from ..config import DATA_DIR

SAMPLE_PX = 4096
PIXEL_UM = 0.25
SAMPLE_UM = SAMPLE_PX * PIXEL_UM  # 1024
SAMPLE_VERSION = "v2"


def _smooth_noise(rng, size, scale):
    small = rng.random((max(2, size // scale), max(2, size // scale))).astype(np.float32)
    return cv2.resize(small, (size, size), interpolation=cv2.INTER_CUBIC)


def _blob(rng, r, a_ratio=1.0, angle=0.0, lobes=1, intensity=0.55, texture=0.12):
    """Return (patch, cx, cy) rendering one cell nucleus onto a local patch."""
    half = int(r * max(1.0, a_ratio) * 2.2) + 6
    n = 2 * half + 1
    yy, xx = np.mgrid[-half:half + 1, -half:half + 1].astype(np.float32)
    ca, sa = np.cos(angle), np.sin(angle)
    xr, yr = xx * ca + yy * sa, -xx * sa + yy * ca
    field = np.zeros((n, n), np.float32)
    if lobes == 1:
        d = np.sqrt((xr / (r * a_ratio)) ** 2 + (yr / r) ** 2)
        field = np.clip(1.0 - d, 0, 1) ** 0.35
    else:  # fragmented / multi-lobed nucleus: several separated lobes
        for k in range(lobes):
            ang = 2 * np.pi * k / lobes + 0.7
            off = r * 0.95
            cx, cy = off * np.cos(ang), off * np.sin(ang)
            rr = r * 0.62
            d = np.sqrt(((xr - cx) / rr) ** 2 + ((yr - cy) / rr) ** 2)
            field = np.maximum(field, np.clip(1.0 - d, 0, 1) ** 0.35)
    tex = cv2.resize(rng.random((9, 9)).astype(np.float32), (n, n), interpolation=cv2.INTER_CUBIC)
    patch = intensity * field * (1.0 - texture + 2 * texture * tex)
    # nucleoli: a few brighter spots
    mask = field > 0.6
    for _ in range(2):
        px, py = rng.integers(half - r // 2, half + r // 2, 2)
        cv2.circle(patch, (int(px), int(py)), max(2, int(r * 0.13)), float(intensity * 1.25), -1)
    patch *= (field > 0.02)
    # dim cytoplasmic halo
    halo = cv2.GaussianBlur((field > 0.02).astype(np.float32), (0, 0), r * 0.35) * intensity * 0.12
    return np.maximum(patch, halo), half


def generate(seed: int = 7, size: int = SAMPLE_PX, n_cells: int = 620):
    rng = np.random.default_rng(seed)
    img = np.zeros((size, size), np.float32)
    bg = 0.025 + 0.02 * _smooth_noise(rng, size, 512)
    placed: list[tuple[float, float, float]] = []
    truth: list[dict] = []

    def free(x, y, r):
        return all((x - px) ** 2 + (y - py) ** 2 > (1.25 * (r + pr)) ** 2 for px, py, pr in placed)

    def place(x, y, r, **kw):
        patch, half = _blob(rng, r, **kw)
        y0, x0 = int(y) - half, int(x) - half
        ys, xs = max(0, y0), max(0, x0)
        ye, xe = min(size, y0 + patch.shape[0]), min(size, x0 + patch.shape[1])
        sub = patch[ys - y0: ye - y0, xs - x0: xe - x0]
        img[ys:ye, xs:xe] = np.maximum(img[ys:ye, xs:xe], sub)

    margin = 120
    planted = [  # kind, radius px, kwargs
        ("giant_nucleus", 50, dict(a_ratio=1.1, intensity=0.55)),
        ("giant_nucleus", 46, dict(a_ratio=1.0, intensity=0.5)),
        ("elongated", 22, dict(a_ratio=3.4, angle=0.6, intensity=0.55)),
        ("elongated", 20, dict(a_ratio=3.8, angle=2.1, intensity=0.5)),
        ("hyperintense", 22, dict(intensity=1.0, texture=0.05)),
        ("hyperintense", 24, dict(intensity=1.0, texture=0.05)),
        ("fragmented", 30, dict(lobes=3, intensity=0.6)),
        ("fragmented", 28, dict(lobes=4, intensity=0.6)),
    ]
    for kind, r, kw in planted:
        for _ in range(200):
            x, y = rng.integers(margin + 200, size - margin - 200, 2)
            if free(x, y, r * 1.5):
                placed.append((x, y, r * 1.5))
                place(x, y, r, **kw)
                truth.append(dict(kind=kind, x_um=float(x) * PIXEL_UM, y_um=float(y) * PIXEL_UM, radius_px=r))
                break
    count = 0
    while count < n_cells:
        x, y = rng.integers(margin, size - margin, 2)
        r = float(rng.normal(22, 2.6))
        r = float(np.clip(r, 16, 29))
        if not free(x, y, r):
            continue
        placed.append((x, y, r))
        inten = float(np.clip(rng.normal(0.52, 0.07), 0.3, 0.72))
        place(x, y, r, a_ratio=float(rng.uniform(1.0, 1.25)), angle=float(rng.uniform(0, np.pi)), intensity=inten)
        count += 1
    # a little debris / fibres (non-cell structures)
    for _ in range(40):
        x, y = rng.integers(0, size, 2)
        ang = rng.uniform(0, np.pi)
        l = int(rng.integers(30, 120))
        cv2.line(img, (int(x), int(y)), (int(x + l * np.cos(ang)), int(y + l * np.sin(ang))), 0.12, 2)
    img = cv2.GaussianBlur(img, (0, 0), 0.8)
    img = np.clip(img + bg, 0, 1.0).astype(np.float32)
    return img, truth


def load_sample() -> tuple[np.ndarray, list[dict], str]:
    """Return (sample float32 [0,1], planted truth, source description). Cached on disk."""
    custom = os.getenv("MICROPILOT_SAMPLE_IMAGE")
    if custom and Path(custom).exists():
        im = cv2.imread(custom, cv2.IMREAD_UNCHANGED)
        if im.ndim == 3:
            im = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        im = im.astype(np.float32)
        im = (im - im.min()) / max(1e-6, im.max() - im.min())
        im = cv2.resize(im, (SAMPLE_PX, SAMPLE_PX), interpolation=cv2.INTER_CUBIC)
        return im.astype(np.float32), [], f"user image {custom}"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    npy = DATA_DIR / f"sample_{SAMPLE_VERSION}.npy"
    side = DATA_DIR / f"sample_{SAMPLE_VERSION}_truth.json"
    if npy.exists() and side.exists():
        return np.load(npy).astype(np.float32) / 65535.0, json.loads(side.read_text()), "synthetic (cached)"
    img, truth = generate()
    np.save(npy, (img * 65535).astype(np.uint16))
    side.write_text(json.dumps(truth, indent=1))
    ov = cv2.resize((img * 255 * 1.6).clip(0, 255).astype(np.uint8), (768, 768), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(DATA_DIR / f"sample_{SAMPLE_VERSION}_overview.png"), ov)
    return img, truth, "synthetic (generated)"
