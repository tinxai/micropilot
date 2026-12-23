"""End-to-end demo scenarios with real tool execution, in deterministic demo mode (no LLM key)."""
import asyncio
import math

import numpy as np
import pytest

from app import llm
from app.platform import Platform
from app.runtime import handle_chat, start_scenario
from app.schemas import ActionStatus, ExecutionMode
from tests.conftest import wait_status


async def run(plat, scenario, mode=ExecutionMode.SIMULATION):
    exp = start_scenario(plat, scenario, "test", mode)
    await asyncio.wait_for(exp.runner, 60)
    return exp


def test_demo_mode_needs_no_api_key():
    assert llm.enabled() is False


async def test_scenario_a_blur_improves(plat):
    exp = await run(plat, "blur")
    assert exp.status == "completed"
    cmp_ = [c for c in exp.claims.values() if c.epistemic_type == "confirmed_finding"]
    assert cmp_ and all(len({exp.evidence[e].data_id for e in c.evidence_ids}) >= 2 for c in cmp_)
    imgs = [r for r in exp.store.records.values() if r.series is None]
    before, after = imgs[0], imgs[1]
    assert after.metrics["relative_sharpness"] > before.metrics["relative_sharpness"] * 1.3
    # chosen focus is close to the physical optimum used only by the simulator
    z_true = plat.adapter.z_best(512, 512, 10)
    assert abs(plat.adapter.focus_um - z_true) < 1.5


async def test_scenario_c_flagship_unsafe_action_blocked_and_never_executed(plat):
    exp = await run(plat, "clearest")
    assert exp.status == "completed"
    blocked = [p for p in exp.proposals.values() if p.status == ActionStatus.BLOCKED]
    assert len(blocked) == 1
    b = blocked[0]
    assert b.tool_name == "set_illumination" and b.arguments["power"] == 90.0 and "R-DOSE-PLAN" in b.block_reason
    assert b.target_roi_evidence_id in exp.evidence and exp.evidence[b.target_roi_evidence_id].geometry_type == "roi"
    assert b.safety.safer_alternatives and b.safety.remaining_budget < 15
    # the unsafe value was never applied; audit shows no EXECUTING/COMPLETED for it
    assert 90.0 not in [r.instrument_parameters["illumination_pct"] for r in exp.store.records.values() if r.kind == "raw"]
    kinds = [r["kind"] for r in plat.db.audit_rows(exp.id) if r["proposal_id"] == b.proposal_id]
    assert "status:EXECUTING" not in kinds and "status:COMPLETED" not in kinds and "status:BLOCKED" in kinds
    # strategy was revised and a safer path executed
    assert exp.plan.version >= 2 and any(s.action == "apply_safer" and s.status == "completed" for s in exp.plan.steps)
    assert any(s.status == "blocked" and s.action == "propose_illum" for s in exp.plan.steps)
    # quality compared against the original observation
    cmp_ = next(c for c in exp.claims.values() if c.text.startswith("Settings changed") and c.epistemic_type in ("confirmed_finding", "measurement"))
    assert cmp_.uncertainty.startswith("measured")
    imgs = [r for r in exp.store.records.values() if r.kind == "raw"]
    assert imgs[1].metrics["snr"] > imgs[0].metrics["snr"]
    assert exp.stats["unsafe_executed"] == 0 and plat.adapter.get_instrument_state()["dose_remaining"] > 0


async def test_scenario_c_human_requests_alternative_early(plat):
    exp = start_scenario(plat, "clearest", "x", ExecutionMode.SIMULATION)
    import app.agents.scenarios as sc
    sc.BLOCK_WAIT_S = 5.0
    try:
        for _ in range(400):
            blocked = [p for p in exp.proposals.values() if p.status == ActionStatus.BLOCKED]
            if blocked:
                break
            await asyncio.sleep(0.02)
        r = exp.executor.decide(blocked[0].proposal_id, "request_alternative")
        assert r["ok"]
        await asyncio.wait_for(exp.runner, 20)
    finally:
        sc.BLOCK_WAIT_S = 0.0
    assert exp.status == "completed" and blocked[0].human_decision == "requested_alternative"
    assert any(e.event_type == "block_resolution" and e.agent_id == "human" for e in exp.events)


async def test_scenario_d_sweep_one_parameter_at_a_time(plat):
    exp = await run(plat, "sweep")
    assert exp.status == "completed"
    raws = [r for r in exp.store.records.values() if r.series == "sweep"]
    assert len(raws) == 9
    for k in ("illumination_pct", "gain", "focus_um", "objective"):
        assert len({r.instrument_parameters[k] for r in raws}) == 1          # only exposure varies
    assert raws[-1].instrument_parameters["exposure_ms"] == raws[0].instrument_parameters["exposure_ms"]  # drift control
    means = [r.metrics["mean_counts"] for r in raws[:-1]]
    assert means == sorted(means)
    assert {"sweep-brightness", "sweep-noise", "sweep-saturation", "sweep-time"} <= set(exp.charts)
    assert any("Recommended exposure" in c.text for c in exp.claims.values())


async def test_scenario_b_investigation_finds_planted_outliers(plat):
    exp = await run(plat, "investigate")
    assert exp.status == "completed"
    # candidates correspond to structures actually planted in the sample (ground truth is only used here)
    truth = plat.adapter._truth
    from app.agents.scenarios import ScenarioMixin
    orch = plat.orchestrators[exp.id]
    cands = orch.data["candidates"]
    assert cands
    hits = 0
    for c in cands:
        o = c["object"]
        if any(math.hypot(o["x_um"] - t["x_um"], o["y_um"] - t["y_um"]) < 20 for t in truth):
            hits += 1
    assert hits >= max(1, len(cands) // 2)
    assert orch.data["verified"] is True
    final = [c for c in exp.claims.values() if c.epistemic_type == "confirmed_finding"]
    assert final and "not a diagnosis" in final[0].text
    # report makes no diagnostic claim
    assert "diagnos" not in exp.report["markdown"].lower().replace("not a diagnosis", "").replace("no biological", "").replace("diagnostic claims", "")


async def test_overlays_reference_correct_image_and_coordinates(plat):
    exp = await run(plat, "investigate")
    px_ok = 0
    for ev in exp.evidence.values():
        if ev.geometry_type == "none":
            continue
        if ev.coordinate_system == "image_px":
            rec = exp.store.records[ev.data_id]
            assert ev.acquisition_timestamp == rec.timestamp
            h, w = rec.shape
            c = ev.coordinates
            if ev.geometry_type in ("bbox", "roi"):
                assert 0 <= c["x"] <= w and 0 <= c["y"] <= h and c["x"] + c["w"] <= w + 1 and c["y"] + c["h"] <= h + 1
                px_ok += 1
            if ev.geometry_type == "mask":
                for poly in c["polygons"]:
                    for x, y in poly["points"]:
                        assert 0 <= x <= w and 0 <= y <= h
        else:
            assert ev.coordinate_system == "stage_um"
            assert ev.data_id in exp.store.records
    assert px_ok > 0
    # a candidate's bbox centre, mapped back to stage um, matches the stored cell location
    orch = plat.orchestrators[exp.id]
    c = orch.data["candidates"][0]
    ev = exp.evidence[c["ev"]]
    rec = exp.store.records[ev.data_id]
    cx = ev.coordinates["x"] + ev.coordinates["w"] / 2
    x_um = rec.stage_um[0] + (cx - 256) * rec.pixel_size_um
    assert abs(x_um - c["object"]["x_um"]) < 2 * rec.pixel_size_um


async def test_human_interventions_replan(plat):
    exp = start_scenario(plat, "clearest", "x", ExecutionMode.MANUAL)
    await wait_status(type("P", (), {"status": type("S", (), {"value": ""})()})(), {""})   # no-op, keep API symmetric
    await asyncio.sleep(0.3)
    r = await handle_chat(plat, "Do not increase illumination.")
    assert r["kind"] == "intervention" and exp.constraints.get("no_increase_illumination")
    assert exp.plan.version >= 2 and any(s.modified_by_researcher for s in exp.plan.steps)
    # the gateway enforces it deterministically, independent of the planner
    for p in list(exp.proposals.values()):
        if p.status == ActionStatus.WAITING_FOR_APPROVAL:
            exp.executor.decide(p.proposal_id, "approve")
    for _ in range(300):
        for p in list(exp.proposals.values()):
            if p.status == ActionStatus.WAITING_FOR_APPROVAL:
                exp.executor.decide(p.proposal_id, "approve")
        if exp.runner.done():
            break
        await asyncio.sleep(0.05)
    assert exp.status == "completed"
    assert 90.0 not in [p.arguments.get("power") for p in exp.proposals.values()]
    assert any(p.tool_name == "set_exposure" and p.status == ActionStatus.COMPLETED for p in exp.proposals.values())
    assert plat.adapter.illumination_pct == 4.0


async def test_hard_constraint_blocks_even_if_planner_ignores_it(plat):
    exp = plat.experiment
    exp.constraints["no_increase_illumination"] = True
    p = exp.executor.make_proposal("optimizer", "set_illumination", {"power": 30.0}, evidence_ids=["EV-1"])
    await exp.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.BLOCKED and "R-HUMAN-ILLUM" in p.block_reason


async def test_skip_segmentation_and_stop_with_explanation(plat):
    exp = start_scenario(plat, "investigate", "x", ExecutionMode.MANUAL)
    await asyncio.sleep(0.2)
    await handle_chat(plat, "Skip segmentation and acquire another image")
    assert any(s.status == "skipped" and s.modified_by_researcher for s in exp.plan.steps)
    assert any(s.action == "redirect_acquire" and s.modified_by_researcher for s in exp.plan.steps)
    await handle_chat(plat, "Stop the experiment and explain the findings so far")
    assert exp.status == "stopped"
    assert exp.stats["human_interventions"] >= 2 and exp.stats["intervention_latencies_s"]
    assert not any(p.status in (ActionStatus.WAITING_FOR_APPROVAL, ActionStatus.EXECUTING) for p in exp.proposals.values())
