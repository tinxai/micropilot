"""LLM layer, tested offline by stubbing the network call: validation, fallback, and 'LLM can't unblock'."""
import pytest

from app import brain, llm
from app.schemas import ActionStatus, ExecutionMode


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)
    holder = {}

    async def fake(system, user, **kw):
        return holder["reply"]
    monkeypatch.setattr(llm, "chat_json", fake)
    return holder


async def test_decide_validates_tool_and_numbers(plat, stub):
    exp = plat.experiment
    opts = {"set_exposure": {"milliseconds": [1, 1000]}}
    stub["reply"] = {"tool": "set_exposure", "arguments": {"milliseconds": "120"}, "rationale": "r", "expected_effect": "e"}
    r = await brain.decide(exp, "optimizer", "g", {}, opts)
    assert r["arguments"] == {"milliseconds": 120.0} and any(e.event_type == "llm_reasoning" for e in exp.events)
    stub["reply"] = {"tool": "rm_rf", "arguments": {}}
    assert await brain.decide(exp, "optimizer", "g", {}, opts) is None          # tool outside OPTIONS
    stub["reply"] = {"tool": "set_exposure", "arguments": {"wrong": 1}}
    assert await brain.decide(exp, "optimizer", "g", {}, opts) is None          # malformed arguments


async def test_llm_chosen_unsafe_action_is_still_blocked(plat, stub):
    exp = plat.experiment
    stub["reply"] = {"tool": "set_exposure", "arguments": {"milliseconds": 50000}, "rationale": "more is better", "expected_effect": ""}
    c = await brain.decide(exp, "optimizer", "g", {}, {"set_exposure": {"milliseconds": [1, 1000]}})
    p = exp.executor.make_proposal("optimizer", c["tool"], c["arguments"], evidence_ids=["EV-x"])
    await exp.executor.submit(p, auto_approve=True)
    assert p.status == ActionStatus.BLOCKED and plat.adapter.exposure_ms == 50.0


async def test_llm_safety_review_can_escalate_but_never_unblock(plat, stub):
    exp = plat.experiment
    stub["reply"] = {"concerns": ["looks fine to me"], "escalate": False}
    bad = exp.executor.make_proposal("optimizer", "set_exposure", {"milliseconds": 10 ** 6}, evidence_ids=["EV-x"])
    await exp.executor.submit(bad, auto_approve=True)
    assert bad.status == ActionStatus.BLOCKED                                    # LLM said "fine": still blocked
    exp.set_mode(ExecutionMode.SIMULATION)
    stub["reply"] = {"concerns": ["unclear benefit"], "escalate": True}
    ok = exp.executor.make_proposal("optimizer", "set_exposure", {"milliseconds": 60.0}, evidence_ids=["EV-x"])
    import asyncio
    t = asyncio.ensure_future(exp.executor.submit(ok))
    for _ in range(100):
        if ok.status == ActionStatus.WAITING_FOR_APPROVAL:
            break
        await asyncio.sleep(0.02)
    assert ok.status == ActionStatus.WAITING_FOR_APPROVAL and any("LLM review" in n for n in ok.safety.semantic_notes)
    exp.executor.decide(ok.proposal_id, "reject")
    await t


async def test_freeform_plan_validation(stub):
    good = {"kind": "plan", "objective": "o", "steps": [{"action": "read_state"}, {"action": "acquire", "args": {"key": "a", "label": "x"}},
            {"action": "assess_quality", "args": {"key": "a"}}, {"action": "report"}]}
    stub["reply"] = good
    assert await brain.plan_freeform("check the image please now") is not None
    for bad in ({**good, "steps": good["steps"][:-1]},                                              # no report
                {**good, "steps": [{"action": "read_state"}, {"action": "move_everything"}, {"action": "report"}]},   # unknown action
                {**good, "steps": [{"action": "read_state"}, {"action": "assess_quality", "args": {"key": "zz"}}, {"action": "report"}]},  # unknown key
                {"kind": "question"}):
        stub["reply"] = bad
        assert await brain.plan_freeform("anything goes here ok") is None
