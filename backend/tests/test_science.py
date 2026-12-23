"""Scientific data integrity: provenance, raw immutability, tool availability, MCP exposure."""
import asyncio

import numpy as np
import pytest

from app.analysis import ops
from app.mcp_server import build_mcp
from app.schemas import ExecutionMode
from app.tools import registry as tools


async def capture(plat):
    exp = plat.experiment
    p = exp.executor.make_proposal("human", "capture_image", {})
    await exp.executor.submit(p, auto_approve=True)
    return p.result["image_ids"][0]


async def test_raw_data_unchanged_after_processing(plat):
    exp = plat.experiment
    iid = await capture(plat)
    h0 = exp.store.records[iid].sha256
    snapshot = exp.store.get(iid).copy()
    outs = [await tools.call(exp, "denoise_image", image_id=iid, method="gaussian"),
            await tools.call(exp, "enhance_contrast", image_id=iid, method="clahe"),
            await tools.call(exp, "segment_cells", image_id=iid),
            await tools.call(exp, "assess_image_quality", image_id=iid)]
    assert exp.store.verify(iid) and exp.store.records[iid].sha256 == h0
    assert np.array_equal(exp.store.get(iid), snapshot)
    assert not exp.store.get(iid).flags.writeable
    with pytest.raises(ValueError):
        exp.store.get(iid)[0, 0] = 1
    # every processed image records algorithm, parameters, input image and output artifact
    for o in outs[:2]:
        rec = exp.store.records[o["output_image_id"]]
        assert rec.kind == "processed" and rec.parent_image_id == iid and rec.algorithm and rec.algorithm_params and rec.artifact_id
        assert o["input_image_id"] == iid and o["artifact_id"] == rec.artifact_id
    with pytest.raises(ValueError):
        exp.store.save_image(exp.store.records[iid], snapshot)          # raw ids are write-once


async def test_provenance_guard_downgrades_unsupported_claims(plat):
    exp = plat.experiment
    c = exp.add_claim("Exposure improved quality.", "confirmed_finding", [])
    assert c.epistemic_type == "hypothesis" and "Downgraded" in c.flagged
    iid = await capture(plat)
    ev = exp.make_evidence(iid, "none", {}, "x", 1.0, "u", "m")
    c2 = exp.add_claim("Single-image claim", "confirmed_finding", [ev.evidence_id])
    assert c2.epistemic_type == "measurement" and "Not confirmed" in c2.flagged
    c3 = exp.add_claim("Predicted gain", "prediction", [ev.evidence_id])
    assert "prediction" in c3.uncertainty
    assert not any(ch.isdigit() and "%" in (c.uncertainty or "") for ch in (c.uncertainty or ""))      # no fabricated confidence %


def test_quality_metrics_respond_to_physics():
    import asyncio
    from app.microscope.virtual import VirtualMicroscopeAdapter
    m = VirtualMicroscopeAdapter()

    async def go():
        out = {}
        for dz in (0, 14):
            m.reset(illumination_pct=30.0)
            m.focus_um = m.z_best(m.stage_x, m.stage_y, 10) + dz
            out[("dz", dz)] = ops.assess_image_quality((await m.capture_image()).image)
        for ill, ex in ((3, 20), (100, 400)):
            m.reset(illumination_pct=float(ill), exposure_ms=float(ex))
            out[("ex", ill)] = ops.assess_image_quality((await m.capture_image()).image)
        return out
    r = asyncio.run(go())
    assert r[("dz", 14)]["blur"]["relative_sharpness"] < 0.7 < 0.95 < r[("dz", 0)]["blur"]["relative_sharpness"] + 0.06
    assert r[("ex", 3)]["noise"]["snr"] < 8 and any(i["code"] == "low_snr" for i in r[("ex", 3)]["issues"])
    assert r[("ex", 100)]["saturation"]["saturated_pct"] > 1.0


def test_photobleaching_reduces_signal_locally():
    import asyncio
    from app.microscope.virtual import VirtualMicroscopeAdapter
    m = VirtualMicroscopeAdapter()

    async def go():
        m.reset(illumination_pct=60.0, exposure_ms=200.0)
        a = (await m.capture_image()).image.astype(float)
        for _ in range(6):
            await m.capture_image()
        b = (await m.capture_image()).image.astype(float)
        return np.percentile(a, 99) - 100, np.percentile(b, 99) - 100
    a, b = asyncio.run(go())
    assert b < a * 0.9


async def test_limited_fov_and_magnification_reveal_different_regions(plat):
    from app.microscope.virtual import VirtualMicroscopeAdapter
    m: VirtualMicroscopeAdapter = plat.adapter
    a = (await m.capture_image()).image
    await m.move_stage(300.0, 300.0)
    b = (await m.capture_image()).image
    assert np.abs(a.astype(float) - b.astype(float)).mean() > 5
    m.stage_x = m.stage_y = 20.0                                       # FOV hangs over the sample edge -> dark region
    e = (await m.capture_image()).image
    assert (e[:30, :30] <= 110).mean() > 0.9


def test_future_modalities_not_exposed():
    names = {t["name"]: t for t in tools.listing()}
    for n in ("analyze_raman_spectrum", "analyze_hyperspectral_cube", "analyze_surface_topography", "analyze_force_distance_curve"):
        assert names[n]["available"] is False and names[n]["reason"]
    for n in ("assess_image_quality", "capture_image", "design_parameter_sweep", "generate_experiment_report", "analyze_spectrum", "detect_spectral_peaks", "correct_spectral_baseline"):
        assert names[n]["available"] is True


async def test_mcp_server_exposes_only_available_tools_and_gates_hardware(plat):
    from fastmcp import Client
    plat.default_mode = ExecutionMode.MANUAL
    plat.experiment.mode = ExecutionMode.MANUAL
    mcp = build_mcp(plat)
    async with Client(mcp) as c:
        listed = {t.name for t in await c.list_tools()}
        assert "assess_image_quality" in listed and "move_stage" in listed
        assert "analyze_raman_spectrum" not in listed and "analyze_force_distance_curve" not in listed and "analyze_spectrum" in listed
        bad = await c.call_tool("move_stage", {"x": 99999.0, "y": 1.0})
        assert bad.data["status"] == "BLOCKED"                          # MCP callers hit the same hard gateway
        waiting = await c.call_tool("set_exposure", {"milliseconds": 80.0})
        assert waiting.data["status"] == "WAITING_FOR_APPROVAL"        # manual mode: needs a human
        assert plat.adapter.exposure_ms == 50.0
        st = await c.call_tool("get_instrument_state", {})
        assert st.data["exposure_ms"] == 50.0
    for p in plat.experiment.proposals.values():
        plat.experiment.executor.decide(p.proposal_id, "reject") if p.status.value == "WAITING_FOR_APPROVAL" else None
