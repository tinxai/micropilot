"""Hard safety, human control, concurrency and lifecycle guarantees."""
import asyncio
import dataclasses

import pytest

from app import executor as executor_mod
from app.microscope.virtual import VirtualMicroscopeAdapter
from app.platform import Platform
from app.safety import SafetyContext, assess, combine
from app.schemas import ActionStatus, ExecutionMode
from tests.conftest import wait_status

pytestmark = pytest.mark.asyncio


def mk(exp, agent, tool, args, evidence=("EV-x",)):
    return exp.executor.make_proposal(agent, tool, args, purpose="test", evidence_ids=list(evidence))


async def test_unsafe_commands_blocked_before_execution(plat):
    exp = plat.experiment
    v0 = plat.adapter.state_version
    state0 = plat.adapter.get_instrument_state()
    cases = [("move_stage", {"x": 5000, "y": 10}), ("set_exposure", {"milliseconds": 99999}), ("set_illumination", {"power": 150}),
             ("set_focus", {"z": 500}), ("set_objective", {"magnification": 7}), ("acquire_spectrum", {})]
    for tool, args in cases:
        p = mk(exp, "human", tool, args)
        await exp.executor.submit(p, auto_approve=True)
        assert p.status == ActionStatus.BLOCKED, (tool, p.status)
    assert plat.adapter.state_version == v0                       # nothing executed
    assert plat.adapter.get_instrument_state() == state0


async def test_invalid_combination_and_dose_blocked(plat):
    exp = plat.experiment
    plat.adapter.objective = 40
    p = mk(exp, "optimizer", "set_illumination", {"power": 80})
    await exp.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.BLOCKED and "R-COMBO-1" in p.block_reason


async def test_unsupported_capability_blocked(plat):
    p = mk(plat.experiment, "human", "acquire_spectrum", {})
    await plat.experiment.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.BLOCKED and "R-CAP" in p.block_reason


async def test_human_rejection_prevents_execution(manual_plat):
    exp = manual_plat.experiment
    p = mk(exp, "optimizer", "set_exposure", {"milliseconds": 80.0})
    t = asyncio.ensure_future(exp.executor.submit(p))
    assert await wait_status(p, {"WAITING_FOR_APPROVAL"}) == "WAITING_FOR_APPROVAL"
    exp.executor.decide(p.proposal_id, "reject")
    await t
    assert p.status == ActionStatus.REJECTED
    assert manual_plat.adapter.exposure_ms == 50.0                # unchanged


async def test_human_approval_executes(manual_plat):
    exp = manual_plat.experiment
    p = mk(exp, "optimizer", "set_exposure", {"milliseconds": 80.0})
    t = asyncio.ensure_future(exp.executor.submit(p))
    await wait_status(p, {"WAITING_FOR_APPROVAL"})
    exp.executor.decide(p.proposal_id, "approve")
    await t
    assert p.status == ActionStatus.COMPLETED and manual_plat.adapter.exposure_ms == 80.0


async def test_blocked_proposal_cannot_be_approved(plat):
    exp = plat.experiment
    p = mk(exp, "optimizer", "set_exposure", {"milliseconds": 99999})
    await exp.executor.submit(p)
    r = exp.executor.decide(p.proposal_id, "approve")
    assert r["ok"] is False and p.status == ActionStatus.BLOCKED


async def test_human_can_modify_before_approval(manual_plat):
    exp = manual_plat.experiment
    p = mk(exp, "optimizer", "set_exposure", {"milliseconds": 80.0})
    t = asyncio.ensure_future(exp.executor.submit(p))
    await wait_status(p, {"WAITING_FOR_APPROVAL"})
    exp.executor.decide(p.proposal_id, "modify", {"milliseconds": 30.0})
    await asyncio.sleep(0.2)
    assert p.status == ActionStatus.WAITING_FOR_APPROVAL and p.proposed_value == 30.0   # re-validated, awaiting approval again
    exp.executor.decide(p.proposal_id, "approve")
    await t
    assert manual_plat.adapter.exposure_ms == 30.0


async def test_pause_prevents_new_instrument_commands(plat):
    exp = plat.experiment
    exp.set_status("running")
    exp.pause()
    p = mk(exp, "controller", "set_exposure", {"milliseconds": 60.0})
    t = asyncio.ensure_future(exp.executor.submit(p, auto_approve=True))
    await asyncio.sleep(0.3)
    assert p.status == ActionStatus.VALIDATING and plat.adapter.exposure_ms == 50.0
    exp.resume()
    await t
    assert p.status == ActionStatus.COMPLETED and plat.adapter.exposure_ms == 60.0


async def test_stop_cancels_pending_and_calls_adapter_stop(manual_plat):
    exp = manual_plat.experiment
    exp.set_status("running")
    called = []
    orig = manual_plat.adapter.stop_acquisition

    async def spy():
        called.append(1)
        return await orig()
    manual_plat.adapter.stop_acquisition = spy
    ps = [mk(exp, "optimizer", "set_exposure", {"milliseconds": 70.0}), mk(exp, "controller", "move_stage", {"x": 300.0, "y": 300.0})]
    ts = [asyncio.ensure_future(exp.executor.submit(p)) for p in ps]
    for p in ps:
        await wait_status(p, {"WAITING_FOR_APPROVAL"})
    await exp.stop("test")
    await asyncio.gather(*ts)
    assert all(p.status == ActionStatus.CANCELLED for p in ps)
    assert called and manual_plat.adapter.exposure_ms == 50.0
    # a proposal submitted after stop never executes
    p3 = mk(exp, "controller", "set_exposure", {"milliseconds": 90.0})
    await exp.executor.submit(p3, auto_approve=True)
    assert p3.status == ActionStatus.CANCELLED and manual_plat.adapter.exposure_ms == 50.0


async def test_conflicting_proposals_from_different_agents_rejected(manual_plat):
    exp = manual_plat.experiment
    a = mk(exp, "optimizer", "set_exposure", {"milliseconds": 80.0})
    ta = asyncio.ensure_future(exp.executor.submit(a))
    await wait_status(a, {"WAITING_FOR_APPROVAL"})
    b = mk(exp, "controller", "set_exposure", {"milliseconds": 200.0})
    await exp.executor.submit(b)
    assert b.status == ActionStatus.BLOCKED and "R-CONFLICT" in b.block_reason
    exp.executor.decide(a.proposal_id, "reject")
    await ta


async def test_commands_are_serialised():
    class Probe(VirtualMicroscopeAdapter):
        active = 0
        peak = 0

        async def set_exposure(self, ms):
            Probe.active += 1
            Probe.peak = max(Probe.peak, Probe.active)
            await asyncio.sleep(0.05)
            r = await super().set_exposure(ms)
            Probe.active -= 1
            return r
    plat = Platform(db_path=":memory:", adapter=Probe(), mode=ExecutionMode.SIMULATION)
    exp = plat.experiment
    # same agent, so no conflict; they must still run one at a time
    ps = [mk(exp, "controller", "set_exposure", {"milliseconds": float(10 + i)}) for i in range(4)]
    await asyncio.gather(*[exp.executor.submit(p) for p in ps])
    assert Probe.peak == 1 and all(p.status == ActionStatus.COMPLETED for p in ps)


async def test_stale_proposal_is_revalidated(manual_plat):
    exp = manual_plat.experiment
    p = mk(exp, "optimizer", "set_exposure", {"milliseconds": 80.0})
    t = asyncio.ensure_future(exp.executor.submit(p))
    await wait_status(p, {"WAITING_FOR_APPROVAL"})
    v_at_proposal = p.instrument_state_version
    # researcher changes exposure manually while the proposal waits -> state version moves on
    m = mk(exp, "human", "set_exposure", {"milliseconds": 55.0}, evidence=())
    await exp.executor.submit(m, auto_approve=True)
    assert manual_plat.adapter.state_version > v_at_proposal
    exp.executor.decide(p.proposal_id, "approve")
    await asyncio.sleep(0.3)
    assert p.revalidation_count >= 1                              # re-validated instead of blindly executed
    assert p.current_value == 55.0                                # preview refreshed
    assert p.status == ActionStatus.WAITING_FOR_APPROVAL          # approval was for a different before->after change
    assert manual_plat.adapter.exposure_ms == 55.0
    exp.executor.decide(p.proposal_id, "approve")
    await t
    assert p.status == ActionStatus.COMPLETED and manual_plat.adapter.exposure_ms == 80.0


async def test_acquisition_timeout_fails_and_stops(plat, monkeypatch):
    class Slow(VirtualMicroscopeAdapter):
        stopped = False

        async def capture_image(self):
            await asyncio.sleep(5)

        async def stop_acquisition(self):
            Slow.stopped = True
            return await super().stop_acquisition()
    pl = Platform(db_path=":memory:", adapter=Slow(), mode=ExecutionMode.SIMULATION)
    monkeypatch.setattr(executor_mod, "LIMITS", dataclasses.replace(executor_mod.LIMITS, acquisition_timeout_s=0.2))
    p = mk(pl.experiment, "controller", "capture_image", {})
    await pl.experiment.executor.submit(p)
    assert p.status == ActionStatus.FAILED and "timeout" in p.error and Slow.stopped


async def test_modes_gate_approval(plat):
    exp = plat.experiment
    # supervised: low risk auto-executes, elevated risk waits
    low = mk(exp, "controller", "capture_image", {})
    await exp.executor.submit(low)
    assert low.status == ActionStatus.COMPLETED
    hi = mk(exp, "optimizer", "set_illumination", {"power": 55.0})
    t = asyncio.ensure_future(exp.executor.submit(hi))
    assert await wait_status(hi, {"WAITING_FOR_APPROVAL", "COMPLETED"}) == "WAITING_FOR_APPROVAL"
    exp.executor.decide(hi.proposal_id, "reject")
    await t
    # simulation autonomy: same action executes automatically (still hard-checked)
    exp.set_mode(ExecutionMode.SIMULATION)
    hi2 = mk(exp, "optimizer", "set_illumination", {"power": 55.0})
    await exp.executor.submit(hi2)
    assert hi2.status == ActionStatus.COMPLETED


async def test_semantic_layer_can_never_override_hard_block(plat):
    exp = plat.experiment
    ctx = SafetyContext(state=plat.adapter.get_instrument_state(), capabilities=plat.adapter.get_capabilities(), mode=ExecutionMode.SIMULATION)
    det = assess("set_exposure", {"milliseconds": 10 ** 6}, ctx)
    assert det.hard_blocked
    out = combine(det, semantic_block=False, semantic_approval=False, notes=["LLM says this is fine"])
    assert out.hard_blocked and out.verdict == "block"
    # and the semantic layer can escalate a permitted action
    ok = assess("capture_image", {}, ctx)
    assert combine(ok, semantic_approval=True).human_required


async def test_audit_log_is_hash_chained_and_append_only(plat):
    exp = plat.experiment
    p = mk(exp, "human", "set_exposure", {"milliseconds": 77.0}, evidence=())
    await exp.executor.submit(p, auto_approve=True)
    assert plat.db.verify_audit_chain()
    rows = plat.db.audit_rows(exp.id)
    assert [r["kind"] for r in rows if r["proposal_id"] == p.proposal_id][0] == "status:PROPOSED"
    with pytest.raises(Exception):
        plat.db.conn.execute("UPDATE audit SET kind='x'")
    with pytest.raises(Exception):
        plat.db.conn.execute("DELETE FROM audit")
