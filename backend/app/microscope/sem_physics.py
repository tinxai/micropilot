"""Shared SEM formulas (SIMPLIFIED, not validated): used by the simulator and by the deterministic safety rules."""
from __future__ import annotations

OUT_PX = 512
E_PER_PA_US = 6.2415          # electrons per (pA * microsecond)
SAMPLE_UM = 20.48
PIXEL_NM = 5.0


def fov_um(mag: float) -> float:
    return 1.0e5 / mag


def pixel_nm(mag: float) -> float:
    return fov_um(mag) * 1000.0 / OUT_PX


def frame_dose(current_pa: float, dwell_us: float, mag: float) -> float:
    """Electron dose density delivered to the field by one frame (e-/nm^2)."""
    return E_PER_PA_US * current_pa * dwell_us / (pixel_nm(mag) ** 2)


def frame_time_s(dwell_us: float) -> float:
    return OUT_PX * OUT_PX * dwell_us * 1e-6 + 0.05
