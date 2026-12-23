"""ODMR instrument: physics, real Lorentzian fitting with measured uncertainties, detector/laser safety, scenarios (synthetic data)."""
import asyncio

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.analysis import odmr_ops as O
from app.main import create_app
from app.microscope import odmr_physics as P
from app.microscope.virtual_odmr import VirtualODMRAdapter
from app.platform import Platform
from app.runtime import start_scenario
from app.schemas import ActionStatus, ExecutionMode


@pytest.fixture
def od():
    return Platform(db_path=":memory:", adapter=VirtualODMRAdapter(), mode=ExecutionMode.SIMULATION)


def mk(exp, tool, args, agent="human"):
    return exp.executor.make_proposal(agent, tool, args, evidence_ids=["EV-x"])


async def test_fit_recovers_true_field_with_honest_uncertainty():
    m = VirtualODMRAdapter()
    errs, covered = [], 0
    for seed in range(8):
        m.rng = np.random.default_rng(100 + seed)
        m.reset(f_start=2.765, f_stop=2.978, n_points=361, n_avg=20)
        r = await m.acquire_spectrum()
        q = O.quality(r.freq_ghz, r.counts)
        fit = O.fit_lorentzians(r.freq_ghz, r.counts, q["peaks"])
        assert fit["ok"] and 0.7 < fit["reduced_chi2"] < 1.4
        errs.append(abs(fit["b_mt"] - 2.0))
        covered += abs(fit["b_mt"] - 2.0) < 3 * fit["b_err_mt"]            # quoted 1-sigma errors should cover the truth
        assert abs(fit["components"][0]["fwhm_mhz"] - P.linewidth_mhz(5.0, 0.0)) < 1.0
    assert max(errs) < 0.01 and covered >= 7


async def test_physics_responds_to_laser_and_averages():
    m = VirtualODMRAdapter()
    snr = {}
    for name, kw in {"low": dict(laser_mw=2.0, dwell_ms=2.0, n_avg=3), "more_avg": dict(laser_mw=2.0, dwell_ms=2.0, n_avg=48)}.items():
        m.reset(**kw)
        r = await m.acquire_spectrum()
        snr[name] = O.quality(r.freq_ghz, r.counts)["snr"]
    assert snr["more_avg"] > snr["low"] * 2.5                              # 16x averages => ~4x SNR
    assert P.contrast(1, 0) > P.contrast(40, 0) and P.linewidth_mhz(40, 0) > P.linewidth_mhz(1, 0)      # power broadening


async def test_raw_spectrum_untouched_by_baseline_correction(od):
    exp = od.experiment
    p = mk(exp, "acquire_spectrum", {})
    await exp.executor.submit(p, auto_approve=True)
    sid = p.result["spectrum_ids"][0]
    h = exp.store.records[sid].sha256
    from app.tools import registry as tools
    r = await tools.call(exp, "correct_spectral_baseline", spectrum_id=sid)
    rec = exp.store.records[r["output_spectrum_id"]]
    assert exp.store.verify(sid) and exp.store.records[sid].sha256 == h
    assert rec.parent_image_id == sid and rec.algorithm == "baseline-correction" and rec.algorithm_params["method"]
    assert abs(np.median(exp.store.get(rec.image_id)[1]) - 1.0) < 0.02       # normalised to ~1 off resonance


async def test_odmr_unsafe_commands_blocked_with_detector_rule(od):
    exp = od.experiment
    v0 = od.adapter.state_version
    for tool, args, rule in [("set_laser_power", {"mw": 40.0}, "R-DETECTOR"), ("set_laser_power", {"mw": 500.0}, "R-LASER"), ("set_mw_power", {"dbm": 40.0}, "R-MW"),
                             ("set_freq_range", {"start": 3.0, "stop": 2.0}, "R-FREQ"), ("set_n_points", {"n": 10 ** 6}, "R-POINTS"), ("capture_image", {}, "R-CAP"), ("move_stage", {"x": 1, "y": 1}, "R-CAP")]:
        p = mk(exp, tool, args)
        await exp.executor.submit(p, auto_approve=True)
        assert p.status == ActionStatus.BLOCKED and rule in p.block_reason, (tool, p.block_reason)
    assert od.adapter.state_version == v0 and od.adapter.laser_mw == 5.0


async def test_odmr_heating_and_energy_budget_rules(od):
    exp = od.experiment
    od.adapter.laser_mw = 18.0
    od.adapter.mw_dbm = 12.0
    p = mk(exp, "set_laser_power", {"mw": 19.0})
    await exp.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.COMPLETED                              # 19 mW < heating threshold: fine
    od.adapter.laser_mw = 25.0
    q = mk(exp, "set_laser_power", {"mw": 31.0})
    await exp.executor.submit(q, auto_approve=True)
    assert q.status == ActionStatus.BLOCKED and "R-HEATING" in q.block_reason
    od.adapter.reset(energy_used=2990.0)
    r = mk(exp, "acquire_spectrum", {})
    await exp.executor.submit(r, auto_approve=True)
    assert r.status == ActionStatus.BLOCKED and "R-DOSE" in r.block_reason


async def test_odmr_flagship_detector_block_never_executed(od):
    exp = start_scenario(od, "odmr_safe", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 60)
    assert exp.status == "completed"
    b = [p for p in exp.proposals.values() if p.status == ActionStatus.BLOCKED]
    assert len(b) == 1 and b[0].arguments == {"mw": 40.0} and "R-DETECTOR" in b[0].block_reason and b[0].safety.safer_alternative_args
    kinds = [r["kind"] for r in od.db.audit_rows(exp.id) if r["proposal_id"] == b[0].proposal_id]
    assert "status:EXECUTING" not in kinds
    specs = [r for r in exp.store.records.values() if r.kind == "raw"]
    assert 40.0 not in [r.instrument_parameters["laser_mw"] for r in specs] and max(r.instrument_parameters["laser_mw"] for r in specs) <= 20
    assert specs[1].metrics["snr"] > specs[0].metrics["snr"]
    assert P.count_rate_mcps(od.adapter.laser_mw) < 10


async def test_odmr_find_scenario_fits_field_and_cross_checks(od):
    exp = start_scenario(od, "odmr_find", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 60)
    assert exp.status == "completed"
    c = next(c for c in exp.claims.values() if c.text.startswith("Bias field B"))
    assert c.epistemic_type == "confirmed_finding" and c.uncertainty.startswith("measured") and "consistent" in c.text
    b = float(c.text.split("B = ")[1].split(" +/-")[0])
    assert abs(b - 2.0) < 0.02
    assert len({exp.evidence[e].data_id for e in c.evidence_ids}) >= 2               # survey + zoom spectra
    assert any(ev.geometry_type == "band" and ev.coordinate_system == "freq_ghz" for ev in exp.evidence.values())


async def test_odmr_power_sweep_one_factor_and_recommendation(od):
    exp = start_scenario(od, "odmr_power", "x", ExecutionMode.SIMULATION)
    await asyncio.wait_for(exp.runner, 90)
    assert exp.status == "completed"
    sp = [r for r in exp.store.records.values() if r.series == "sweep"]
    assert len(sp) == 8 and sp[-1].instrument_parameters["laser_mw"] == sp[0].instrument_parameters["laser_mw"]
    for k in ("mw_dbm", "f_start_ghz", "f_stop_ghz", "n_points", "dwell_ms", "n_avg"):
        assert len({r.instrument_parameters[k] for r in sp}) == 1
    rec = next(c for c in exp.claims.values() if c.text.startswith("Recommended laser power"))
    mw = float(rec.text.split("power: ")[1].split(" mW")[0])
    assert P.count_rate_mcps(mw) <= 8.0 and {"sweep-fom", "sweep-contrast"} <= set(exp.charts)


def test_odmr_modality_endpoint_and_spectrum_api():
    plat = Platform(db_path=":memory:", mode=ExecutionMode.SIMULATION)
    with TestClient(create_app(plat)) as c:
        assert c.post("/api/modality", json={"modality": "odmr"}).json()["modality"] == "odmr"
        assert c.post("/api/experiments", json={"scenario": "sweep"}).status_code == 409
        r = c.post("/api/manual/acquire_spectrum", json={}).json()
        assert r["status"] == "COMPLETED"
        sid = r["result"]["spectrum_ids"][0]
        d = c.get(f"/api/spectra/{sid}").json()
        assert len(d["freq_ghz"]) == len(d["counts"]) == 201
        assert c.get(f"/api/images/{sid}.png").status_code == 404                 # spectra are not images
        assert c.post("/api/manual/set_laser_power", json={"mw": 45}).json()["status"] == "BLOCKED"
