"""VirtualMicroscopeAdapter: lightweight simulator built on a high-resolution sample.

Simulated effects (SIMPLIFIED, not physically validated):
  defocus (Gaussian blur growing with |z - z_best|), shot + read noise, detector saturation,
  limited field of view, parfocal offsets between objectives, and *local* photobleaching.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import cv2
import numpy as np

from ..config import LIMITS, SIM_SPEED
from .base import AcquisitionAborted, CaptureResult, MicroscopeAdapter, UnsupportedCapability
from .sample import PIXEL_UM, SAMPLE_PX, SAMPLE_UM, load_sample

OUT_PX = 512
FULL_WELL_E = 8000.0
PHOTON_SCALE_E = 10000.0
READ_NOISE_E = 6.0
OFFSET_DN = 100.0
ADC_MAX = 4095
BLEACH_D0 = 250.0           # %*s local dose constant for 1/e fluorescence loss (simulated)
BLEACH_GRID = 128
PARFOCAL_UM = {10: 0.0, 20: 1.0, 40: 2.0, 63: 3.0}
SIM_NOTES = [
    "SIMULATED instrument: all effects are simplified models, not physically validated microscopy behaviour.",
    "Defocus = Gaussian blur proportional to |z - z_best|; z_best varies slightly with stage position (tilt) and objective.",
    "Noise = Poisson shot noise + Gaussian read noise; saturation at 12-bit ADC full scale (4095).",
    "Photobleaching = local exponential loss with cumulative local dose; dose unit = illumination % x exposure s.",
]


class VirtualMicroscopeAdapter(MicroscopeAdapter):
    name = "VirtualMicroscope"
    is_physical = False
    modality = "light"

    def __init__(self, seed: int = 1):
        self.sample, self._truth, self.sample_source = load_sample()
        self.rng = np.random.default_rng(seed)
        self._abort = asyncio.Event()
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self, **overrides):
        self.stage_x = SAMPLE_UM / 2
        self.stage_y = SAMPLE_UM / 2
        self.objective = 10
        self.exposure_ms = 50.0
        self.illumination_pct = 20.0
        self.gain = 1.0
        self.focus_um = self.z_best(self.stage_x, self.stage_y, 10)
        self.dose_used = 0.0
        self.dose_total = LIMITS.dose_total_budget
        self.bleach = np.zeros((BLEACH_GRID, BLEACH_GRID), np.float32)
        self.history: list[dict] = []
        self.status = "idle"
        self.state_version = 0
        self.n_acquisitions = 0
        self.last_image_id = None
        self._abort.clear()
        for k, v in overrides.items():
            setattr(self, k, v)

    @staticmethod
    def z_best(x: float, y: float, mag: int) -> float:
        """Oracle best-focus plane. Used ONLY inside the physics model; never exposed to agents."""
        return 50.0 + 0.004 * (x - 512.0) + 0.003 * (y - 512.0) + PARFOCAL_UM.get(int(mag), 0.0)

    def fov_um(self, mag: int | None = None) -> float:
        return 4000.0 / (mag or self.objective)

    def sample_condition(self) -> dict[str, Any]:
        frac = self.dose_used / max(1e-9, self.dose_total)
        cx = int(self.stage_x / SAMPLE_UM * BLEACH_GRID)
        cy = int(self.stage_y / SAMPLE_UM * BLEACH_GRID)
        local = float(self.bleach[max(0, cy - 2): cy + 3, max(0, cx - 2): cx + 3].mean())
        fluo_left = float(np.exp(-local / BLEACH_D0))
        label = "pristine" if fluo_left > 0.97 else "mild photobleaching" if fluo_left > 0.85 else "significant photobleaching"
        return {"label": label, "local_fluorescence_remaining": round(fluo_left, 4),
                "dose_fraction_of_budget": round(frac, 4),
                "note": "Simulated, irreversible: dose already delivered cannot be undone."}

    def get_instrument_state(self) -> dict[str, Any]:
        return {
            "modality": "light", "stage_x_um": round(self.stage_x, 3), "stage_y_um": round(self.stage_y, 3),
            "focus_um": round(self.focus_um, 3), "objective": self.objective,
            "exposure_ms": self.exposure_ms, "illumination_pct": self.illumination_pct, "gain": self.gain,
            "fov_um": round(self.fov_um(), 3), "pixel_size_um": round(self.fov_um() / OUT_PX, 5),
            "status": self.status, "dose_used": round(self.dose_used, 4), "dose_total": self.dose_total,
            "dose_remaining": round(self.dose_total - self.dose_used, 4),
            "sample_condition": self.sample_condition(), "n_acquisitions": self.n_acquisitions,
            "state_version": self.state_version, "last_image_id": self.last_image_id,
            "sample_extent_um": SAMPLE_UM, "channel": "Ch1 (simulated fluorescence)",
            "adapter": self.name, "simulated": True, "physical_hardware": False,
        }

    def get_capabilities(self) -> dict[str, Any]:
        return {
            "adapter": self.name, "simulated": True, "physical_hardware": False,
            "tools": {"move_stage": True, "set_focus": True, "autofocus": True, "set_exposure": True,
                      "set_illumination": True, "set_objective": True, "set_gain": True, "capture_image": True,
                      "acquire_z_stack": True, "acquire_spectrum": False, "stop_acquisition": True},
            "ranges": {"stage_um": [LIMITS.stage_min_um, LIMITS.stage_max_um],
                       "focus_um": [LIMITS.focus_min_um, LIMITS.focus_max_um],
                       "exposure_ms": [LIMITS.exposure_min_ms, LIMITS.exposure_max_ms],
                       "illumination_pct": [LIMITS.illumination_min_pct, LIMITS.illumination_max_pct],
                       "gain": [LIMITS.gain_min, LIMITS.gain_max], "objectives": list(LIMITS.objectives)},
            "supports_abort": True,           # simulated acquisitions can be interrupted
            "image_shape": [OUT_PX, OUT_PX], "bit_depth": 12, "channels": ["Ch1 (simulated fluorescence)"],
            "notes": SIM_NOTES, "validated_physics": False, "sample_source": self.sample_source,
        }

    def _bump(self):
        self.state_version += 1

    async def _sim_delay(self, seconds: float):
        if SIM_SPEED <= 0:
            return
        try:
            await asyncio.wait_for(self._abort.wait(), timeout=seconds * SIM_SPEED)
            self.status = "stopped"
            raise AcquisitionAborted("acquisition aborted by stop_acquisition()")
        except asyncio.TimeoutError:
            return

    # ------------------------------------------------------------------ actions
    async def move_stage(self, x: float, y: float):
        old = (self.stage_x, self.stage_y)
        dist = float(np.hypot(x - old[0], y - old[1]))
        self.status = "moving"
        try:
            await self._sim_delay(0.15 + dist / 3000.0)
        finally:
            self.status = "idle" if self.status == "moving" else self.status
        self.stage_x, self.stage_y = float(x), float(y)
        self._bump()
        return {"from": list(old), "to": [x, y], "distance_um": round(dist, 2)}

    async def set_focus(self, z: float):
        old = self.focus_um
        await self._sim_delay(0.05)
        self.focus_um = float(z)
        self._bump()
        return {"from": old, "to": z}

    async def set_exposure(self, milliseconds: float):
        old = self.exposure_ms
        self.exposure_ms = float(milliseconds)
        self._bump()
        return {"from": old, "to": milliseconds}

    async def set_illumination(self, power: float):
        old = self.illumination_pct
        self.illumination_pct = float(power)
        self._bump()
        return {"from": old, "to": power}

    async def set_gain(self, gain: float):
        old = self.gain
        self.gain = float(gain)
        self._bump()
        return {"from": old, "to": gain}

    async def set_objective(self, magnification: int):
        old = self.objective
        await self._sim_delay(0.3)
        self.objective = int(magnification)
        self._bump()
        return {"from": old, "to": magnification}

    # ------------------------------------------------------------------ imaging model
    def render(self, x, y, mag, z, exposure_ms, illum, gain) -> tuple[np.ndarray, dict]:
        fov = self.fov_um(mag)
        px_um = fov / OUT_PX
        crop_px = fov / PIXEL_UM
        x0 = x / PIXEL_UM - crop_px / 2
        y0 = y / PIXEL_UM - crop_px / 2
        # sub-pixel affine crop from the high-res sample (out-of-sample => 0: limited field of view)
        scale = OUT_PX / crop_px
        src = self.sample
        if scale < 1.0:  # anti-alias before decimating
            ix0, iy0 = int(np.floor(x0)), int(np.floor(y0))
            n = int(np.ceil(crop_px)) + 2
            patch = np.zeros((n, n), np.float32)
            sx0, sy0 = max(0, ix0), max(0, iy0)
            sx1, sy1 = min(SAMPLE_PX, ix0 + n), min(SAMPLE_PX, iy0 + n)
            if sx1 > sx0 and sy1 > sy0:
                patch[sy0 - iy0: sy1 - iy0, sx0 - ix0: sx1 - ix0] = src[sy0:sy1, sx0:sx1]
            patch = cv2.GaussianBlur(patch, (0, 0), 0.5 / scale)
            M = np.float32([[scale, 0, -(x0 - ix0) * scale], [0, scale, -(y0 - iy0) * scale]])
            img = cv2.warpAffine(patch, M, (OUT_PX, OUT_PX), flags=cv2.INTER_AREA if False else cv2.INTER_LINEAR)
        else:
            M = np.float32([[scale, 0, -x0 * scale], [0, scale, -y0 * scale]])
            img = cv2.warpAffine(src, M, (OUT_PX, OUT_PX), flags=cv2.INTER_CUBIC,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        # local photobleaching map
        gx = np.linspace(x0 - 0, x0 + crop_px, OUT_PX, endpoint=False) / SAMPLE_PX * BLEACH_GRID
        gy = np.linspace(y0 - 0, y0 + crop_px, OUT_PX, endpoint=False) / SAMPLE_PX * BLEACH_GRID
        mapx, mapy = np.meshgrid(gx.astype(np.float32), gy.astype(np.float32))
        local = cv2.remap(self.bleach, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        bleach_factor = np.exp(-local / BLEACH_D0)
        # defocus
        dz = z - self.z_best(x, y, mag)
        sigma = float(np.sqrt(0.6 ** 2 + (0.35 * abs(dz) * (mag / 10.0) ** 0.5) ** 2))
        sigma = min(sigma, 14.0)
        img = cv2.GaussianBlur(img, (0, 0), sigma)
        # photon budget
        mean_e = PHOTON_SCALE_E * img * bleach_factor * (illum / 100.0) * (exposure_ms / 100.0)
        e = self.rng.poisson(np.clip(mean_e, 0, None)).astype(np.float32)
        e += self.rng.normal(0, READ_NOISE_E, e.shape).astype(np.float32)
        dn = OFFSET_DN + e / FULL_WELL_E * 3995.0 * gain
        dn = np.clip(np.rint(dn), 0, ADC_MAX).astype(np.uint16)
        info = {"defocus_sigma_px": round(sigma, 3), "fov_um": fov, "pixel_size_um": px_um,
                "mean_bleach_factor": float(bleach_factor.mean())}
        return dn, info

    def _deposit_dose(self, dose: float, x, y, mag):
        fov = self.fov_um(mag)
        c = BLEACH_GRID / SAMPLE_UM
        gx0, gx1 = int(max(0, (x - fov / 2) * c)), int(min(BLEACH_GRID, np.ceil((x + fov / 2) * c)))
        gy0, gy1 = int(max(0, (y - fov / 2) * c)), int(min(BLEACH_GRID, np.ceil((y + fov / 2) * c)))
        self.bleach[gy0:gy1, gx0:gx1] += dose
        self.dose_used += dose

    async def _capture_once(self, z_override: float | None = None) -> CaptureResult:
        z = self.focus_um if z_override is None else z_override
        self.status = "acquiring"
        exposure_s = self.exposure_ms / 1000.0
        try:
            await self._sim_delay(0.12 + exposure_s * 0.4)
        except AcquisitionAborted:
            raise
        img, info = self.render(self.stage_x, self.stage_y, self.objective, z, self.exposure_ms,
                                self.illumination_pct, self.gain)
        dose = self.illumination_pct * exposure_s
        self._deposit_dose(dose, self.stage_x, self.stage_y, self.objective)
        self.n_acquisitions += 1
        self.status = "idle"
        self._bump()
        meta = {
            "timestamp": time.time(), "stage_um": [self.stage_x, self.stage_y], "focus_um": z,
            "objective": self.objective, "exposure_ms": self.exposure_ms,
            "illumination_pct": self.illumination_pct, "gain": self.gain, "dose": dose,
            "acquisition_time_s": exposure_s + 0.05,   # exposure + simulated readout overhead
            "dose_used_after": self.dose_used, **info,
        }
        self.history.append({k: meta[k] for k in ("timestamp", "stage_um", "focus_um", "objective", "exposure_ms",
                                                  "illumination_pct", "gain", "dose")})
        return CaptureResult(image=img, metadata=meta)

    async def capture_image(self) -> CaptureResult:
        return await self._capture_once()

    async def acquire_z_stack(self, z_start: float, z_end: float, n_slices: int) -> list[CaptureResult]:
        zs = np.linspace(z_start, z_end, int(n_slices))
        out = []
        for z in zs:
            out.append(await self._capture_once(float(z)))
        return out

    async def autofocus(self) -> dict[str, Any]:
        """Adapter-level hill-climb autofocus on a gradient-energy metric (consumes real simulated dose)."""
        from ..analysis.ops import focus_metric
        z0 = self.focus_um
        coarse = np.linspace(max(LIMITS.focus_min_um, z0 - 12), min(LIMITS.focus_max_um, z0 + 12), 9)
        scores = []
        for z in coarse:
            r = await self._capture_once(float(z))
            scores.append(focus_metric(r.image))
        k = int(np.argmax(scores))
        best = float(coarse[k])
        if 0 < k < len(coarse) - 1:  # parabolic refinement
            y0, y1, y2 = scores[k - 1], scores[k], scores[k + 1]
            denom = (y0 - 2 * y1 + y2)
            if abs(denom) > 1e-12:
                best = float(coarse[k] + 0.5 * (y0 - y2) / denom * (coarse[1] - coarse[0]))
        self.focus_um = float(np.clip(best, LIMITS.focus_min_um, LIMITS.focus_max_um))
        self._bump()
        return {"from": z0, "to": self.focus_um, "metric": "gradient-energy", "slices": len(coarse)}

    async def acquire_spectrum(self):
        raise UnsupportedCapability("VirtualMicroscope has no spectrometer; spectroscopy is not simulated.")

    async def stop_acquisition(self):
        self._abort.set()
        await asyncio.sleep(0)
        self._abort.clear()
        if self.status in ("acquiring", "moving"):
            self.status = "stopped"
        return {"aborted_in_flight": True, "note": "Simulated operation interrupted. Physical adapters must declare supports_abort."}
