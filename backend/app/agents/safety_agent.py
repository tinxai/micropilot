"""Safety & Verification Agent: semantic review layer ON TOP of the deterministic gateway.

It can add warnings and escalate to human approval. It can never relax or override a hard check
(see safety.combine). When an LLM is configured it may contribute extra notes, still advisory only.
"""
from __future__ import annotations

from ..schemas import ActionProposal, SafetyAssessment


class SafetyAgent:
    async def review(self, exp, p: ActionProposal, det: SafetyAssessment) -> dict:
        notes: list[str] = []
        escalate = False
        if p.agent_id in ("human", "system"):
            return {"notes": notes, "escalate": False}
        # insufficient scientific evidence for settings changes
        if p.tool_name.startswith("set_") and not p.evidence_ids:
            notes.append("Insufficient evidence: this parameter change cites no supporting measurement.")
            escalate = True
        # contradiction: brightening a frame that already shows saturation
        for eid in p.evidence_ids:
            ev = exp.evidence.get(eid)
            if ev and ev.kind == "measurement" and isinstance(ev.measurement, (int, float)) and ev.unit == "% saturated":
                if ev.measurement > 0.5 and p.tool_name in ("set_illumination", "set_exposure") \
                        and (p.proposed_value or 0) > (p.current_value or 0):
                    notes.append(f"Possible artifact conflict: evidence shows {ev.measurement:.2f}% saturated pixels, yet the proposal increases signal.")
                    escalate = True
        # conflicting agent proposals on same parameter
        if any(c.rule_id == "R-CONFLICT" and not c.passed for c in det.checks):
            notes.append("Agent conflict detected: another agent has an open proposal for the same parameter.")
        # irreversible dose
        if p.tool_name in ("capture_image", "acquire_z_stack", "autofocus"):
            notes.append("Irreversible: delivered illumination dose (and any photobleaching) cannot be undone.")
        # low remaining budget advisory
        s = exp.adapter.get_instrument_state()
        if s["dose_remaining"] < 0.25 * s["dose_total"] and p.tool_name in ("capture_image", "acquire_z_stack", "autofocus"):
            notes.append(f"Budget low: only {s['dose_remaining']:.1f} of {s['dose_total']:.0f} %*s remain.")
        # LLM semantic review: advisory only. Skipped for trivial low-risk captures to keep latency down.
        from .. import brain
        if p.tool_name != "capture_image" or det.risk_level != "low":
            r = await brain.safety_review(exp, p, [f"{c.rule_id}:{'ok' if c.passed else 'FAIL'} {c.detail}" for c in det.checks],
                                          {"predicted_dose_this_action": det.projected_dose, "dose_remaining": det.remaining_budget, "risk_level": det.risk_level, "dose_total": s["dose_total"]})
            if r:
                notes += [f"LLM review: {c}" for c in r["concerns"]]
                escalate = escalate or r["escalate"]
        return {"notes": notes, "escalate": escalate}

    def verify_claims(self, exp) -> list[str]:
        """Flag unsupported claims; never present a hypothesis as a verified conclusion."""
        flagged = []
        for c in exp.claims.values():
            if c.epistemic_type in ("measurement", "observation", "confirmed_finding") and not c.evidence_ids:
                c.flagged = "unsupported"
                flagged.append(c.claim_id)
        return flagged
