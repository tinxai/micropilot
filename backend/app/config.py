"""Central configuration. Simulator-specific safety limits live here.

IMPORTANT: these limits are for the *virtual* microscope only. Real hardware limits
must come from validated instrument configuration and approved protocols.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("MICROPILOT_DATA_DIR", ROOT / "data"))
RUNS_DIR = Path(os.getenv("MICROPILOT_RUNS_DIR", DATA_DIR / "runs"))
DB_PATH = Path(os.getenv("MICROPILOT_DB", DATA_DIR / "micropilot.sqlite"))

# --- LLM (OpenRouter-compatible). Empty key => deterministic demo mode. ---
LLM_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
LLM_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
LLM_MODEL = os.getenv("MICROPILOT_MODEL", "anthropic/claude-sonnet-4.5")
LLM_ENABLED = bool(LLM_API_KEY) and os.getenv("MICROPILOT_DEMO_MODE", "").lower() not in ("1", "true")

# --- Pacing: seconds of artificial delay between agent steps so the UI is watchable. ---
PACE = float(os.getenv("MICROPILOT_PACE", "0.9"))
SIM_SPEED = float(os.getenv("MICROPILOT_SIM_SPEED", "1.0"))  # 0 disables simulated hardware delays
BLOCK_WAIT_S = float(os.getenv("MICROPILOT_BLOCK_WAIT", "25"))  # how long to wait for researcher after a block
APPROVAL_TIMEOUT_S = float(os.getenv("MICROPILOT_APPROVAL_TIMEOUT", "900"))

# Physical hardware control is disabled unless explicitly enabled AND an adapter is installed.
ALLOW_PHYSICAL_HARDWARE = os.getenv("MICROPILOT_ALLOW_HARDWARE", "0") == "1"


@dataclass(frozen=True)
class SimLimits:
    stage_min_um: float = 20.0
    stage_max_um: float = 1004.0          # sample is 1024 um; keep FOV centre off the very edge
    max_stage_jump_um: float = 1100.0
    focus_min_um: float = 0.0
    focus_max_um: float = 100.0
    max_focus_step_um: float = 40.0
    exposure_min_ms: float = 1.0
    exposure_max_ms: float = 1000.0
    illumination_min_pct: float = 0.0
    illumination_max_pct: float = 100.0
    illumination_elevated_pct: float = 40.0   # above this => elevated risk
    gain_min: float = 1.0
    gain_max: float = 16.0
    objectives: tuple = (10, 20, 40, 63)
    highmag_threshold: int = 40
    highmag_max_illum_pct: float = 60.0
    long_exposure_ms: float = 500.0
    long_exposure_max_illum_pct: float = 50.0
    dose_total_budget: float = 60.0           # %*s  (illumination % x exposure seconds)
    dose_reserve_frac: float = 0.15           # must keep this fraction of the total in reserve
    max_dose_frac_of_remaining_per_action: float = 0.5
    acquisition_timeout_s: float = 20.0       # real-time watchdog for adapter calls
    max_predicted_acquisition_s: float = 60.0  # predicted (simulated) acquisition duration


LIMITS = SimLimits()


@dataclass(frozen=True)
class SemLimits:
    """SIMULATOR-specific SEM limits (not validated for any real column or sample)."""
    kv_min: float = 1.0
    kv_max: float = 30.0
    current_min_pa: float = 1.0
    current_max_pa: float = 1000.0
    dwell_min_us: float = 0.1
    dwell_max_us: float = 100.0
    mag_min: float = 5000.0
    mag_max: float = 60000.0
    focus_min_um: float = 0.0
    focus_max_um: float = 100.0
    max_focus_step_um: float = 40.0
    stig_max: float = 1.0
    stage_min_um: float = 1.0
    stage_max_um: float = 19.4
    sensitive_kv_max: float = 10.0            # beam-sensitive sample: invalid above this voltage
    local_dose_limit: float = 1500.0          # e-/nm^2 allowed at any location (simulated damage threshold)
    dose_reserve_frac: float = 0.15
    max_dose_frac_of_remaining_per_action: float = 0.5
    max_frame_time_s: float = 60.0
    elevated_current_pa: float = 150.0


SEM = SemLimits()


@dataclass(frozen=True)
class OdmrLimits:
    """SIMULATOR-specific ODMR limits (not validated for any real laser, detector or sample)."""
    laser_min_mw: float = 0.0
    laser_max_mw: float = 50.0
    elevated_laser_mw: float = 15.0
    mw_min_dbm: float = -30.0
    mw_max_dbm: float = 15.0
    freq_min_ghz: float = 2.0
    freq_max_ghz: float = 3.7
    points_min: int = 11
    points_max: int = 2001
    dwell_min_ms: float = 0.05
    dwell_max_ms: float = 500.0
    avg_min: int = 1
    avg_max: int = 1000
    detector_max_mcps: float = 10.0           # count rate above which the (simulated) photon detector is damaged
    heating_laser_mw: float = 30.0            # laser above this together with high microwave power overheats the sample
    heating_mw_dbm: float = 10.0
    energy_total_mj: float = 3000.0           # cumulative laser energy budget (thermal/photodamage), mW*s
    dose_reserve_frac: float = 0.15
    max_dose_frac_of_remaining_per_action: float = 0.5
    max_acq_time_s: float = 120.0


ODMR = OdmrLimits()
