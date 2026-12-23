"""Real spectrum analysis for ODMR: baseline correction, peak detection, weighted Lorentzian fit with MEASURED uncertainties."""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy import optimize, signal

from ..microscope.odmr_physics import GAMMA_MHZ_PER_MT, lorentz


def smooth(y: np.ndarray, w: int = 7) -> np.ndarray:
    k = np.ones(w) / w
    return np.convolve(np.pad(y, (w // 2, w // 2), mode="edge"), k, mode="valid")


def robust_baseline(x: np.ndarray, y: np.ndarray, deg: int = 2, iters: int = 6) -> np.ndarray:
    """Polynomial baseline by iterative sigma-clipping of points BELOW the fit (the resonance dips), so dips do not bias it."""
    keep = np.ones_like(x, bool)
    for _ in range(iters):
        co = np.polyfit(x[keep], y[keep], deg)
        r = y - np.polyval(co, x)
        sd = float(np.std(r[keep])) or 1.0
        new = r > -1.5 * sd
        if new.sum() < deg + 5 or (new == keep).all():
            break
        keep = new
    return np.polyval(np.polyfit(x[keep], y[keep], deg), x)


def detect_peaks(freq: np.ndarray, counts: np.ndarray, max_peaks: int = 2) -> dict[str, Any]:
    """Resonance DIPS: local minima of the smoothed, baseline-normalised signal with significance vs off-resonance noise."""
    step_mhz = abs(freq[1] - freq[0]) * 1000.0
    w = int(max(3, round(6.0 / step_mhz))) | 1          # ~6 MHz smoothing window, odd
    y = smooth(counts, w)
    x = freq
    # remove slow baseline with a heavy median-like polynomial fit
    base = robust_baseline(x, y)
    yn = y / base
    noise = float(np.std(np.diff(counts / robust_baseline(x, counts))) / np.sqrt(2))
    depth = 1.0 - yn
    pk, props = signal.find_peaks(depth, prominence=max(3 * noise / np.sqrt(w), 0.002), distance=max(3, len(x) // 40))
    order = np.argsort(-props["prominences"])[:max_peaks]
    peaks = [{"freq_ghz": float(x[pk[i]]), "depth": float(depth[pk[i]]), "prominence": float(props["prominences"][i])} for i in sorted(order, key=lambda i: pk[i])]
    return {"peaks": peaks, "n": len(peaks), "noise_rel": noise, "method": "smoothed (~6 MHz) baseline-normalised minima via scipy.signal.find_peaks, prominence >= 3 sigma_smoothed"}


def correct_baseline(freq: np.ndarray, counts: np.ndarray, peaks: list[dict] | None = None, mask_ghz: float = 0.03, deg: int = 2) -> tuple[np.ndarray, dict]:
    """Fit a polynomial baseline to OFF-resonance points only, then divide: output is normalised (~1 off resonance)."""
    mask = np.ones_like(freq, bool)
    for p in peaks or []:
        mask &= np.abs(freq - p["freq_ghz"]) > mask_ghz
    if mask.sum() < deg + 3:
        mask[:] = True
    co = np.polyfit(freq[mask], counts[mask], deg)
    base = np.polyval(co, freq)
    return counts / base, {"method": f"poly deg {deg} fit to off-resonance points (+/-{mask_ghz * 1000:.0f} MHz around peaks masked), divide", "coefficients": [float(c) for c in co],
                           "n_points_used": int(mask.sum())}


def _model(n_peaks):
    def f(x, b0, b1, b2, *p):
        u = x - x.mean()
        y = b0 + b1 * u + b2 * u * u
        for i in range(n_peaks):
            a, f0, w = p[3 * i:3 * i + 3]
            y = y - a * lorentz(x, f0, abs(w))
        return y
    return f


def fit_lorentzians(freq: np.ndarray, counts: np.ndarray, peaks: list[dict]) -> dict[str, Any]:
    """Weighted least squares (Poisson sigma = sqrt(counts)). Uncertainties are 1-sigma from the covariance matrix: MEASURED, not invented."""
    n = len(peaks)
    if n == 0:
        return {"ok": False, "reason": "no peaks to fit"}
    sig = np.sqrt(np.clip(counts, 1, None))
    b0 = float(np.median(counts))
    p0 = [b0, 0.0, 0.0]
    lo = [0, -np.inf, -np.inf]
    hi = [np.inf, np.inf, np.inf]
    span = freq.max() - freq.min()
    step = abs(freq[1] - freq[0])
    for pk in peaks:
        c = pk["freq_ghz"]
        p0 += [max(pk["depth"], 0.01) * b0, c, 0.005]
        lo += [0, max(freq.min(), c - 0.02), max(step * 0.5, 0.0005)]      # centre within +/-20 MHz of the detected dip; FWHM 0.5..60 MHz
        hi += [b0, min(freq.max(), c + 0.02), 0.06]
    try:
        popt, pcov = optimize.curve_fit(_model(n), freq, counts, p0=p0, sigma=sig, absolute_sigma=True, bounds=(lo, hi), maxfev=20000, x_scale='jac')
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"fit failed: {e}"}
    perr = np.sqrt(np.diag(pcov))
    model = _model(n)(freq, *popt)
    chi2 = float(np.sum(((counts - model) / sig) ** 2))
    dof = max(1, len(freq) - len(popt))
    comps = []
    for i in range(n):
        a, f0, w = popt[3 + 3 * i:6 + 3 * i]
        ea, ef, ew = perr[3 + 3 * i:6 + 3 * i]
        comps.append({"center_ghz": float(f0), "center_err_ghz": float(ef), "fwhm_mhz": float(abs(w) * 1000), "fwhm_err_mhz": float(ew * 1000),
                      "contrast": float(a / popt[0]), "contrast_err": float(ea / popt[0])})
    out = {"ok": True, "components": comps, "baseline": float(popt[0]), "reduced_chi2": chi2 / dof, "dof": dof, "model": model.tolist(),
           "method": "weighted least squares (Poisson sigma), baseline + sum of Lorentzian dips; 1-sigma errors from the covariance matrix"}
    if n >= 2:
        c1, c2 = comps[0], comps[-1]
        df = (c2["center_ghz"] - c1["center_ghz"]) * 1000.0                      # MHz
        edf = float(np.hypot(c1["center_err_ghz"], c2["center_err_ghz"]) * 1000.0)
        out["splitting_mhz"], out["splitting_err_mhz"] = float(df), edf
        out["b_mt"], out["b_err_mt"] = float(df / (2 * GAMMA_MHZ_PER_MT)), float(edf / (2 * GAMMA_MHZ_PER_MT))
    return out


def quality(freq: np.ndarray, counts: np.ndarray) -> dict[str, Any]:
    pk = detect_peaks(freq, counts)
    norm, bl = correct_baseline(freq, counts, pk["peaks"])
    mask = np.ones_like(freq, bool)
    for p in pk["peaks"]:
        mask &= np.abs(freq - p["freq_ghz"]) > 0.03
    off = norm[mask] if mask.sum() > 5 else norm
    noise = float(np.std(off))
    depth = max([p["depth"] for p in pk["peaks"]], default=0.0)
    snr = depth / noise if noise > 0 else 0.0
    issues = []
    if not pk["peaks"]:
        issues.append({"code": "no_resonance", "severity": "high", "detail": "no resonance dip detected above 3 sigma: increase signal or widen the sweep"})
    elif snr < 5:
        issues.append({"code": "low_snr", "severity": "high" if snr < 3 else "medium", "detail": f"dip depth / off-resonance noise = {snr:.1f} < 5"})
    return {"snr": snr, "contrast": depth, "noise_rel": noise, "n_peaks": pk["n"], "peaks": pk["peaks"], "issues": issues, "baseline": bl,
            "mean_counts": float(counts.mean()), "method": "dip depth / std of baseline-normalised off-resonance points"}
