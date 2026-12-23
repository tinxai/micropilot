"""VirtualODMRAdapter: simulated ODMR spectrometer (laser + microwave sweep + photon counter). SIMPLIFIED, NOT validated.

Simulated: Lorentzian dips at the NV resonances, contrast/linewidth vs laser and microwave power (power broadening), Poisson
photon noise set by laser power x integration time, a slow baseline drift, detector count-rate damage limit, laser-energy budget."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..config import ODMR, SIM_SPEED
from .base import AcquisitionAborted, CaptureResult, MicroscopeAdapter, UnsupportedCapability
from . import odmr_physics as P

SIM_NOTES = [
    "SIMULATED ODMR spectrometer: effects are simplified models of an NV-centre ensemble, not a validated instrument model.",
    "Two resonances at D +/- gamma*B (D=2.87 GHz, gamma=28 MHz/mT); contrast and linewidth depend on laser and microwave power.",
    "Counts are Poisson-distributed: noise falls with sqrt(laser power x integration time).",
    "Safety limits modelled: detector count-rate damage threshold, laser/microwave heating, cumulative laser-energy budget.",
]


@dataclass
class SpectrumResult:
    freq_ghz: np.ndarray
    counts: np.ndarray
    metadata: dict[str, Any] = field(default_factory=dict)


class VirtualODMRAdapter(MicroscopeAdapter):
    name = "VirtualODMR"
    is_physical = False
    modality = "odmr"

    def __init__(self, seed: int = 5):
        self.rng = np.random.default_rng(seed)
        self._abort = asyncio.Event()
        self.reset()

    def reset(self, **ov):
        self.laser_mw, self.mw_dbm = 5.0, 0.0
        self.f_start, self.f_stop, self.n_points = 2.60, 3.10, 201
        self.dwell_ms, self.n_avg = 5.0, 5
        self.bias_mt = 2.0                     # hidden ground truth (oracle: physics only, never exposed to agents)
        self.energy_used, self.energy_total = 0.0, ODMR.energy_total_mj
        self.status, self.state_version, self.n_acquisitions, self.last_image_id = "idle", 0, 0, None
        self._abort.clear()
        for k, v in ov.items():
            setattr(self, k, v)

    def get_instrument_state(self) -> dict[str, Any]:
        T = P.acq_time_s(self.n_points, self.dwell_ms, self.n_avg)
        rate = P.count_rate_mcps(self.laser_mw)
        frac = self.energy_used / self.energy_total
        label = "pristine" if frac < 0.1 else "mild thermal load" if frac < 0.6 else "high thermal load"
        return {
            "modality": "odmr", "laser_mw": self.laser_mw, "mw_dbm": self.mw_dbm, "f_start_ghz": self.f_start, "f_stop_ghz": self.f_stop, "n_points": self.n_points,
            "dwell_ms": self.dwell_ms, "n_avg": self.n_avg, "acq_time_s": round(T, 3), "count_rate_mcps": round(rate, 3), "detector_max_mcps": ODMR.detector_max_mcps,
            "acq_energy_mj": round(P.energy_mj(self.laser_mw, self.n_points, self.dwell_ms, self.n_avg), 3),
            "status": self.status, "dose_used": round(self.energy_used, 3), "dose_total": self.energy_total, "dose_remaining": round(self.energy_total - self.energy_used, 3),
            "dose_unit": "mJ laser energy", "sample_condition": {"label": label, "local_fluorescence_remaining": round(1 - 0.0 * frac, 4), "dose_fraction_of_budget": round(frac, 4),
                                                              "note": "Simulated, irreversible: delivered laser energy (heating/photodamage) cannot be undone."},
            "n_acquisitions": self.n_acquisitions, "state_version": self.state_version, "last_image_id": self.last_image_id,
            "objective": 0, "exposure_ms": self.dwell_ms, "illumination_pct": 0.0, "gain": 1.0, "focus_um": 0.0, "stage_x_um": 0.0, "stage_y_um": 0.0, "fov_um": 0.0, "pixel_size_um": 0.0,
            "channel": "Photon counter (simulated)", "adapter": self.name, "simulated": True, "physical_hardware": False, "sample_extent_um": 0,
        }

    def get_capabilities(self) -> dict[str, Any]:
        return {
            "adapter": self.name, "modality": "odmr", "simulated": True, "physical_hardware": False,
            "tools": {"set_laser_power": True, "set_mw_power": True, "set_freq_range": True, "set_n_points": True, "set_point_dwell": True, "set_averages": True,
                      "acquire_spectrum": True, "stop_acquisition": True, "capture_image": False, "move_stage": False, "set_focus": False, "autofocus": False,
                      "acquire_z_stack": False, "set_exposure": False, "set_illumination": False, "set_objective": False, "set_gain": False},
            "ranges": {"laser_mw": [ODMR.laser_min_mw, ODMR.laser_max_mw], "mw_dbm": [ODMR.mw_min_dbm, ODMR.mw_max_dbm], "freq_ghz": [ODMR.freq_min_ghz, ODMR.freq_max_ghz],
                       "n_points": [ODMR.points_min, ODMR.points_max], "dwell_ms": [ODMR.dwell_min_ms, ODMR.dwell_max_ms], "n_avg": [ODMR.avg_min, ODMR.avg_max]},
            "supports_abort": True, "channels": ["Photon counter (simulated)"], "notes": SIM_NOTES, "validated_physics": False, "sample_source": "simulated NV-centre ensemble",
        }

    def _bump(self):
        self.state_version += 1

    async def _sim_delay(self, s):
        if SIM_SPEED <= 0:
            return
        try:
            await asyncio.wait_for(self._abort.wait(), timeout=min(s, 3.0) * SIM_SPEED)
            self.status = "stopped"
            raise AcquisitionAborted("sweep aborted by stop_acquisition()")
        except asyncio.TimeoutError:
            return

    async def set_laser_power(self, mw): o, self.laser_mw = self.laser_mw, float(mw); self._bump(); return {"from": o, "to": mw}
    async def set_mw_power(self, dbm): o, self.mw_dbm = self.mw_dbm, float(dbm); self._bump(); return {"from": o, "to": dbm}
    async def set_freq_range(self, start, stop):
        o = (self.f_start, self.f_stop); self.f_start, self.f_stop = float(start), float(stop); self._bump(); return {"from": list(o), "to": [start, stop]}
    async def set_n_points(self, n): o, self.n_points = self.n_points, int(n); self._bump(); return {"from": o, "to": n}
    async def set_point_dwell(self, ms): o, self.dwell_ms = self.dwell_ms, float(ms); self._bump(); return {"from": o, "to": ms}
    async def set_averages(self, n): o, self.n_avg = self.n_avg, int(n); self._bump(); return {"from": o, "to": n}

    # light/SEM methods that do not apply
    async def move_stage(self, x, y): raise UnsupportedCapability("ODMR has no stage")
    async def set_focus(self, z): raise UnsupportedCapability("ODMR has no focus")
    async def autofocus(self): raise UnsupportedCapability("ODMR has no focus")
    async def set_exposure(self, ms): raise UnsupportedCapability("use set_point_dwell")
    async def set_illumination(self, p): raise UnsupportedCapability("use set_laser_power")
    async def set_objective(self, m): raise UnsupportedCapability("ODMR has no objective")
    async def capture_image(self): raise UnsupportedCapability("ODMR produces spectra: use acquire_spectrum")
    async def acquire_z_stack(self, a, b, n): raise UnsupportedCapability("ODMR has no z-stack")

    def model_counts(self, f, laser, mw_dbm, dwell_ms, n_avg):
        """Noise-free expected summed counts per point."""
        rate = P.count_rate_mcps(laser) * 1e6
        c, w = P.contrast(laser, mw_dbm), P.linewidth_mhz(laser, mw_dbm) / 1000.0
        f1, f2 = P.resonances_ghz(self.bias_mt)
        dip = c * (P.lorentz(f, f1, w) + P.lorentz(f, f2, w))
        u = (f - P.D_GHZ) / 0.25
        base = 1.0 + 0.02 * u - 0.03 * u * u                                              # slow instrumental baseline (smooth drift)
        return rate * dwell_ms * 1e-3 * n_avg * base * (1.0 - dip)

    async def acquire_spectrum(self) -> SpectrumResult:
        self.status = "acquiring"
        T = P.acq_time_s(self.n_points, self.dwell_ms, self.n_avg)
        await self._sim_delay(0.12 + T * 0.1)
        f = np.linspace(self.f_start, self.f_stop, self.n_points)
        mean = self.model_counts(f, self.laser_mw, self.mw_dbm, self.dwell_ms, self.n_avg)
        counts = self.rng.poisson(np.clip(mean, 0, None)).astype(np.float64)
        e = P.energy_mj(self.laser_mw, self.n_points, self.dwell_ms, self.n_avg)
        self.energy_used += e
        self.n_acquisitions += 1
        self.status = "idle"
        self._bump()
        p = {"laser_mw": self.laser_mw, "mw_dbm": self.mw_dbm, "f_start_ghz": self.f_start, "f_stop_ghz": self.f_stop, "n_points": self.n_points,
             "dwell_ms": self.dwell_ms, "n_avg": self.n_avg, "dose": e}
        return SpectrumResult(freq_ghz=f, counts=counts, metadata={"timestamp": time.time(), "params": p, "dose": e, "acquisition_time_s": T, "modality": "odmr", **p})

    async def stop_acquisition(self):
        self._abort.set(); await asyncio.sleep(0); self._abort.clear()
        if self.status == "acquiring":
            self.status = "stopped"
        return {"aborted_in_flight": True, "note": "Simulated sweep interrupted."}
