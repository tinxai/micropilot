"""Single source of truth for scientific tools. Agents call these in-process; `app.mcp_server` exposes the SAME
functions over MCP (FastMCP). A tool is only listed as *available* when its implementation exists.
Instrument tools never touch hardware directly: they create proposals that go through the safety gateway."""
from __future__ import annotations

import inspect
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from ..analysis import ops
from ..config import LIMITS
from ..experiment import Experiment
from ..safety import predicted_dose


def _j(x):
    """Make numpy-containing structures JSON safe."""
    if isinstance(x, dict):
        return {k: _j(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_j(v) for v in x]
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, np.ndarray):
        return x.tolist()
    return x


@dataclass
class Tool:
    name: str
    category: str
    description: str
    fn: Callable | None
    available: bool = True
    reason: str = ""
    mutates_instrument: bool = False

    def schema(self) -> dict:
        if not self.fn:
            return {}
        sig = inspect.signature(self.fn)
        return {k: (str(v.annotation) if v.annotation is not inspect._empty else "any")
                for k, v in sig.parameters.items() if k != "exp"}


REGISTRY: dict[str, Tool] = {}


def tool(category: str, description: str, mutates: bool = False):
    def deco(fn):
        REGISTRY[fn.__name__] = Tool(fn.__name__, category, description, fn, mutates_instrument=mutates)
        return fn
    return deco


def _mod(rec) -> str:
    return "sem" if rec.instrument_parameters.get("beam_kv") is not None else "light"


def _obj(rec):
    return rec.instrument_parameters.get("magnification") or rec.instrument_parameters.get("objective", 10)


def _img(exp: Experiment, image_id: str) -> tuple[np.ndarray, Any]:
    if image_id not in exp.store.records:
        raise KeyError(f"unknown image_id {image_id}")
    return exp.store.get(image_id), exp.store.records[image_id]


# ------------------------------------------------------------------ image tools
@tool("image", "Assess blur, noise, SNR, saturation and brightness of an image; list quality issues.")
def assess_image_quality(exp: Experiment, image_id: str) -> dict:
    a, r = _img(exp, image_id)
    return _j(ops.assess_image_quality(a, _obj(r), _mod(r)))


@tool("image", "Measure blur (re-blur sharpness index) overall and per tile.")
def measure_blur(exp: Experiment, image_id: str) -> dict:
    a, r = _img(exp, image_id)
    return _j(ops.measure_blur(a, _obj(r), modality=_mod(r)))


@tool("image", "Estimate image noise sigma (detector counts) and contrast SNR.")
def estimate_noise(exp: Experiment, image_id: str) -> dict:
    return _j(ops.estimate_noise(_img(exp, image_id)[0]))


@tool("image", "Measure the fraction of saturated / near-saturated / zero pixels.")
def measure_saturation(exp: Experiment, image_id: str) -> dict:
    return _j(ops.measure_saturation(_img(exp, image_id)[0]))


@tool("image", "Denoise an image (tv, gaussian, median, nlmeans). Creates a NEW processed image; the raw image is untouched.")
def denoise_image(exp: Experiment, image_id: str, method: str = "tv", strength: float = 1.0) -> dict:
    a, _ = _img(exp, image_id)
    out, params = ops.denoise_image(a, method, strength)
    rec = exp.add_processed(image_id, out, f"denoise:{params['method']}", params)
    return {"output_image_id": rec.image_id, "artifact_id": rec.artifact_id, "input_image_id": image_id,
            "algorithm": rec.algorithm, "parameters": params}


@tool("image", "Enhance contrast (clahe, stretch, gamma). Creates a NEW processed image.")
def enhance_contrast(exp: Experiment, image_id: str, method: str = "clahe") -> dict:
    a, _ = _img(exp, image_id)
    out, params = ops.enhance_contrast(a, method)
    rec = exp.add_processed(image_id, out, f"contrast:{params['method']}", params)
    return {"output_image_id": rec.image_id, "artifact_id": rec.artifact_id, "input_image_id": image_id,
            "algorithm": rec.algorithm, "parameters": params}


@tool("image", "Segment cells/nuclei; stores the label mask as an artifact and returns object count.")
def segment_cells(exp: Experiment, image_id: str, min_diameter_um: float = 4.0) -> dict:
    a, r = _img(exp, image_id)
    labels, info = ops.segment_cells(a, r.pixel_size_um, min_diameter_um)
    exp.masks[image_id] = labels
    art = exp.store.save_aux(f"{image_id}_labels", labels)
    return {"input_image_id": image_id, "mask_artifact_id": art, "n_objects": int(labels.max()), "parameters": _j(info)}


@tool("image", "Detect objects (centroids + count) via segmentation.")
def detect_objects(exp: Experiment, image_id: str) -> dict:
    a, r = _img(exp, image_id)
    if image_id not in exp.masks:
        segment_cells(exp, image_id)
    objs = ops.measure_objects(a, exp.masks[image_id], r.pixel_size_um)
    return {"input_image_id": image_id, "count": len(objs), "centroids_px": [o["centroid_px"] for o in objs]}


@tool("image", "Measure size, intensity, shape and spatial relationships of segmented objects.")
def measure_objects(exp: Experiment, image_id: str, include_contours: bool = False) -> dict:
    a, r = _img(exp, image_id)
    if image_id not in exp.masks:
        segment_cells(exp, image_id)
    objs = ops.measure_objects(a, exp.masks[image_id], r.pixel_size_um)
    slim = objs if include_contours else [{k: v for k, v in o.items() if k != "contour_px"} for o in objs]
    return _j({"input_image_id": image_id, "n_objects": len(objs), "objects": slim,
               "spatial": ops.pairwise_nearest(objs, r.pixel_size_um), "pixel_size_um": r.pixel_size_um})


@tool("image", "Compare two images quantitatively (sharpness, SNR, noise, saturation, SSIM).")
def compare_images(exp: Experiment, image_id_a: str, image_id_b: str) -> dict:
    a, ra = _img(exp, image_id_a)
    b, rb = _img(exp, image_id_b)
    return _j(ops.compare_images(a, b, _obj(ra), _obj(rb), _mod(ra)))


# ------------------------------------------------------------------ spectrum tools (ODMR)
def _spec(exp: Experiment, spectrum_id: str):
    rec = exp.store.records.get(spectrum_id)
    if rec is None or rec.data_type != "spectrum":
        raise KeyError(f"unknown spectrum_id {spectrum_id}")
    a = exp.store.get(spectrum_id)
    return a[0], a[1], rec


@tool("spectrum", "Detect resonance dips (peaks) in an ODMR spectrum with prominence relative to noise.")
def detect_spectral_peaks(exp: Experiment, spectrum_id: str) -> dict:
    from ..analysis import odmr_ops
    f, y, _ = _spec(exp, spectrum_id)
    return _j(odmr_ops.detect_peaks(f, y))


@tool("spectrum", "Correct a slow spectral baseline (fits off-resonance points, divides). Creates a NEW processed spectrum; the raw one is untouched.")
def correct_spectral_baseline(exp: Experiment, spectrum_id: str) -> dict:
    from ..analysis import odmr_ops
    f, y, rec = _spec(exp, spectrum_id)
    pk = odmr_ops.detect_peaks(f, y)["peaks"]
    out, params = odmr_ops.correct_baseline(f, y, pk)
    new = exp.add_processed_spectrum(spectrum_id, out, "baseline-correction", params)
    return _j({"output_spectrum_id": new.image_id, "input_spectrum_id": spectrum_id, "artifact_id": new.artifact_id, "algorithm": new.algorithm, "parameters": params})


@tool("spectrum", "Analyze an ODMR spectrum: quality (SNR, contrast), peak detection and a weighted Lorentzian fit with measured 1-sigma uncertainties and bias-field estimate.")
def analyze_spectrum(exp: Experiment, spectrum_id: str, fit: bool = True) -> dict:
    from ..analysis import odmr_ops
    f, y, rec = _spec(exp, spectrum_id)
    q = odmr_ops.quality(f, y)
    res = {"spectrum_id": spectrum_id, "quality": q}
    if fit and q["peaks"]:
        res["fit"] = odmr_ops.fit_lorentzians(f, y, q["peaks"])
    return _j(res)


# ------------------------------------------------------------------ instrument tools (read-only or via gateway)
@tool("instrument", "Read the current instrument state (read-only).")
def get_instrument_state(exp: Experiment) -> dict:
    return _j(exp.adapter.get_instrument_state())


async def _via_gateway(exp: Experiment, tool_name: str, args: dict, agent: str, purpose: str) -> dict:
    """MCP/agent entry for hardware tools: always creates a proposal and runs the full safety lifecycle."""
    p = exp.executor.make_proposal(agent, tool_name, args, purpose=purpose or f"external call to {tool_name}")
    import asyncio
    task = asyncio.ensure_future(exp.executor.submit(p))
    for _ in range(40):  # wait briefly; if approval is needed, return the pending proposal immediately
        if task.done() or p.status.value == "WAITING_FOR_APPROVAL":
            break
        await asyncio.sleep(0.25)
    return _j({"proposal_id": p.proposal_id, "status": p.status.value, "result": p.result, "error": p.error,
               "block_reason": p.block_reason, "safety": p.safety.model_dump(mode="json") if p.safety else None})


@tool("instrument", "Propose moving the stage (x, y in um). Passes the safety gateway.", mutates=True)
async def move_stage(exp: Experiment, x: float, y: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "move_stage", {"x": x, "y": y}, agent, purpose)


@tool("instrument", "Propose setting focus (z in um). Passes the safety gateway.", mutates=True)
async def set_focus(exp: Experiment, z: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_focus", {"z": z}, agent, purpose)


@tool("instrument", "Propose running autofocus. Passes the safety gateway.", mutates=True)
async def autofocus(exp: Experiment, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "autofocus", {}, agent, purpose)


@tool("instrument", "Propose setting exposure (ms). Passes the safety gateway.", mutates=True)
async def set_exposure(exp: Experiment, milliseconds: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_exposure", {"milliseconds": milliseconds}, agent, purpose)


@tool("instrument", "Propose setting illumination power (%). Passes the safety gateway.", mutates=True)
async def set_illumination(exp: Experiment, power: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_illumination", {"power": power}, agent, purpose)


@tool("instrument", "Propose changing the objective magnification. Passes the safety gateway.", mutates=True)
async def set_objective(exp: Experiment, magnification: int, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_objective", {"magnification": magnification}, agent, purpose)


@tool("instrument", "ODMR: propose setting the laser power (mW). Passes the safety gateway.", mutates=True)
async def set_laser_power(exp: Experiment, mw: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_laser_power", {"mw": mw}, agent, purpose)


@tool("instrument", "ODMR: propose setting the microwave power (dBm). Passes the safety gateway.", mutates=True)
async def set_mw_power(exp: Experiment, dbm: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_mw_power", {"dbm": dbm}, agent, purpose)


@tool("instrument", "ODMR: propose setting the microwave frequency sweep range (GHz). Passes the safety gateway.", mutates=True)
async def set_freq_range(exp: Experiment, start: float, stop: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_freq_range", {"start": start, "stop": stop}, agent, purpose)


@tool("instrument", "ODMR: propose setting the number of frequency points. Passes the safety gateway.", mutates=True)
async def set_n_points(exp: Experiment, n: int, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_n_points", {"n": n}, agent, purpose)


@tool("instrument", "ODMR: propose setting the per-point dwell (ms). Passes the safety gateway.", mutates=True)
async def set_point_dwell(exp: Experiment, ms: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_point_dwell", {"ms": ms}, agent, purpose)


@tool("instrument", "ODMR: propose setting the number of averaged sweeps. Passes the safety gateway.", mutates=True)
async def set_averages(exp: Experiment, n: int, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_averages", {"n": n}, agent, purpose)


@tool("instrument", "ODMR: propose acquiring one spectrum with the current settings. Passes the safety gateway.", mutates=True)
async def acquire_spectrum(exp: Experiment, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "acquire_spectrum", {}, agent, purpose)


@tool("instrument", "SEM: propose setting the beam voltage (kV). Passes the safety gateway.", mutates=True)
async def set_beam_voltage(exp: Experiment, kv: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_beam_voltage", {"kv": kv}, agent, purpose)


@tool("instrument", "SEM: propose setting the beam current (pA). Passes the safety gateway.", mutates=True)
async def set_beam_current(exp: Experiment, pa: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_beam_current", {"pa": pa}, agent, purpose)


@tool("instrument", "SEM: propose setting the pixel dwell time (us). Passes the safety gateway.", mutates=True)
async def set_dwell_time(exp: Experiment, us: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_dwell_time", {"us": us}, agent, purpose)


@tool("instrument", "SEM: propose setting the magnification. Passes the safety gateway.", mutates=True)
async def set_magnification(exp: Experiment, mag: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_magnification", {"mag": mag}, agent, purpose)


@tool("instrument", "SEM: propose setting the stigmator (x, y in [-1, 1]). Passes the safety gateway.", mutates=True)
async def set_stigmation(exp: Experiment, x: float, y: float, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "set_stigmation", {"x": x, "y": y}, agent, purpose)


@tool("instrument", "Propose acquiring an image. Passes the safety gateway.", mutates=True)
async def capture_image(exp: Experiment, agent: str = "mcp_client", purpose: str = "") -> dict:
    return await _via_gateway(exp, "capture_image", {}, agent, purpose)


# ------------------------------------------------------------------ experimental tools
@tool("experiment", "Design a controlled one-factor-at-a-time parameter sweep with a predicted dose/time cost.")
def design_parameter_sweep(exp: Experiment, parameter: str = "exposure_ms", values: list[float] | None = None) -> dict:
    st = exp.adapter.get_instrument_state()
    if parameter != "exposure_ms":
        raise ValueError("only exposure_ms sweeps are implemented in the MVP")
    vals = sorted(values or [5, 10, 20, 40, 80, 160, 320, 640])
    allowed = [v for v in vals if LIMITS.exposure_min_ms <= v <= LIMITS.exposure_max_ms]
    ill = st["illumination_pct"]
    order = list(allowed) + [allowed[0]]          # final repeat of the first value = bleaching/drift control
    dose = sum(ill * v / 1000 for v in order)
    t = sum(v / 1000 + 0.05 for v in order)
    return _j({"parameter": parameter, "values": allowed, "order": order, "held_constant": {
        "illumination_pct": ill, "gain": st["gain"], "focus_um": st["focus_um"], "stage_um": [st["stage_x_um"], st["stage_y_um"]],
        "objective": st["objective"]}, "controls": "last frame repeats the first setting to quantify photobleaching drift",
        "predicted_dose": dose, "predicted_acquisition_time_s": t, "n_frames": len(order),
        "rationale": "Change exactly one parameter (exposure); everything else fixed. Increasing order; repeat of first value measures drift."})


@tool("experiment", "Compare experimental results across images for a swept parameter and recommend a setting.")
def compare_experimental_results(exp: Experiment, image_ids: list[str], parameter: str = "exposure_ms",
                                 snr_target: float = 20.0, max_saturated_pct: float = 0.1) -> dict:
    rows = []
    for iid in image_ids:
        a, r = _img(exp, iid)
        q = ops.assess_image_quality(a, _obj(r), _mod(r))
        rows.append({"image_id": iid, parameter: r.instrument_parameters.get(parameter), "mean_counts": q["brightness"]["mean"],
                     "p99_counts": q["brightness"]["p99"], "noise_sigma": q["noise"]["noise_sigma_counts"], "snr": q["noise"]["snr"],
                     "saturated_pct": q["saturation"]["saturated_pct"], "acquisition_time_s": r.metrics.get("acquisition_time_s"),
                     "dose": r.instrument_parameters.get("dose")})
    ok = [x for x in rows if x["snr"] >= snr_target and x["saturated_pct"] <= max_saturated_pct]
    rec = min(ok, key=lambda x: x[parameter]) if ok else None
    return _j({"rows": rows, "criteria": {"snr_min": snr_target, "saturated_pct_max": max_saturated_pct},
               "recommended": rec, "method": "smallest swept value meeting SNR and saturation constraints (lowest dose/time)"})


@tool("experiment", "Estimate dose and acquisition time for a planned set of captures at given settings.")
def estimate_resource_usage(exp: Experiment, n_captures: int = 1, illumination_pct: float | None = None,
                            exposure_ms: float | None = None) -> dict:
    st = exp.adapter.get_instrument_state()
    if st.get("modality") == "odmr":
        from ..microscope import odmr_physics as OP
        e = OP.energy_mj(st["laser_mw"], st["n_points"], st["dwell_ms"], st["n_avg"]) * n_captures
        return _j({"dose": e, "dose_remaining_before": st["dose_remaining"], "dose_remaining_after": st["dose_remaining"] - e, "fraction_of_remaining": e / max(st["dose_remaining"], 1e-9),
                   "time_s": n_captures * st["acq_time_s"], "unit": "mJ laser energy", "note": "laser power x acquisition time x acquisitions"})
    if st.get("modality") == "sem":
        from ..microscope.sem_physics import frame_dose, frame_time_s
        d = frame_dose(st["beam_current_pa"], st["dwell_us"], st["magnification"]) * n_captures
        return _j({"dose": d, "dose_remaining_before": st["dose_remaining"], "dose_remaining_after": st["dose_remaining"] - d,
                   "fraction_of_remaining": d / max(st["dose_remaining"], 1e-9), "time_s": n_captures * frame_time_s(st["dwell_us"]),
                   "unit": "e-/nm^2 (local)", "note": "local beam dose density per frame x frames"})
    ill = st["illumination_pct"] if illumination_pct is None else illumination_pct
    ex = st["exposure_ms"] if exposure_ms is None else exposure_ms
    dose = ill * ex / 1000 * n_captures
    return _j({"dose": dose, "dose_remaining_before": st["dose_remaining"], "dose_remaining_after": st["dose_remaining"] - dose,
               "fraction_of_remaining": dose / max(st["dose_remaining"], 1e-9), "time_s": n_captures * (ex / 1000 + 0.05),
               "unit": "%*s", "note": "dose = illumination % x exposure s (simulator budget)"})


@tool("experiment", "Generate an evidence-grounded experiment report (structured + markdown).")
def generate_experiment_report(exp: Experiment) -> dict:
    from ..report import build_report
    return _j(build_report(exp))


# ------------------------------------------------------------------ future modalities (NOT implemented: not exposed)
_FUTURE = {
    "analyze_raman_spectrum": "No Raman modality implemented.",
    "analyze_hyperspectral_cube": "No hyperspectral modality implemented.",
    "analyze_surface_topography": "No AFM/topography modality implemented.",
    "analyze_force_distance_curve": "No force spectroscopy modality implemented.",
}
for _n, _r in _FUTURE.items():
    REGISTRY[_n] = Tool(_n, "modality", f"[future] {_n}", None, available=False, reason=_r)


def listing() -> list[dict]:
    return [{"name": t.name, "category": t.category, "description": t.description, "available": t.available,
             "reason": t.reason, "mutates_instrument": t.mutates_instrument, "params": t.schema()} for t in REGISTRY.values()]


async def call(exp: Experiment, name: str, **kw) -> dict:
    """In-process tool call with a structured call log (used for the timeline's tool call/params/result view)."""
    t = REGISTRY[name]
    if not t.available or not t.fn:
        raise RuntimeError(f"tool {name} unavailable: {t.reason}")
    t0 = time.time()
    res = t.fn(exp, **kw)
    if inspect.isawaitable(res):
        res = await res
    exp.tool_log.append({"tool": name, "params": kw, "duration_s": time.time() - t0, "ts": t0})
    return res
