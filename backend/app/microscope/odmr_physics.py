"""Simplified ODMR (optically detected magnetic resonance) physics for an NV-centre ensemble. NOT validated.

Fluorescence drops when the microwave frequency hits a spin resonance. With a bias field B along the NV axis there are two
dips at D +/- gamma*B (D = 2.87 GHz zero-field splitting, gamma = 28 MHz/mT)."""
from __future__ import annotations

import numpy as np

D_GHZ = 2.870
GAMMA_MHZ_PER_MT = 28.0
C_MAX = 0.10          # maximum fluorescence contrast
P_SAT_MW_DBM = 0.0    # microwave saturation reference
G0_MHZ = 3.0          # intrinsic linewidth (FWHM)


def count_rate_mcps(laser_mw: float) -> float:
    """Detected photon rate (Mcps). Mildly sublinear in laser power."""
    return 0.5 * laser_mw / (1.0 + laser_mw / 100.0)


def mw_sat(mw_dbm: float) -> float:
    return 10.0 ** ((mw_dbm - P_SAT_MW_DBM) / 10.0)


def contrast(laser_mw: float, mw_dbm: float) -> float:
    s = mw_sat(mw_dbm)
    return C_MAX * s / (1.0 + s) / (1.0 + laser_mw / 60.0)


def linewidth_mhz(laser_mw: float, mw_dbm: float) -> float:
    return G0_MHZ * np.sqrt(1.0 + mw_sat(mw_dbm)) * (1.0 + laser_mw / 50.0)


def lorentz(f, f0, fwhm_ghz):
    g = fwhm_ghz / 2.0
    return g * g / ((f - f0) ** 2 + g * g)


def resonances_ghz(bias_mt: float) -> tuple[float, float]:
    dv = GAMMA_MHZ_PER_MT * bias_mt / 1000.0
    return D_GHZ - dv, D_GHZ + dv


def acq_time_s(n_points: int, dwell_ms: float, n_avg: int) -> float:
    return n_points * dwell_ms * 1e-3 * n_avg + 0.05


def energy_mj(laser_mw: float, n_points: int, dwell_ms: float, n_avg: int) -> float:
    """Laser energy delivered during one acquisition (mW * s = mJ)."""
    return laser_mw * acq_time_s(n_points, dwell_ms, n_avg)
