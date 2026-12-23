"""SEM modality: simulator physics, SEM safety rules, scenarios, modality switching (all synthetic data)."""
import asyncio
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.analysis import ops
from app.main import create_app
from app.microscope.virtual_sem import AST_TRUE, VirtualSEMAdapter
from app.platform import Platform
from app.runtime import start_scenario
from app.schemas import ActionStatus, ExecutionMode


@pytest.fixture
def sem():
    return Platform(db_path=":memory:", adapter=VirtualSEMAdapter(), mode=ExecutionMode.SIMULATION)


def mk(exp, tool, args, agent="human"):
    return exp.executor.make_proposal(agent, tool, args, evidence_ids=["EV-x"])


async def test_sem_physics_responds_to_controls():
    m = VirtualSEMAdapter()
    out = {}
    for name, kw in {"good": dict(), "defocus": dict(dz=7), "astig": dict(stig=(0.0, 0.0))}.items():
        m.reset(dwell_us=10.0)
        m.focus_um = m.z_best(m.stage_x, m.stage_y) + kw.get("dz", 0)
        m.stig_x, m.stig_y = kw.get("stig", AST_TRUE)
        out[name] = ops.assess_image_quality((await m.capture_image()).image, 12000, "sem")
    assert out["defocus"]["blur"]["relative_sharpness"] < 0.7 < out["good"]["blur"]["relative_sharpness"]
    assert out["astig"]["astigmatism"] > 0.15 > out["good"]["astigmatism"] and any(i["code"] == "astigmatism" for i in out["astig"]["issues"])
    snrs = []
    for dw in (0.5, 5):
        m.reset(dwell_us=dw); m.stig_x, m.stig_y = AST_TRUE
        snrs.append(ops.estimate_noise((await m.capture_image()).image)["snr"])
    assert snrs[1] > snrs[0] * 1.8                                      # more dose => higher SNR


async def test_sem_beam_damage_is_local_and_irreversible():
    m = VirtualSEMAdapter()
    m.reset(dwell_us=50.0, beam_current_pa=100.0)
    a = (await m.capture_image()).image.astype(float)
    used1 = m.get_instrument_state()["dose_used"]
    for _ in range(3):
        await m.capture_image()
    assert m.get_instrument_state()["dose_used"] > used1 * 3
    await m.move_stage(1.5, 1.5)                                         # fresh area: damage did not follow us
    assert m.get_instrument_state()["dose_used"] == 0.0
    await m.move_stage(10.24, 10.24)
    assert m.get_instrument_state()["sample_condition"]["label"] != "pristine"


async def test_sem_unsafe_commands_blocked(sem):
    exp = sem.experiment
    v0 = sem.adapter.state_version
    for tool, args in [("set_beam_voltage", {"kv": 80.0}), ("set_beam_current", {"pa": 5000.0}), ("set_dwell_time", {"us": 1000.0}), ("set_magnification", {"mag": 1e6}),
                       ("set_stigmation", {"x": 3.0, "y": 0.0}), ("move_stage", {"x": 99.0, "y": 1.0}), ("set_exposure", {"milliseconds": 10.0}), ("acquire_spectrum", {})]:
        p = mk(exp, tool, args)
        await exp.executor.submit(p, auto_approve=True)
        assert p.status == ActionStatus.BLOCKED, tool
    assert sem.adapter.state_version == v0


async def test_sem_beam_sensitive_voltage_rule_and_dose_rules(sem):
    exp = sem.experiment
    sem.adapter.beam_sensitive = True
    p = mk(exp, "set_beam_voltage", {"kv": 20.0})
    await exp.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.BLOCKED and "R-SENS-KV" in p.block_reason and p.safety.safer_alternative_args
    sem.adapter.beam_sensitive = False
    sem.adapter.damage[:] = 1450.0                                       # nearly exhausted local budget
    q = mk(exp, "capture_image", {})
    await exp.executor.submit(q, auto_approve=True)
    assert q.status == ActionStatus.BLOCKED and "R-DOSE" in q.block_reason


async def test_sem_flagship_unsafe_dwell_blocked_and_never_executed(sem):
    exp = start_scenario(sem, "sem_safe", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 60)
    assert exp.status == "completed"
    b = [p for p in exp.proposals.values() if p.status == ActionStatus.BLOCKED]
    assert len(b) == 1 and b[0].tool_name == "set_dwell_time" and b[0].arguments["us"] == 100.0 and "R-DOSE-PLAN" in b[0].block_reason
    kinds = [r["kind"] for r in sem.db.audit_rows(exp.id) if r["proposal_id"] == b[0].proposal_id]
    assert "status:EXECUTING" not in kinds
    raws = [r for r in exp.store.records.values() if r.kind == "raw"]
    assert 100.0 not in [r.instrument_parameters["dwell_us"] for r in raws] and raws[1].metrics["snr"] > raws[0].metrics["snr"] * 2
    assert sem.adapter.get_instrument_state()["dose_remaining"] > 0


async def test_sem_focus_scenario_finds_physical_optimum(sem):
    exp = start_scenario(sem, "sem_focus", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 90)
    assert exp.status == "completed"
    a = sem.adapter
    assert abs(a.focus_um - a.z_best(a.stage_x, a.stage_y)) < 1.5
    assert math.hypot(a.stig_x - AST_TRUE[0], a.stig_y - AST_TRUE[1]) < 0.12
    imgs = [r for r in exp.store.records.values() if r.series is None]
    assert imgs[-1].metrics["relative_sharpness"] > imgs[0].metrics["relative_sharpness"] * 1.3 and imgs[-1].metrics["astigmatism"] < 0.1


async def test_sem_dwell_sweep_and_particle_sizes_match_ground_truth(sem):
    exp = start_scenario(sem, "sem_dwell", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 90)
    assert exp.status == "completed" and {"sweep-snr", "sweep-saturation", "particles-hist"} <= set(exp.charts)
    shots = [r for r in exp.store.records.values() if r.series == "sweep"]
    assert len({r.instrument_parameters["beam_current_pa"] for r in shots}) == 1 and shots[-1].instrument_parameters["dwell_us"] == shots[0].instrument_parameters["dwell_us"]
    claim = next(c for c in exp.claims.values() if "particles measured" in c.text)
    med = float(claim.text.split("median diameter ")[1].split(" nm")[0])
    assert abs(med - 190.0) < 25                                         # simulator's true median particle diameter is ~190 nm


def test_modality_switch_endpoint_and_scenario_guard():
    plat = Platform(db_path=":memory:", mode=ExecutionMode.SIMULATION)
    with TestClient(create_app(plat)) as c:
        assert c.post("/api/experiments", json={"scenario": "sem_focus"}).status_code == 409      # light microscope active
        assert c.post("/api/modality", json={"modality": "sem"}).json()["modality"] == "sem"
        assert c.get("/api/state").json()["instrument"]["modality"] == "sem"
        assert c.post("/api/manual/set_beam_voltage", json={"kv": 80}).json()["status"] == "BLOCKED"
        assert c.post("/api/manual/capture_image", json={}).json()["status"] == "COMPLETED"
        assert c.post("/api/experiments", json={"scenario": "blur"}).status_code == 409           # needs the light microscope
        assert c.post("/api/modality", json={"modality": "xray"}).status_code == 400
