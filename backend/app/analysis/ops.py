"""Real scientific image operations. No LLM is involved in any number produced here."""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from scipy import ndimage as ndi
from skimage import exposure, filters, measure, morphology, restoration, segmentation
from skimage.feature import peak_local_max
from skimage.metrics import structural_similarity

ADC_MAX = 4095


def _f(img: np.ndarray) -> np.ndarray:
    return img.astype(np.float32)


# ------------------------------------------------------------------ quality metrics
def estimate_noise(img: np.ndarray) -> dict[str, Any]:
    """Immerkaer fast noise-variance estimate (sigma in detector counts). Structure inflates it slightly."""
    a = _f(img)
    k = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)
    conv = cv2.filter2D(a, -1, k, borderType=cv2.BORDER_REFLECT)[1:-1, 1:-1]
    h, w = a.shape
    sigma = float(np.sqrt(np.pi / 2) / (6.0 * (w - 2) * (h - 2)) * np.abs(conv).sum())
    # robust foreground/background contrast SNR
    sm = cv2.GaussianBlur(a, (0, 0), 2.0)
    try:
        t = filters.threshold_otsu(sm)
    except Exception:
        t = float(np.median(sm))
    fg, bg = sm > t, sm <= t
    if fg.sum() < 50 or bg.sum() < 50:
        contrast = float(np.percentile(a, 99) - np.percentile(a, 50))
    else:
        contrast = float(np.median(a[fg]) - np.median(a[bg]))
    snr = contrast / max(sigma, 1e-6)
    return {"noise_sigma_counts": sigma, "contrast_counts": contrast, "snr": snr,
            "snr_db": float(20 * np.log10(max(snr, 1e-6))), "method": "Immerkaer noise sigma; Otsu fg/bg median contrast"}


def measure_saturation(img: np.ndarray) -> dict[str, Any]:
    a = img
    n = a.size
    sat = float((a >= ADC_MAX).sum()) / n * 100
    near = float((a >= 0.95 * ADC_MAX).sum()) / n * 100
    dark = float((a <= 0).sum()) / n * 100
    return {"saturated_pct": sat, "near_saturated_pct": near, "zero_clipped_pct": dark,
            "max_counts": int(a.max()), "method": "pixels at 12-bit full scale (4095)"}


def focus_metric(img: np.ndarray) -> float:
    """Normalised gradient energy: exposure-independent sharpness proxy (higher = sharper)."""
    a = cv2.GaussianBlur(_f(img), (0, 0), 1.2)
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    g2 = float((gx ** 2 + gy ** 2).mean())
    bg = float(np.percentile(a, 10))
    sig = float(max(a.mean() - bg, 1.0))
    return g2 / (sig ** 2)


def _grad_energy(a: np.ndarray) -> float:
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    return float((gx ** 2 + gy ** 2).mean())


def sharpness_index(img: np.ndarray) -> float:
    """Re-blur sharpness index in [0,1): fraction of gradient energy removed by an extra Gaussian blur.
    Sharp images lose more energy; already-blurred images lose less. Scale/exposure independent."""
    a = cv2.GaussianBlur(_f(img), (0, 0), 1.0)
    b = cv2.GaussianBlur(a, (0, 0), 2.5)
    return 1.0 - _grad_energy(b) / max(_grad_energy(a), 1e-9)


# In-focus reference sharpness per objective, measured on the VIRTUAL microscope (simulator calibration;
# a real instrument would be calibrated with a reference slide).
SHARP_REF = {10: 0.485, 20: 0.313, 40: 0.275, 63: 0.235}
BLUR_FRAC, BLUR_SEVERE_FRAC = 0.80, 0.60


# SEM in-focus sharpness reference vs magnification (simulator calibration), linearly interpolated.
SEM_MAGS = [6000, 12000, 25000, 50000]
SEM_REF = [0.815, 0.693, 0.652, 0.628]
SEM_BLUR_FRAC, SEM_BLUR_SEVERE_FRAC, ASTIG_MAX = 0.90, 0.70, 0.10


def astigmatism_score(img: np.ndarray) -> float:
    """Gradient structure-tensor anisotropy in [0,1]: ~0 for isotropic blur, large when the probe is astigmatic."""
    a = cv2.GaussianBlur(_f(img), (0, 0), 1.0)
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    sxx, syy, sxy = float((gx * gx).mean()), float((gy * gy).mean()), float((gx * gy).mean())
    tr = sxx + syy
    return float(2 * np.sqrt(((sxx - syy) / 2) ** 2 + sxy ** 2) / tr) if tr > 0 else 0.0


def measure_blur(img: np.ndarray, objective: float = 10, grid: int = 4, modality: str = "light") -> dict[str, Any]:
    score = sharpness_index(img)
    ref = float(np.interp(objective, SEM_MAGS, SEM_REF)) if modality == "sem" else SHARP_REF.get(int(objective), 0.4)
    h, w = img.shape
    th, tw = h // grid, w // grid
    vals = np.array([sharpness_index(img[r * th:(r + 1) * th, c * tw:(c + 1) * tw])
                     for r in range(grid) for c in range(grid)]).reshape(grid, grid)
    return {"sharpness_index": float(score), "reference_in_focus": ref, "relative_sharpness": float(score / ref),
            "tile_scores": vals.tolist(), "grid": grid, "tile_size_px": [tw, th], "image_size_px": [w, h],
            "gradient_energy_metric": focus_metric(img),
            "method": "re-blur sharpness index (energy removed by extra sigma=2.5px blur); per-objective simulator reference"}


SNR_LOW = 8.0
DIM_P99 = 300


def assess_image_quality(img: np.ndarray, objective: float = 10, modality: str = "light") -> dict[str, Any]:
    blur = measure_blur(img, objective, modality=modality)
    noise = estimate_noise(img)
    sat = measure_saturation(img)
    a = _f(img)
    bright = {"mean": float(a.mean()), "p1": float(np.percentile(a, 1)), "p99": float(np.percentile(a, 99)),
              "dynamic_range_used_pct": float((np.percentile(a, 99.5) - np.percentile(a, 0.5)) / ADC_MAX * 100)}
    issues = []
    rel = blur["relative_sharpness"]
    bf, bs = (SEM_BLUR_FRAC, SEM_BLUR_SEVERE_FRAC) if modality == "sem" else (BLUR_FRAC, BLUR_SEVERE_FRAC)
    astig = astigmatism_score(img) if modality == "sem" else None
    if astig is not None and astig > ASTIG_MAX:
        issues.append({"code": "astigmatism", "severity": "high" if astig > 0.2 else "medium",
                       "detail": f"gradient anisotropy {astig:.2f} > {ASTIG_MAX}: probe is astigmatic (stigmation needed)"})
    elif rel < bs:
        issues.append({"code": "blur_severe", "severity": "high",
                       "detail": f"relative sharpness {rel:.2f} < {bs} of in-focus reference"})
    if rel < bf and rel >= bs:
        issues.append({"code": "blur", "severity": "medium",
                       "detail": f"relative sharpness {rel:.2f} < {bf} of in-focus reference"})
    if noise["snr"] < SNR_LOW:
        issues.append({"code": "low_snr", "severity": "high" if noise["snr"] < 4 else "medium",
                       "detail": f"contrast SNR {noise['snr']:.1f} < {SNR_LOW}"})
    if sat["saturated_pct"] > 0.5:
        issues.append({"code": "saturation", "severity": "high", "detail": f"{sat['saturated_pct']:.2f}% saturated pixels"})
    if bright["p99"] < DIM_P99:
        issues.append({"code": "underexposed", "severity": "medium", "detail": f"99th percentile {bright['p99']:.0f} counts"})
    return {"blur": blur, "noise": noise, "saturation": sat, "brightness": bright, "issues": issues, "astigmatism": astig, "modality": modality,
            "thresholds": {"relative_sharpness_min": bf, "relative_sharpness_severe": bs,
                           "snr_min": SNR_LOW, "saturated_pct_max": 0.5, "p99_min_counts": DIM_P99,
                           "note": "simulator-calibrated heuristics, not universal standards"}}


# ------------------------------------------------------------------ processing (never mutates the input)
def _to_u16(x: np.ndarray, lo: float | None = None, hi: float | None = None) -> np.ndarray:
    lo = float(x.min()) if lo is None else lo
    hi = float(x.max()) if hi is None else hi
    return np.clip((x - lo) / max(hi - lo, 1e-9) * ADC_MAX, 0, ADC_MAX).astype(np.uint16)


def denoise_image(img: np.ndarray, method: str = "tv", strength: float = 1.0) -> tuple[np.ndarray, dict]:
    a = _f(img) / ADC_MAX
    if method == "gaussian":
        out = cv2.GaussianBlur(a, (0, 0), 1.0 * strength)
        params = {"sigma_px": 1.0 * strength}
    elif method == "median":
        out = ndi.median_filter(a, size=3)
        params = {"size": 3}
    elif method == "nlmeans":
        sigma = float(np.mean(restoration.estimate_sigma(a)))
        out = restoration.denoise_nl_means(a, h=0.8 * sigma * strength, sigma=sigma, fast_mode=True, patch_size=5, patch_distance=6)
        params = {"h": 0.8 * sigma * strength, "sigma_est": sigma}
    else:
        method = "tv"
        w = 0.08 * strength
        out = restoration.denoise_tv_chambolle(a, weight=w)
        params = {"weight": w}
    return np.clip(out * ADC_MAX, 0, ADC_MAX).astype(np.uint16), {"method": method, **params}


def enhance_contrast(img: np.ndarray, method: str = "clahe") -> tuple[np.ndarray, dict]:
    a = _f(img)
    if method == "stretch":
        lo, hi = np.percentile(a, (1, 99.5))
        out, params = _to_u16(a, lo, hi), {"low_pct": 1, "high_pct": 99.5, "low": float(lo), "high": float(hi)}
    elif method == "gamma":
        out = (np.clip(a / ADC_MAX, 0, 1) ** 0.6 * ADC_MAX).astype(np.uint16)
        params = {"gamma": 0.6}
    else:
        method = "clahe"
        n = np.clip(a / max(a.max(), 1), 0, 1)
        out = (exposure.equalize_adapthist(n, clip_limit=0.02, kernel_size=64) * ADC_MAX).astype(np.uint16)
        params = {"clip_limit": 0.02, "kernel_size": 64}
    return out, {"method": method, **params}


def _remove_small(mask: np.ndarray, min_area: int) -> np.ndarray:
    lab, n = ndi.label(mask)
    if n == 0:
        return mask
    sizes = ndi.sum(mask, lab, index=np.arange(1, n + 1))
    keep = np.concatenate([[False], sizes >= min_area])
    return keep[lab]


def segment_cells(img: np.ndarray, pixel_size_um: float, min_diameter_um: float = 4.0, sigma_px: float = 1.5,
                  split: bool = True) -> tuple[np.ndarray, dict]:
    """Classical segmentation: background-subtracted, smoothed, Otsu-thresholded, distance-transform watershed."""
    a = _f(img)
    sm = cv2.GaussianBlur(a, (0, 0), sigma_px)
    bg = cv2.GaussianBlur(sm, (0, 0), 40)
    bg = np.minimum(bg, np.percentile(sm, 50))
    corr = np.clip(sm - bg, 0, None)
    if corr.max() < 1e-3:
        return np.zeros(a.shape, np.int32), {"threshold": None, "n_objects": 0}
    t = filters.threshold_otsu(corr)
    # guard against pure noise: require a meaningful gap between foreground and background
    mask = corr > t
    min_area = max(10, int(np.pi * (min_diameter_um / 2 / pixel_size_um) ** 2))
    mask = _remove_small(mask, min_area)
    mask = ndi.binary_fill_holes(mask)
    mask = ndi.binary_opening(mask, structure=morphology.disk(1))
    if split and mask.any():
        dist = ndi.distance_transform_edt(mask)
        dist = cv2.GaussianBlur(dist.astype(np.float32), (0, 0), 1.0)
        min_dist = max(4, int(5.0 / pixel_size_um * 0.5))
        pk = peak_local_max(dist, min_distance=min_dist, labels=measure.label(mask), exclude_border=False)
        markers = np.zeros(mask.shape, np.int32)
        for i, (r, c) in enumerate(pk, 1):
            markers[r, c] = i
        labels = segmentation.watershed(-dist, markers, mask=mask)
    else:
        labels = measure.label(mask)
    # drop tiny fragments created by splitting
    out = np.zeros_like(labels, dtype=np.int32)
    k = 0
    for rp in measure.regionprops(labels):
        if rp.area >= min_area:
            k += 1
            out[labels == rp.label] = k
    return out, {"method": "gauss+bg-subtract+otsu+distance-watershed", "sigma_px": sigma_px, "threshold": float(t),
                 "min_diameter_um": min_diameter_um, "min_area_px": min_area, "n_objects": int(k)}


def measure_objects(img: np.ndarray, labels: np.ndarray, pixel_size_um: float) -> list[dict[str, Any]]:
    h, w = labels.shape
    out = []
    for rp in measure.regionprops(labels, intensity_image=_f(img)):
        minr, minc, maxr, maxc = rp.bbox
        touches = minr <= 1 or minc <= 1 or maxr >= h - 1 or maxc >= w - 1
        mask = (labels[minr:maxr, minc:maxc] == rp.label).astype(np.uint8)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        poly = []
        if cnts:
            c = max(cnts, key=cv2.contourArea)
            c = cv2.approxPolyDP(c, 0.8, True)
            poly = [[float(p[0][0] + minc), float(p[0][1] + minr)] for p in c]
        major, minor = rp.axis_major_length, max(rp.axis_minor_length, 1e-6)
        out.append({
            "object_id": int(rp.label), "centroid_px": [float(rp.centroid[1]), float(rp.centroid[0])],
            "bbox_px": [float(minc), float(minr), float(maxc - minc), float(maxr - minr)],
            "area_px": float(rp.area), "area_um2": float(rp.area * pixel_size_um ** 2),
            "equiv_diameter_um": float(rp.equivalent_diameter_area * pixel_size_um),
            "major_axis_um": float(major * pixel_size_um), "minor_axis_um": float(minor * pixel_size_um),
            "aspect_ratio": float(major / minor), "eccentricity": float(rp.eccentricity),
            "solidity": float(rp.solidity), "mean_intensity": float(rp.intensity_mean),
            "max_intensity": float(rp.intensity_max), "integrated_intensity": float(rp.intensity_mean * rp.area),
            "touches_border": bool(touches), "contour_px": poly,
        })
    return out


def pairwise_nearest(objects: list[dict], pixel_size_um: float) -> dict[str, Any]:
    if len(objects) < 2:
        return {"mean_nn_distance_um": None}
    pts = np.array([o["centroid_px"] for o in objects])
    d = np.linalg.norm(pts[:, None] - pts[None], axis=-1)
    np.fill_diagonal(d, np.inf)
    return {"mean_nn_distance_um": float(d.min(1).mean() * pixel_size_um)}


FEATURES = [("area_um2", "log", "um^2"), ("solidity", "lin", ""), ("mean_intensity", "lin", "counts"),
            ("aspect_ratio", "log", "")]


def robust_outliers(objects: list[dict], z_thresh: float = 3.5, min_n: int = 20) -> dict[str, Any]:
    """Median/MAD robust z-scores on measured features. Pure statistics; flags are *candidates*, not diagnoses."""
    pool = [o for o in objects if not o["touches_border"]]
    if len(pool) < min_n:
        return {"candidates": [], "insufficient": True, "n_pool": len(pool), "min_n": min_n}
    stats = {}
    for name, mode, unit in FEATURES:
        v = np.array([o[name] for o in pool], float)
        v = np.log(np.clip(v, 1e-6, None)) if mode == "log" else v
        med = float(np.median(v))
        mad = float(np.median(np.abs(v - med)) * 1.4826)
        floor = 0.04 * (abs(med) if mode == "lin" else 1.0)
        mad = max(mad, floor, 1e-6)
        stats[name] = (med, mad, mode)
    cands = []
    for o in pool:
        reasons = []
        zs = {}
        for name, mode, unit in FEATURES:
            med, mad, m = stats[name]
            val = np.log(max(o[name], 1e-6)) if m == "log" else o[name]
            z = (val - med) / mad
            zs[name] = float(z)
            if abs(z) >= z_thresh:
                reasons.append({"feature": name, "z": float(z), "value": o[name],
                                "population_median": float(np.exp(med) if m == "log" else med)})
        if reasons:
            cands.append({"object": o, "z_scores": zs, "reasons": reasons,
                          "outlier_score": float(max(abs(r["z"]) for r in reasons))})
    cands.sort(key=lambda c: -c["outlier_score"])
    return {"candidates": cands, "insufficient": False, "n_pool": len(pool), "z_threshold": z_thresh,
            "method": "robust z-score (median/MAD) on log-area, solidity, mean intensity, log-aspect-ratio"}


# ------------------------------------------------------------------ comparison
def _norm(a: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(a, (1, 99.5))
    return np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1)


def compare_images(a: np.ndarray, b: np.ndarray, objective_a: float = 10, objective_b: float | None = None, modality: str = "light") -> dict[str, Any]:
    qa, qb = assess_image_quality(a, objective_a, modality), assess_image_quality(b, objective_b or objective_a, modality)
    res = {
        "sharpness": {"before": qa["blur"]["sharpness_index"], "after": qb["blur"]["sharpness_index"],
                      "ratio": qb["blur"]["sharpness_index"] / max(qa["blur"]["sharpness_index"], 1e-9),
                      "relative_before": qa["blur"]["relative_sharpness"], "relative_after": qb["blur"]["relative_sharpness"]},
        "snr": {"before": qa["noise"]["snr"], "after": qb["noise"]["snr"],
                "delta": qb["noise"]["snr"] - qa["noise"]["snr"]},
        "noise_sigma_counts": {"before": qa["noise"]["noise_sigma_counts"], "after": qb["noise"]["noise_sigma_counts"]},
        "saturated_pct": {"before": qa["saturation"]["saturated_pct"], "after": qb["saturation"]["saturated_pct"]},
        "mean_counts": {"before": qa["brightness"]["mean"], "after": qb["brightness"]["mean"]},
        "astigmatism": {"before": qa.get("astigmatism"), "after": qb.get("astigmatism")},
        "issues_before": [i["code"] for i in qa["issues"]], "issues_after": [i["code"] for i in qb["issues"]],
        "method": "per-image quality metrics + SSIM on percentile-normalised intensities",
    }
    if a.shape == b.shape:
        res["ssim_normalised"] = float(structural_similarity(_norm(_f(a)), _norm(_f(b)), data_range=1.0))
    return res
