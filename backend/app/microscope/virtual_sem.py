"""VirtualSEMAdapter: simulated scanning electron microscope (SIMPLIFIED, NOT physically validated).

Simulated: defocus + residual astigmatism (anisotropic blur), probe size growing with beam current, Poisson shot noise
set by electron dose per pixel, detector saturation, scan time = pixels x dwell, and LOCAL beam damage (cumulative dose
density per location darkens the signal and is irreversible)."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import cv2
import numpy as np

from ..config import SEM, SIM_SPEED
from .base import AcquisitionAborted, CaptureResult, MicroscopeAdapter, UnsupportedCapability
from .sem_physics import E_PER_PA_US, OUT_PX, SAMPLE_UM, fov_um, frame_dose, frame_time_s, pixel_nm
from .sem_sample import load_sem_sample

GRID = 128
DAMAGE_D0 = 3000.0            # e-/nm^2 for 1/e signal loss (simulated)
AST_TRUE = (0.35, -0.22)      # the column's inherent astigmatism the stigmators must cancel (oracle, physics only)
SIM_NOTES = [
    "SIMULATED SEM: effects are simplified models, not physically validated electron-optics.",
    "Blur = probe size (grows with beam current) + defocus + residual astigmatism (anisotropic).",
    "Noise = Poisson shot noise from electron dose per pixel; 12-bit detector saturates at 4095.",
    "Beam damage = local cumulative dose density (e-/nm^2); it darkens the signal and cannot be undone.",
]


class VirtualSEMAdapter(MicroscopeAdapter):
    name = "VirtualSEM"
    is_physical = False
    modality = "sem"

    def __init__(self, seed: int = 3):
        self.sample, self._truth, self.sample_source = load_sem_sample()
        self.rng = np.random.default_rng(seed)
        self._abort = asyncio.Event()
        self.reset()

    def reset(self, **overrides):
        self.stage_x = self.stage_y = SAMPLE_UM / 2
        self.beam_kv, self.beam_current_pa, self.dwell_us, self.magnification = 5.0, 50.0, 5.0, 12000.0
        self.stig_x = self.stig_y = 0.0
        self.focus_um = self.z_best(self.stage_x, self.stage_y)
        self.damage = np.zeros((GRID, GRID), np.float32)
        self.dose_limit = SEM.local_dose_limit
        self.beam_sensitive = False
        self.status, self.state_version, self.n_acquisitions, self.last_image_id = "idle", 0, 0, None
        self._abort.clear()
        for k, v in overrides.items():
            setattr(self, k, v)

    @staticmethod
    def z_best(x: float, y: float) -> float:
        """Oracle best focus (physics only; never exposed to agents)."""
        return 50.0 + 0.3 * (x - 10.0) + 0.2 * (y - 10.0)

    # ------------------------------------------------------------------ state
    def _fov_cells(self):
        f = fov_um(self.magnification)
        c = GRID / SAMPLE_UM
        x0, x1 = int(max(0, (self.stage_x - f / 2) * c)), int(min(GRID, np.ceil((self.stage_x + f / 2) * c)))
        y0, y1 = int(max(0, (self.stage_y - f / 2) * c)), int(min(GRID, np.ceil((self.stage_y + f / 2) * c)))
        return x0, x1, y0, y1

    def local_dose(self) -> float:
        x0, x1, y0, y1 = self._fov_cells()
        return float(self.damage[y0:y1, x0:x1].max()) if x1 > x0 and y1 > y0 else 0.0

    def get_instrument_state(self) -> dict[str, Any]:
        used = self.local_dose()
        loss = 1 - float(np.exp(-used / DAMAGE_D0))
        label = "pristine" if used < 0.1 * self.dose_limit else "mild beam damage" if used < 0.6 * self.dose_limit else "significant beam damage"
        return {
            "modality": "sem", "stage_x_um": round(self.stage_x, 3), "stage_y_um": round(self.stage_y, 3), "focus_um": round(self.focus_um, 3),
            "beam_kv": self.beam_kv, "beam_current_pa": self.beam_current_pa, "dwell_us": self.dwell_us, "magnification": self.magnification,
            "stig_x": round(self.stig_x, 3), "stig_y": round(self.stig_y, 3), "objective": self.magnification,
            "exposure_ms": self.dwell_us / 1000.0, "illumination_pct": 0.0, "gain": 1.0,   # unused light-microscope keys kept for generic code
            "fov_um": round(fov_um(self.magnification), 4), "pixel_size_um": round(pixel_nm(self.magnification) / 1000, 6),
            "pixel_size_nm": round(pixel_nm(self.magnification), 3), "frame_time_s": round(frame_time_s(self.dwell_us), 3),
            "frame_dose": round(frame_dose(self.beam_current_pa, self.dwell_us, self.magnification), 3),
            "status": self.status, "dose_used": round(used, 3), "dose_total": self.dose_limit, "dose_remaining": round(self.dose_limit - used, 3),
            "dose_unit": "e-/nm^2 (local)", "beam_sensitive": self.beam_sensitive,
            "sample_condition": {"label": label, "local_fluorescence_remaining": round(1 - loss, 4), "dose_fraction_of_budget": round(used / self.dose_limit, 4),
                                 "note": "Simulated, irreversible: beam damage accumulates locally and cannot be undone."},
            "n_acquisitions": self.n_acquisitions, "state_version": self.state_version, "last_image_id": self.last_image_id,
            "sample_extent_um": SAMPLE_UM, "channel": "SE detector (simulated)", "adapter": self.name, "simulated": True, "physical_hardware": False,
        }

    def get_capabilities(self) -> dict[str, Any]:
        return {
            "adapter": self.name, "modality": "sem", "simulated": True, "physical_hardware": False,
            "tools": {"move_stage": True, "set_focus": True, "autofocus": True, "set_beam_voltage": True, "set_beam_current": True,
                      "set_dwell_time": True, "set_magnification": True, "set_stigmation": True, "capture_image": True,
                      "acquire_z_stack": True, "acquire_spectrum": False, "stop_acquisition": True,
                      "set_exposure": False, "set_illumination": False, "set_objective": False, "set_gain": False},
            "ranges": {"stage_um": [SEM.stage_min_um, SEM.stage_max_um], "focus_um": [SEM.focus_min_um, SEM.focus_max_um],
                       "beam_kv": [SEM.kv_min, SEM.kv_max], "beam_current_pa": [SEM.current_min_pa, SEM.current_max_pa],
                       "dwell_us": [SEM.dwell_min_us, SEM.dwell_max_us], "magnification": [SEM.mag_min, SEM.mag_max], "stig": [-SEM.stig_max, SEM.stig_max]},
            "supports_abort": True, "image_shape": [OUT_PX, OUT_PX], "bit_depth": 12, "channels": ["SE detector (simulated)"],
            "notes": SIM_NOTES, "validated_physics": False, "sample_source": self.sample_source,
        }

    def _bump(self):
        self.state_version += 1

    async def _sim_delay(self, seconds: float):
        if SIM_SPEED <= 0:
            return
        try:
            await asyncio.wait_for(self._abort.wait(), timeout=min(seconds, 3.0) * SIM_SPEED)
            self.status = "stopped"
            raise AcquisitionAborted("scan aborted by stop_acquisition()")
        except asyncio.TimeoutError:
            return

    # ------------------------------------------------------------------ actions
    async def move_stage(self, x, y):
        old = (self.stage_x, self.stage_y)
        await self._sim_delay(0.2)
        self.stage_x, self.stage_y = float(x), float(y)
        self._bump()
        return {"from": list(old), "to": [x, y]}

    async def set_focus(self, z):
        old = self.focus_um
        self.focus_um = float(z)
        self._bump()
        return {"from": old, "to": z}

    async def set_beam_voltage(self, kv):
        old, self.beam_kv = self.beam_kv, float(kv); self._bump(); return {"from": old, "to": kv}

    async def set_beam_current(self, pa):
        old, self.beam_current_pa = self.beam_current_pa, float(pa); self._bump(); return {"from": old, "to": pa}

    async def set_dwell_time(self, us):
        old, self.dwell_us = self.dwell_us, float(us); self._bump(); return {"from": old, "to": us}

    async def set_magnification(self, mag):
        old = self.magnification
        await self._sim_delay(0.2)
        self.magnification = float(mag)
        self._bump()
        return {"from": old, "to": mag}

    async def set_stigmation(self, x, y):
        old = (self.stig_x, self.stig_y)
        self.stig_x, self.stig_y = float(x), float(y)
        self._bump()
        return {"from": list(old), "to": [x, y]}

    # abstract light-microscope methods that do not apply
    async def set_exposure(self, milliseconds): raise UnsupportedCapability("SEM uses dwell time: set_dwell_time")
    async def set_illumination(self, power): raise UnsupportedCapability("SEM uses beam current: set_beam_current")
    async def set_objective(self, magnification): raise UnsupportedCapability("SEM uses set_magnification")
    async def acquire_spectrum(self): raise UnsupportedCapability("No EDS/spectrometer simulated.")

    # ------------------------------------------------------------------ imaging model
    def render(self, x, y, mag, z, kv, current, dwell, sx, sy) -> tuple[np.ndarray, dict]:
        f_um = fov_um(mag)
        crop_px = f_um * 1000.0 / 5.0                         # sample pixels covered
        scale = OUT_PX / crop_px
        x0 = x * 1000.0 / 5.0 - crop_px / 2
        y0 = y * 1000.0 / 5.0 - crop_px / 2
        src = self.sample
        if scale < 1.0:
            sm = cv2.GaussianBlur(src[max(0, int(y0) - 4): int(y0 + crop_px) + 6, max(0, int(x0) - 4): int(x0 + crop_px) + 6], (0, 0), 0.5 / scale)
            ox, oy = max(0, int(x0) - 4), max(0, int(y0) - 4)
            M = np.float32([[scale, 0, -(x0 - ox) * scale], [0, scale, -(y0 - oy) * scale]])
            img = cv2.warpAffine(sm, M, (OUT_PX, OUT_PX), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        else:
            M = np.float32([[scale, 0, -x0 * scale], [0, scale, -y0 * scale]])
            img = cv2.warpAffine(src, M, (OUT_PX, OUT_PX), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        # local damage map (signal loss)
        gx = np.linspace(x0, x0 + crop_px, OUT_PX, endpoint=False) / 4096 * GRID
        gy = np.linspace(y0, y0 + crop_px, OUT_PX, endpoint=False) / 4096 * GRID
        mx, my = np.meshgrid(gx.astype(np.float32), gy.astype(np.float32))
        dmg = cv2.remap(self.damage, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        img = img * np.exp(-dmg / DAMAGE_D0)
        # probe + defocus + astigmatism
        dz = z - self.z_best(x, y)
        s0 = 0.7 + 0.03 * np.sqrt(current)
        sf = 0.45 * abs(dz) * np.sqrt(mag / 10000.0)
        rx, ry = sx - AST_TRUE[0], sy - AST_TRUE[1]
        r = float(np.hypot(rx, ry))
        s_iso = float(min(np.sqrt(s0 ** 2 + sf ** 2), 14.0))
        s_ast = float(min(6.0 * r, 14.0))
        theta = 0.5 * np.degrees(np.arctan2(ry, rx))
        c = (OUT_PX / 2, OUT_PX / 2)
        R = cv2.getRotationMatrix2D(c, theta, 1.0)
        Ri = cv2.getRotationMatrix2D(c, -theta, 1.0)
        rot = cv2.warpAffine(img, R, (OUT_PX, OUT_PX), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        rot = cv2.GaussianBlur(rot, (0, 0), sigmaX=float(np.sqrt(s_iso ** 2 + s_ast ** 2)), sigmaY=s_iso)
        img = cv2.warpAffine(rot, Ri, (OUT_PX, OUT_PX), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        # detector: shot noise from electron dose, secondary-electron yield vs voltage, 12-bit saturation
        e_px = E_PER_PA_US * current * dwell
        yield_k = 0.35 + 0.65 * np.exp(-((kv - 3.0) / 9.0) ** 2)
        mean = e_px * yield_k * np.clip(img, 0, 1.2)
        counts = self.rng.poisson(np.clip(mean, 0, None)).astype(np.float32) + self.rng.normal(0, 2.0, mean.shape).astype(np.float32)
        dn = np.clip(np.rint(100 + counts * 1.5), 0, 4095).astype(np.uint16)
        return dn, {"defocus_sigma_px": round(float(s_iso), 3), "astig_sigma_px": round(s_ast, 3), "fov_um": f_um, "pixel_size_um": pixel_nm(mag) / 1000.0}

    def _deposit(self, dose: float):
        x0, x1, y0, y1 = self._fov_cells()
        self.damage[y0:y1, x0:x1] += dose

    async def _capture_once(self, z_override: float | None = None) -> CaptureResult:
        z = self.focus_um if z_override is None else z_override
        self.status = "acquiring"
        ft = frame_time_s(self.dwell_us)
        await self._sim_delay(0.12 + ft * 0.3)
        img, info = self.render(self.stage_x, self.stage_y, self.magnification, z, self.beam_kv, self.beam_current_pa, self.dwell_us, self.stig_x, self.stig_y)
        d = frame_dose(self.beam_current_pa, self.dwell_us, self.magnification)
        self._deposit(d)
        self.n_acquisitions += 1
        self.status = "idle"
        self._bump()
        p = {"focus_um": z, "magnification": self.magnification, "beam_kv": self.beam_kv, "beam_current_pa": self.beam_current_pa,
             "dwell_us": self.dwell_us, "stig_x": self.stig_x, "stig_y": self.stig_y, "dose": d}
        return CaptureResult(image=img, metadata={"timestamp": time.time(), "stage_um": [self.stage_x, self.stage_y], "params": p, "objective": self.magnification,
                                                  "dose": d, "acquisition_time_s": ft, "fov_um": info["fov_um"], "pixel_size_um": info["pixel_size_um"], "modality": "sem", **p})

    async def capture_image(self): return await self._capture_once()

    async def acquire_z_stack(self, z_start, z_end, n_slices):
        return [await self._capture_once(float(z)) for z in np.linspace(z_start, z_end, int(n_slices))]

    async def autofocus(self):
        from ..analysis.ops import focus_metric
        z0 = self.focus_um
        coarse = np.linspace(max(SEM.focus_min_um, z0 - 12), min(SEM.focus_max_um, z0 + 12), 9)
        sc = []
        for z in coarse:
            sc.append(focus_metric((await self._capture_once(float(z))).image))
        k = int(np.argmax(sc)); best = float(coarse[k])
        if 0 < k < len(coarse) - 1:
            y0, y1, y2 = sc[k - 1], sc[k], sc[k + 1]
            den = y0 - 2 * y1 + y2
            if abs(den) > 1e-12:
                best = float(coarse[k] + 0.5 * (y0 - y2) / den * (coarse[1] - coarse[0]))
        self.focus_um = float(np.clip(best, SEM.focus_min_um, SEM.focus_max_um))
        self._bump()
        return {"from": z0, "to": self.focus_um, "slices": len(coarse)}

    async def stop_acquisition(self):
        self._abort.set(); await asyncio.sleep(0); self._abort.clear()
        if self.status in ("acquiring", "moving"):
            self.status = "stopped"
        return {"aborted_in_flight": True, "note": "Simulated scan interrupted."}
