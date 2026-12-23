"""Synthetic SEM sample: nanoparticles on a substrate (secondary-electron-like contrast). NOT real micrographs.
4096x4096 px at 5 nm/px = 20.48 um square. Planted outliers (oversize / irregular agglomerates) have ground truth in a
sidecar JSON used only by tests."""
from __future__ import annotations

import json
import os

import cv2
import numpy as np

from ..config import DATA_DIR
from .sem_physics import PIXEL_NM

SEM_SAMPLE_VERSION = "v1"


def generate(seed: int = 11, size: int = 4096, n: int = 700):
    rng = np.random.default_rng(seed)
    low = cv2.resize(rng.random((64, 64)).astype(np.float32), (size, size), interpolation=cv2.INTER_CUBIC)
    grain = cv2.GaussianBlur(rng.random((size, size)).astype(np.float32), (0, 0), 1.2)
    img = 0.22 + 0.06 * low + 0.05 * (grain - 0.5)
    H = np.zeros((size, size), np.float32)
    shadow = np.zeros((size, size), np.float32)
    placed, truth = [], []

    def sphere(cx, cy, r, bright=1.0):
        half = int(r * 1.5) + 4
        y0, y1, x0, x1 = int(cy) - half, int(cy) + half + 1, int(cx) - half, int(cx) + half + 1
        if y0 < 0 or x0 < 0 or y1 > size or x1 > size:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        rr2 = (xx - cx) ** 2 + (yy - cy) ** 2
        inside = rr2 < r * r
        h = np.sqrt(np.clip(r * r - rr2, 0, None))
        cos_t = np.clip(h / r, 0.2, 1.0)
        edge = (1.0 / cos_t) ** 0.7                         # secondary-electron edge brightening
        light = 0.12 * ((xx - cx) * -0.7 + (yy - cy) * -0.7) / r
        sig = np.clip(0.30 + 0.28 * (edge - 1.0) + 0.45 * cos_t * 0.35 + light, 0, 1.0) * bright
        sub_h = H[y0:y1, x0:x1]
        upd = inside & (h > sub_h)
        img[y0:y1, x0:x1][upd] = sig[upd]
        sub_h[upd] = h[upd]
        shadow[y0:y1, x0:x1] = np.maximum(shadow[y0:y1, x0:x1], (rr2 < (r * 1.35) ** 2).astype(np.float32))

    def free(x, y, r):
        return all((x - px) ** 2 + (y - py) ** 2 > (r + pr + 3) ** 2 for px, py, pr in placed)

    margin = 120
    outliers = [("oversize", 62, 1), ("oversize", 55, 1), ("agglomerate", 20, 6), ("agglomerate", 18, 5), ("tiny_debris", 5, 1)]
    for kind, r, k in outliers:
        for _ in range(300):
            x, y = rng.integers(margin + 300, size - margin - 300, 2)
            if free(x, y, r * 2.6):
                placed.append((x, y, r * 2.6))
                if k == 1:
                    sphere(x, y, r)
                else:
                    for j in range(k):
                        a = rng.uniform(0, 6.28)
                        d = r * rng.uniform(0.6, 1.5)
                        sphere(x + d * np.cos(a), y + d * np.sin(a), r * rng.uniform(0.8, 1.15))
                truth.append(dict(kind=kind, x_um=float(x) * PIXEL_NM / 1000, y_um=float(y) * PIXEL_NM / 1000, radius_nm=r * PIXEL_NM))
                break
    count = 0
    while count < n:
        x, y = rng.integers(margin, size - margin, 2)
        r = float(np.clip(rng.lognormal(np.log(19), 0.18), 11, 32))
        if not free(x, y, r):
            continue
        placed.append((x, y, r))
        sphere(x, y, r, bright=float(rng.uniform(0.9, 1.05)))
        count += 1
    shadow = cv2.GaussianBlur(shadow, (0, 0), 6)
    img = np.clip(img - 0.10 * shadow * (H == 0), 0, 1)
    img = cv2.GaussianBlur(img, (0, 0), 0.7)
    return img.astype(np.float32), truth


def load_sem_sample():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    custom = os.getenv("MICROPILOT_SEM_IMAGE")
    if custom and os.path.exists(custom):
        im = cv2.imread(custom, cv2.IMREAD_UNCHANGED)
        if im.ndim == 3:
            im = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        im = im.astype(np.float32)
        im = (im - im.min()) / max(1e-6, im.max() - im.min())
        return cv2.resize(im, (4096, 4096), interpolation=cv2.INTER_CUBIC).astype(np.float32), [], f"user SEM image {custom}"
    npy = DATA_DIR / f"sem_sample_{SEM_SAMPLE_VERSION}.npy"
    side = DATA_DIR / f"sem_sample_{SEM_SAMPLE_VERSION}_truth.json"
    if npy.exists() and side.exists():
        return np.load(npy).astype(np.float32) / 65535.0, json.loads(side.read_text()), "synthetic SEM (cached)"
    img, truth = generate()
    np.save(npy, (img * 65535).astype(np.uint16))
    side.write_text(json.dumps(truth, indent=1))
    ov = cv2.resize((img * 255).clip(0, 255).astype(np.uint8), (768, 768), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(DATA_DIR / f"sem_sample_{SEM_SAMPLE_VERSION}_overview.png"), ov)
    return img, truth, "synthetic SEM (generated)"
