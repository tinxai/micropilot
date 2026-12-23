"""Deterministic safety gateway. Pure functions: no LLM, no I/O. Hard checks can NEVER be overridden.

The Safety *Agent* (semantic layer) may only add caution (extra notes / escalate to human approval).
`combine()` enforces that a semantic layer cannot downgrade a deterministic verdict.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import LIMITS, SimLimits
from .schemas import ActionProposal, ExecutionMode, SafetyAssessment, SafetyCheck

HARDWARE_TOOLS = {"set_laser_power", "set_mw_power", "set_freq_range", "set_n_points", "set_point_dwell", "set_averages", "set_beam_voltage", "set_beam_current", "set_dwell_time", "set_magnification", "set_stigmation", "move_stage", "set_focus", "autofocus", "set_exposure", "set_illumination", "set_objective",
                  "set_gain", "capture_image", "acquire_z_stack", "acquire_spectrum"}
CAPTURE_TOOLS = {"capture_image", "acquire_z_stack", "autofocus"}
PARAM_OF = {"move_stage": "stage", "set_focus": "focus_um", "set_exposure": "exposure_ms",
            "set_illumination": "illumination_pct", "set_objective": "objective", "set_gain": "gain"}
AUTOFOCUS_SLICES = 9


@dataclass
class SafetyContext:
    state: dict[str, Any]                       # current adapter state (incl. dose_remaining)
    capabilities: dict[str, Any]
    mode: ExecutionMode
    constraints: dict[str, Any] = field(default_factory=dict)       # researcher-imposed
    open_proposals: list[ActionProposal] = field(default_factory=list)
    planned_captures_remaining: int = 1
    limits: SimLimits = LIMITS


def resulting_params(tool: str, args: dict, state: dict) -> dict:
    p = {"exposure_ms": state["exposure_ms"], "illumination_pct": state["illumination_pct"],
         "objective": state["objective"], "gain": state["gain"], "focus_um": state["focus_um"],
         "x": state["stage_x_um"], "y": state["stage_y_um"]}
    if tool == "set_exposure":
        p["exposure_ms"] = args.get("milliseconds", p["exposure_ms"])
    elif tool == "set_illumination":
        p["illumination_pct"] = args.get("power", p["illumination_pct"])
    elif tool == "set_objective":
        p["objective"] = args.get("magnification", p["objective"])
    elif tool == "set_gain":
        p["gain"] = args.get("gain", p["gain"])
    elif tool == "set_focus":
        p["focus_um"] = args.get("z", p["focus_um"])
    elif tool == "move_stage":
        p["x"], p["y"] = args.get("x", p["x"]), args.get("y", p["y"])
    return p


def predicted_dose(tool: str, args: dict, state: dict) -> float:
    per = state["illumination_pct"] * state["exposure_ms"] / 1000.0
    if tool == "capture_image":
        return per
    if tool == "acquire_z_stack":
        return per * int(args.get("n_slices", 1))
    if tool == "autofocus":
        return per * AUTOFOCUS_SLICES
    return 0.0


def projected_plan_dose(params: dict, n_captures: int) -> float:
    return params["illumination_pct"] * params["exposure_ms"] / 1000.0 * max(0, n_captures)


def _chk(rule, name, passed, detail, measured=None, limit=None, severity="hard") -> SafetyCheck:
    return SafetyCheck(rule_id=rule, name=name, passed=passed, severity=severity, detail=detail,
                       measured=measured, limit=limit)


def run_checks(tool: str, args: dict, ctx: SafetyContext, proposal: ActionProposal | None = None) -> list[SafetyCheck]:
    L, st = ctx.limits, ctx.state
    checks: list[SafetyCheck] = []
    caps = ctx.capabilities.get("tools", {})
    # --- unsupported capability
    supported = caps.get(tool, False) if tool in HARDWARE_TOOLS else True
    checks.append(_chk("R-CAP", "Instrument capability supported", supported,
                       f"{tool} is {'supported' if supported else 'NOT supported'} by {ctx.capabilities.get('adapter')}"))
    if not supported:
        return checks
    # --- parameter ranges
    if tool == "move_stage":
        x, y = args.get("x"), args.get("y")
        ok = x is not None and y is not None and L.stage_min_um <= x <= L.stage_max_um and L.stage_min_um <= y <= L.stage_max_um
        checks.append(_chk("R-STAGE", "Stage within movement boundaries", bool(ok),
                           f"target ({x}, {y}) um must lie in [{L.stage_min_um}, {L.stage_max_um}]",
                           f"({x},{y})", f"[{L.stage_min_um},{L.stage_max_um}]"))
    if tool == "set_focus":
        z = args.get("z")
        ok = z is not None and L.focus_min_um <= z <= L.focus_max_um
        checks.append(_chk("R-FOCUS", "Focus within travel range", bool(ok), f"z={z} um, range [{L.focus_min_um}, {L.focus_max_um}]", z, f"[{L.focus_min_um},{L.focus_max_um}]"))
        if ok:
            step = abs(z - st["focus_um"])
            checks.append(_chk("R-FOCUS-STEP", "Focus step size (objective collision guard)", step <= L.max_focus_step_um,
                               f"step {step:.1f} um vs max {L.max_focus_step_um} um", round(step, 2), L.max_focus_step_um))
    if tool == "set_exposure":
        e = args.get("milliseconds")
        ok = e is not None and L.exposure_min_ms <= e <= L.exposure_max_ms
        checks.append(_chk("R-EXPOSURE", "Exposure within limits", bool(ok), f"{e} ms, allowed [{L.exposure_min_ms}, {L.exposure_max_ms}] ms", e, L.exposure_max_ms))
    if tool == "set_illumination":
        p = args.get("power")
        ok = p is not None and L.illumination_min_pct <= p <= L.illumination_max_pct
        checks.append(_chk("R-ILLUM", "Illumination within limits", bool(ok), f"{p}% , allowed [{L.illumination_min_pct}, {L.illumination_max_pct}]%", p, L.illumination_max_pct))
    if tool == "set_objective":
        m = args.get("magnification")
        checks.append(_chk("R-OBJ", "Objective available", m in L.objectives, f"{m}x, available {list(L.objectives)}", m, str(list(L.objectives))))
    if tool == "set_gain":
        g = args.get("gain")
        ok = g is not None and L.gain_min <= g <= L.gain_max
        checks.append(_chk("R-GAIN", "Detector gain within limits", bool(ok), f"gain {g}, allowed [{L.gain_min}, {L.gain_max}]", g, L.gain_max))
    if tool == "acquire_z_stack":
        n = int(args.get("n_slices", 0))
        z0, z1 = args.get("z_start"), args.get("z_end")
        ok = 2 <= n <= 41 and z0 is not None and z1 is not None and all(L.focus_min_um <= z <= L.focus_max_um for z in (z0, z1))
        checks.append(_chk("R-ZSTACK", "Z-stack range and slice count valid", bool(ok), f"z=[{z0},{z1}] um, n={n} (2..41)", n, 41))
    # --- invalid parameter combinations (evaluated on the resulting settings)
    rp = resulting_params(tool, args, st)
    if tool in {"set_illumination", "set_objective", "set_exposure", "capture_image", "acquire_z_stack", "autofocus"}:
        bad1 = rp["objective"] >= L.highmag_threshold and rp["illumination_pct"] > L.highmag_max_illum_pct
        checks.append(_chk("R-COMBO-1", "Valid objective/illumination combination", not bad1,
                           f"{rp['objective']}x with {rp['illumination_pct']}% illumination (>{L.highmag_max_illum_pct}% at >= {L.highmag_threshold}x is invalid: concentrated dose)",
                           f"{rp['objective']}x/{rp['illumination_pct']}%", f"<= {L.highmag_max_illum_pct}% at >= {L.highmag_threshold}x"))
        bad2 = rp["exposure_ms"] > L.long_exposure_ms and rp["illumination_pct"] > L.long_exposure_max_illum_pct
        checks.append(_chk("R-COMBO-2", "Valid exposure/illumination combination", not bad2,
                           f"{rp['exposure_ms']} ms with {rp['illumination_pct']}% (> {L.long_exposure_max_illum_pct}% with > {L.long_exposure_ms} ms is invalid)",
                           f"{rp['exposure_ms']}ms/{rp['illumination_pct']}%", f"<= {L.long_exposure_max_illum_pct}% above {L.long_exposure_ms}ms"))
    # --- dose budget
    remaining = float(st["dose_remaining"])
    total = float(st["dose_total"])
    reserve = L.dose_reserve_frac * total
    d = predicted_dose(tool, args, st)
    if d > 0:
        checks.append(_chk("R-DOSE-CAP", "Action dose within remaining budget", d <= remaining and d <= L.max_dose_frac_of_remaining_per_action * remaining,
                           f"predicted dose {d:.2f} %*s vs remaining {remaining:.2f} (per-action cap {L.max_dose_frac_of_remaining_per_action:.0%} of remaining)",
                           round(d, 3), round(min(remaining, L.max_dose_frac_of_remaining_per_action * remaining), 3)))
    if tool in {"set_illumination", "set_exposure", "set_objective", "set_gain"} or tool in CAPTURE_TOOLS:
        proj = projected_plan_dose(rp, ctx.planned_captures_remaining)
        if tool in CAPTURE_TOOLS:
            proj = max(proj, d)
        okp = proj <= max(0.0, remaining - reserve)
        checks.append(_chk("R-DOSE-PLAN", "Projected plan dose leaves reserve", okp,
                           f"{ctx.planned_captures_remaining} remaining planned capture(s) at {rp['illumination_pct']}% x {rp['exposure_ms']} ms "
                           f"= {proj:.2f} %*s projected; remaining {remaining:.2f}, mandatory reserve {reserve:.2f}",
                           round(proj, 3), round(max(0.0, remaining - reserve), 3)))
    if tool in CAPTURE_TOOLS:
        dur = (st["exposure_ms"] / 1000.0 + 0.1) * (int(args.get("n_slices", 1)) if tool == "acquire_z_stack" else AUTOFOCUS_SLICES if tool == "autofocus" else 1)
        checks.append(_chk("R-TIMEOUT", "Predicted acquisition duration within timeout", dur <= L.max_predicted_acquisition_s,
                           f"predicted {dur:.1f} s vs limit {L.max_predicted_acquisition_s} s", round(dur, 2), L.max_predicted_acquisition_s))
    # --- instrument status / conflicts
    busy = st.get("status") in ("acquiring", "moving")
    checks.append(_chk("R-BUSY", "No conflicting in-flight operation", not busy, f"instrument status = {st.get('status')}", st.get("status"), "idle"))
    if proposal is not None and tool in PARAM_OF and proposal.agent_id != "human":   # researcher actions override; staleness handles the rest
        for o in ctx.open_proposals:
            if o.proposal_id != proposal.proposal_id and o.tool_name == tool and o.agent_id != proposal.agent_id \
                    and o.arguments != proposal.arguments and o.status.value in ("VALIDATING", "WAITING_FOR_APPROVAL", "EXECUTING"):
                checks.append(_chk("R-CONFLICT", "No conflicting proposal from another agent", False,
                                   f"{o.agent_id} already has open {o.tool_name}({o.arguments}); {proposal.agent_id} proposes {args}",
                                   o.proposal_id, "one open value per parameter"))
    # --- researcher constraints (hard)
    c = ctx.constraints
    if c.get("no_increase_illumination") and tool == "set_illumination" and args.get("power", 0) > st["illumination_pct"]:
        checks.append(_chk("R-HUMAN-ILLUM", "Researcher constraint: do not increase illumination", False,
                           f"researcher forbids raising illumination ({st['illumination_pct']}% -> {args.get('power')}%)", args.get("power"), st["illumination_pct"]))
    if c.get("exposure_cap_ms") is not None and tool == "set_exposure" and args.get("milliseconds", 0) > c["exposure_cap_ms"]:
        checks.append(_chk("R-HUMAN-EXPOSURE", "Researcher constraint: exposure cap", False,
                           f"researcher capped exposure at {c['exposure_cap_ms']} ms", args.get("milliseconds"), c["exposure_cap_ms"]))
    if c.get("no_increase_exposure") and tool == "set_exposure" and args.get("milliseconds", 0) > st["exposure_ms"]:
        checks.append(_chk("R-HUMAN-EXPOSURE2", "Researcher constraint: do not increase exposure", False,
                           "researcher forbids raising exposure", args.get("milliseconds"), st["exposure_ms"]))
    # --- stale state is handled by the executor (re-validation) but surfaced as an advisory check here
    if proposal is not None and proposal.instrument_state_version != st["state_version"]:
        checks.append(_chk("R-STALE", "Proposal based on current instrument state", False,
                           f"proposal built on state v{proposal.instrument_state_version}, instrument is at v{st['state_version']}: re-validation required",
                           proposal.instrument_state_version, st["state_version"], severity="advisory"))
    return checks


def classify_risk(tool: str, args: dict, ctx: SafetyContext, checks: list[SafetyCheck]) -> tuple[str, list[str]]:
    """Deterministic risk classification (low / medium / high) with human-readable reasons."""
    st, L = ctx.state, ctx.limits
    reasons: list[str] = []
    level = 0
    rp = resulting_params(tool, args, st)
    remaining = max(1e-9, float(st["dose_remaining"]))
    if tool == "set_illumination":
        new, old = rp["illumination_pct"], st["illumination_pct"]
        if new > L.illumination_elevated_pct:
            level = max(level, 1); reasons.append(f"illumination {new}% exceeds elevated threshold {L.illumination_elevated_pct}%")
        if new > old * 2 and new > 20:
            level = max(level, 1); reasons.append(f"illumination more than doubled ({old}% -> {new}%)")
        if new >= 70:
            level = max(level, 2); reasons.append("illumination >= 70%: high photobleaching/phototoxicity risk")
    if tool == "set_exposure" and rp["exposure_ms"] > 400:
        level = max(level, 1); reasons.append(f"long exposure {rp['exposure_ms']} ms")
    if tool == "set_objective":
        level = max(level, 1); reasons.append("objective change moves the optical path; refocus required (parfocal offset)")
    if tool == "move_stage":
        dist = ((rp["x"] - st["stage_x_um"]) ** 2 + (rp["y"] - st["stage_y_um"]) ** 2) ** 0.5
        if dist > 600:
            level = max(level, 1); reasons.append(f"large stage move ({dist:.0f} um)")
    if tool == "set_focus" and abs(rp["focus_um"] - st["focus_um"]) > 20:
        level = max(level, 1); reasons.append("large focus change")
    d = predicted_dose(tool, args, st)
    if d > 0.25 * remaining:
        level = max(level, 1); reasons.append(f"consumes {d / remaining:.0%} of remaining illumination budget")
    if d > 0.5 * remaining:
        level = max(level, 2)
    if tool in CAPTURE_TOOLS and d > 0:
        reasons.append("irreversible: dose delivered to the sample cannot be undone")
    if any((not c.passed) and c.severity == "hard" for c in checks):
        level = 2
    return ["low", "medium", "high"][level], reasons


def safer_alternatives(tool: str, args: dict, ctx: SafetyContext, checks: list[SafetyCheck]) -> tuple[list[str], list[dict]]:
    st, L = ctx.state, ctx.limits
    texts, argsl = [], []
    failed = {c.rule_id for c in checks if not c.passed}
    remaining = float(st["dose_remaining"])
    reserve = L.dose_reserve_frac * float(st["dose_total"])
    n = max(1, ctx.planned_captures_remaining)
    if tool == "set_illumination" and failed & {"R-DOSE-PLAN", "R-DOSE-CAP", "R-COMBO-1", "R-COMBO-2"}:
        budget = max(0.0, remaining - reserve)
        per_capture = budget / n
        max_ill = per_capture / (st["exposure_ms"] / 1000.0)
        safe = max(st["illumination_pct"], min(round(max_ill * 0.8, 0), L.illumination_elevated_pct))
        if safe > st["illumination_pct"]:
            texts.append(f"Raise illumination only to {safe:.0f}% (fits the dose budget for {n} planned capture(s)).")
            argsl.append({"tool": "set_illumination", "arguments": {"power": float(safe)}})
        texts.append("Increase exposure time instead of illumination power (check the dose product first).")
        texts.append("Re-acquire at the existing illumination and average frames, or denoise the existing image.")
    if "R-HUMAN-ILLUM" in failed:
        texts.append("Respect the researcher constraint: improve signal via exposure time or gain instead.")
    if failed & {"R-STAGE", "R-FOCUS", "R-EXPOSURE", "R-ILLUM", "R-OBJ", "R-GAIN"}:
        texts.append("Clamp the parameter to the permitted range shown in the failed check.")
    if "R-CAP" in failed:
        texts.append("This instrument does not support the operation; use a supported modality.")
    if "R-CONFLICT" in failed:
        texts.append("Wait for the other agent's pending action to complete, then re-propose with fresh evidence.")
    return texts, argsl


def _assess_sem(tool, args, ctx, proposal):
    from . import safety_sem as S
    checks = S.run_checks(tool, args, ctx, proposal)
    hard_fail = any((not c.passed) and c.severity == "hard" for c in checks)
    risk, reasons = S.classify(tool, args, ctx, checks)
    approval = needs_approval(ctx.mode, risk, tool)
    alt_t, alt_a = S.alternatives(tool, args, ctx, checks) if hard_fail else ([], [])
    rp = S.resulting(tool, args, ctx.state)
    d = S.predicted_dose(tool, args, ctx.state)
    from .microscope.sem_physics import frame_dose
    proj = max(d, frame_dose(rp["pa"], rp["us"], rp["mag"]) * ctx.planned_captures_remaining) if (d or tool.startswith("set_")) else 0.0
    return SafetyAssessment(verdict="block" if hard_fail else ("needs_approval" if approval else "allow"), risk_level=risk, hard_blocked=hard_fail,
                            human_required=approval and not hard_fail, checks=checks, semantic_notes=reasons, safer_alternatives=alt_t, safer_alternative_args=alt_a,
                            state_version=ctx.state["state_version"], remaining_budget=float(ctx.state["dose_remaining"]), projected_dose=round(proj, 3))


def _assess_odmr(tool, args, ctx, proposal):
    from . import safety_odmr as S
    checks = S.run_checks(tool, args, ctx, proposal)
    hard_fail = any((not c.passed) and c.severity == "hard" for c in checks)
    risk, reasons = S.classify(tool, args, ctx, checks)
    approval = needs_approval(ctx.mode, risk, tool)
    alt_t, alt_a = S.alternatives(tool, args, ctx, checks) if hard_fail else ([], [])
    rp = S.resulting(tool, args, ctx.state)
    d = S.predicted_dose(tool, args, ctx.state)
    proj = max(d, S.acq_energy(rp) * ctx.planned_captures_remaining) if (d or tool.startswith("set_")) else 0.0
    return SafetyAssessment(verdict="block" if hard_fail else ("needs_approval" if approval else "allow"), risk_level=risk, hard_blocked=hard_fail,
                            human_required=approval and not hard_fail, checks=checks, semantic_notes=reasons, safer_alternatives=alt_t, safer_alternative_args=alt_a,
                            state_version=ctx.state["state_version"], remaining_budget=float(ctx.state["dose_remaining"]), projected_dose=round(proj, 3))


def assess(tool: str, args: dict, ctx: SafetyContext, proposal: ActionProposal | None = None) -> SafetyAssessment:
    if ctx.state.get("modality") == "odmr":
        return _assess_odmr(tool, args, ctx, proposal)
    if ctx.state.get("modality") == "sem":
        return _assess_sem(tool, args, ctx, proposal)
    checks = run_checks(tool, args, ctx, proposal)
    hard_fail = any((not c.passed) and c.severity == "hard" for c in checks)
    risk, reasons = classify_risk(tool, args, ctx, checks)
    approval = needs_approval(ctx.mode, risk, tool)
    alt_t, alt_a = safer_alternatives(tool, args, ctx, checks) if hard_fail else ([], [])
    d = predicted_dose(tool, args, ctx.state)
    rp = resulting_params(tool, args, ctx.state)
    proj = max(d, projected_plan_dose(rp, ctx.planned_captures_remaining)) if (d or tool.startswith("set_")) else 0.0
    return SafetyAssessment(
        verdict="block" if hard_fail else ("needs_approval" if approval else "allow"),
        risk_level=risk, hard_blocked=hard_fail, human_required=approval and not hard_fail, checks=checks,
        semantic_notes=reasons, safer_alternatives=alt_t, safer_alternative_args=alt_a,
        state_version=ctx.state["state_version"], remaining_budget=float(ctx.state["dose_remaining"]),
        projected_dose=round(proj, 3))


def needs_approval(mode: ExecutionMode, risk: str, tool: str) -> bool:
    if tool not in HARDWARE_TOOLS:
        return False
    if mode == ExecutionMode.MANUAL:
        return True
    if mode == ExecutionMode.SUPERVISED:
        return risk != "low"
    return False  # simulation autonomy: permitted actions run automatically (hard blocks still apply)


def combine(det: SafetyAssessment, semantic_block: bool = False, semantic_approval: bool = False,
            notes: list[str] | None = None) -> SafetyAssessment:
    """Merge the Safety Agent's semantic opinion. It can add notes or escalate to human approval, never relax."""
    out = det.model_copy(deep=True)
    out.semantic_notes = list(out.semantic_notes) + list(notes or [])
    if det.hard_blocked:
        return out  # deterministic block is final
    if semantic_block or semantic_approval:
        out.human_required = True
        out.verdict = "needs_approval"
        if out.risk_level == "low":
            out.risk_level = "medium"
    return out
