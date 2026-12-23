"""Deterministic SEM safety rules (simulator-specific limits). Same contract as safety.py: hard failures => BLOCKED."""
from __future__ import annotations

from .config import SEM
from .microscope.sem_physics import frame_dose, frame_time_s
from .schemas import ActionProposal, SafetyAssessment, SafetyCheck

SEM_PARAM_TOOLS = {"set_beam_voltage", "set_beam_current", "set_dwell_time", "set_magnification", "set_stigmation", "set_focus", "move_stage"}
SEM_CAPTURE = {"capture_image", "acquire_z_stack", "autofocus"}


def _chk(rule, name, passed, detail, measured=None, limit=None, severity="hard"):
    return SafetyCheck(rule_id=rule, name=name, passed=passed, severity=severity, detail=detail, measured=measured, limit=limit)


def resulting(tool: str, a: dict, st: dict) -> dict:
    p = {"kv": st["beam_kv"], "pa": st["beam_current_pa"], "us": st["dwell_us"], "mag": st["magnification"], "sx": st["stig_x"], "sy": st["stig_y"],
         "z": st["focus_um"], "x": st["stage_x_um"], "y": st["stage_y_um"]}
    m = {"set_beam_voltage": {"kv": "kv"}, "set_beam_current": {"pa": "pa"}, "set_dwell_time": {"us": "us"}, "set_magnification": {"mag": "mag"},
         "set_stigmation": {"x": "sx", "y": "sy"}, "set_focus": {"z": "z"}, "move_stage": {"x": "x", "y": "y"}}.get(tool, {})
    for k, dst in m.items():
        if k in a and a[k] is not None:
            p[dst] = a[k]
    return p


def predicted_dose(tool: str, a: dict, st: dict) -> float:
    d = frame_dose(st["beam_current_pa"], st["dwell_us"], st["magnification"])
    return d * (int(a.get("n_slices", 1)) if tool == "acquire_z_stack" else 9 if tool == "autofocus" else 1) if tool in SEM_CAPTURE else 0.0


def run_checks(tool: str, a: dict, ctx, proposal: ActionProposal | None) -> list[SafetyCheck]:
    st, L = ctx.state, SEM
    out: list[SafetyCheck] = []
    caps = ctx.capabilities.get("tools", {})
    ok_cap = caps.get(tool, False)
    out.append(_chk("R-CAP", "Instrument capability supported", ok_cap, f"{tool} is {'supported' if ok_cap else 'NOT supported'} by {ctx.capabilities.get('adapter')}"))
    if not ok_cap:
        return out
    rng = lambda v, lo, hi: v is not None and lo <= v <= hi
    if tool == "set_beam_voltage":
        v = a.get("kv"); out.append(_chk("R-KV", "Beam voltage within limits", rng(v, L.kv_min, L.kv_max), f"{v} kV, allowed [{L.kv_min}, {L.kv_max}]", v, L.kv_max))
    if tool == "set_beam_current":
        v = a.get("pa"); out.append(_chk("R-CURRENT", "Beam current within limits", rng(v, L.current_min_pa, L.current_max_pa), f"{v} pA, allowed [{L.current_min_pa}, {L.current_max_pa}]", v, L.current_max_pa))
    if tool == "set_dwell_time":
        v = a.get("us"); out.append(_chk("R-DWELL", "Dwell time within limits", rng(v, L.dwell_min_us, L.dwell_max_us), f"{v} us, allowed [{L.dwell_min_us}, {L.dwell_max_us}]", v, L.dwell_max_us))
    if tool == "set_magnification":
        v = a.get("mag"); out.append(_chk("R-MAG", "Magnification within limits", rng(v, L.mag_min, L.mag_max), f"{v}x, allowed [{L.mag_min:.0f}, {L.mag_max:.0f}]", v, L.mag_max))
    if tool == "set_stigmation":
        x, y = a.get("x"), a.get("y"); out.append(_chk("R-STIG", "Stigmator within range", rng(x, -L.stig_max, L.stig_max) and rng(y, -L.stig_max, L.stig_max), f"({x}, {y}) must lie in [-{L.stig_max}, {L.stig_max}]", f"({x},{y})", L.stig_max))
    if tool == "set_focus":
        z = a.get("z"); ok = rng(z, L.focus_min_um, L.focus_max_um)
        out.append(_chk("R-FOCUS", "Focus within range", ok, f"z={z} um, range [{L.focus_min_um}, {L.focus_max_um}]", z, L.focus_max_um))
        if ok:
            step = abs(z - st["focus_um"]); out.append(_chk("R-FOCUS-STEP", "Focus step size", step <= L.max_focus_step_um, f"step {step:.1f} um vs max {L.max_focus_step_um}", round(step, 2), L.max_focus_step_um))
    if tool == "move_stage":
        x, y = a.get("x"), a.get("y")
        out.append(_chk("R-STAGE", "Stage within movement boundaries", rng(x, L.stage_min_um, L.stage_max_um) and rng(y, L.stage_min_um, L.stage_max_um), f"({x}, {y}) um must lie in [{L.stage_min_um}, {L.stage_max_um}]", f"({x},{y})", f"[{L.stage_min_um},{L.stage_max_um}]"))
    if tool == "acquire_z_stack":
        n = int(a.get("n_slices", 0)); z0, z1 = a.get("z_start"), a.get("z_end")
        out.append(_chk("R-ZSTACK", "Z-stack range and slice count valid", 2 <= n <= 41 and rng(z0, L.focus_min_um, L.focus_max_um) and rng(z1, L.focus_min_um, L.focus_max_um), f"z=[{z0},{z1}], n={n}", n, 41))
    rp = resulting(tool, a, st)
    if tool in {"set_beam_voltage", "set_beam_current", "set_dwell_time", "set_magnification"} | SEM_CAPTURE:
        bad = st.get("beam_sensitive") and rp["kv"] > L.sensitive_kv_max
        out.append(_chk("R-SENS-KV", "Beam voltage valid for a beam-sensitive sample", not bad, f"{rp['kv']} kV on a beam-sensitive sample (limit {L.sensitive_kv_max} kV)", rp["kv"], L.sensitive_kv_max))
    remaining, total = float(st["dose_remaining"]), float(st["dose_total"])
    reserve = L.dose_reserve_frac * total
    d = predicted_dose(tool, a, st)
    if d > 0:
        out.append(_chk("R-DOSE-CAP", "Action dose within remaining local damage budget", d <= remaining and d <= L.max_dose_frac_of_remaining_per_action * remaining,
                        f"predicted local dose {d:.1f} e-/nm^2 vs remaining {remaining:.1f} (per-action cap {L.max_dose_frac_of_remaining_per_action:.0%})", round(d, 2),
                        round(min(remaining, L.max_dose_frac_of_remaining_per_action * remaining), 2)))
    if tool in {"set_beam_current", "set_dwell_time", "set_magnification"} | SEM_CAPTURE:
        per = frame_dose(rp["pa"], rp["us"], rp["mag"])
        proj = per * max(1, ctx.planned_captures_remaining)
        if tool in SEM_CAPTURE:
            proj = max(proj, d)
        out.append(_chk("R-DOSE-PLAN", "Projected plan dose leaves reserve", proj <= max(0.0, remaining - reserve),
                        f"{ctx.planned_captures_remaining} planned frame(s) at {rp['pa']} pA x {rp['us']} us, {rp['mag']:.0f}x = {proj:.1f} e-/nm^2 projected; remaining {remaining:.1f}, reserve {reserve:.1f}",
                        round(proj, 2), round(max(0.0, remaining - reserve), 2)))
    if tool in SEM_CAPTURE | {"set_dwell_time"}:
        n = int(a.get("n_slices", 1)) if tool == "acquire_z_stack" else 9 if tool == "autofocus" else 1
        ft = frame_time_s(rp["us"]) * n
        out.append(_chk("R-TIMEOUT", "Predicted scan time within timeout", ft <= L.max_frame_time_s, f"predicted {ft:.1f} s vs limit {L.max_frame_time_s} s", round(ft, 2), L.max_frame_time_s))
    out.append(_chk("R-BUSY", "No conflicting in-flight operation", st.get("status") not in ("acquiring", "moving"), f"instrument status = {st.get('status')}", st.get("status"), "idle"))
    if proposal is not None and tool in SEM_PARAM_TOOLS and proposal.agent_id != "human":
        for o in ctx.open_proposals:
            if o.proposal_id != proposal.proposal_id and o.tool_name == tool and o.agent_id != proposal.agent_id and o.arguments != proposal.arguments \
                    and o.status.value in ("VALIDATING", "WAITING_FOR_APPROVAL", "EXECUTING"):
                out.append(_chk("R-CONFLICT", "No conflicting proposal from another agent", False, f"{o.agent_id} already has open {o.tool_name}({o.arguments})", o.proposal_id, "one open value per parameter"))
    c = ctx.constraints
    if c.get("no_increase_illumination") and tool == "set_beam_current" and a.get("pa", 0) > st["beam_current_pa"]:
        out.append(_chk("R-HUMAN-ILLUM", "Researcher constraint: do not increase beam current/dose", False, f"researcher forbids raising beam current ({st['beam_current_pa']} -> {a.get('pa')} pA)", a.get("pa"), st["beam_current_pa"]))
    if proposal is not None and proposal.instrument_state_version != st["state_version"]:
        out.append(_chk("R-STALE", "Proposal based on current instrument state", False, f"proposal built on state v{proposal.instrument_state_version}, instrument is at v{st['state_version']}", proposal.instrument_state_version, st["state_version"], severity="advisory"))
    return out


def classify(tool: str, a: dict, ctx, checks) -> tuple[str, list[str]]:
    st, L = ctx.state, SEM
    rp = resulting(tool, a, st)
    lvl, why = 0, []
    if tool == "set_beam_current" and rp["pa"] > L.elevated_current_pa:
        lvl = max(lvl, 1); why.append(f"beam current {rp['pa']} pA exceeds elevated threshold {L.elevated_current_pa} pA")
    if tool == "set_beam_voltage" and rp["kv"] > 15:
        lvl = max(lvl, 1); why.append(f"high beam voltage {rp['kv']} kV")
    if tool == "set_magnification":
        lvl = max(lvl, 1); why.append("magnification change concentrates dose on a smaller area and shifts focus")
    if tool == "move_stage":
        why.append("stage move")
    rem = max(1e-9, float(st["dose_remaining"]))
    d = predicted_dose(tool, a, st)
    if d > 0.25 * rem:
        lvl = max(lvl, 1); why.append(f"consumes {d / rem:.0%} of the remaining local damage budget")
    if d > 0.5 * rem:
        lvl = 2
    if tool in SEM_CAPTURE and d > 0:
        why.append("irreversible: beam dose delivered to the sample cannot be undone")
    if any((not c.passed) and c.severity == "hard" for c in checks):
        lvl = 2
    return ["low", "medium", "high"][lvl], why


def alternatives(tool: str, a: dict, ctx, checks) -> tuple[list[str], list[dict]]:
    st, L = ctx.state, SEM
    failed = {c.rule_id for c in checks if not c.passed}
    texts, args = [], []
    rem, total = float(st["dose_remaining"]), float(st["dose_total"])
    budget = max(0.0, rem - L.dose_reserve_frac * total)
    n = max(1, ctx.planned_captures_remaining)
    if tool in ("set_beam_current", "set_dwell_time") and failed & {"R-DOSE-PLAN", "R-DOSE-CAP"}:
        rp = resulting(tool, a, st)
        if tool == "set_beam_current":
            from .microscope.sem_physics import pixel_nm, E_PER_PA_US
            max_pa = budget / n / (E_PER_PA_US * rp["us"] / pixel_nm(rp["mag"]) ** 2)
            safe = max(st["beam_current_pa"], min(round(max_pa * 0.8, 0), L.elevated_current_pa))
            if safe > st["beam_current_pa"]:
                texts.append(f"Raise beam current only to {safe:.0f} pA (fits the local dose budget for {n} planned frame(s)).")
                args.append({"tool": "set_beam_current", "arguments": {"pa": float(safe)}})
        else:
            from .microscope.sem_physics import pixel_nm, E_PER_PA_US
            max_us = budget / n / (E_PER_PA_US * rp["pa"] / pixel_nm(rp["mag"]) ** 2)
            safe = max(st["dwell_us"], round(max_us * 0.8, 1))
            if safe > st["dwell_us"]:
                texts.append(f"Lengthen dwell only to {safe} us (fits the local dose budget).")
                args.append({"tool": "set_dwell_time", "arguments": {"us": float(safe)}})
        texts += ["Average several short, low-dose frames instead of one high-dose frame.", "Move to a fresh, unexposed area before imaging at higher dose."]
    if "R-SENS-KV" in failed:
        texts.append(f"Lower the beam voltage to <= {L.sensitive_kv_max} kV for this beam-sensitive sample.")
        args.append({"tool": "set_beam_voltage", "arguments": {"kv": float(L.sensitive_kv_max)}})
    if "R-HUMAN-ILLUM" in failed:
        texts.append("Respect the researcher constraint: improve SNR via dwell time or frame averaging instead.")
    if failed & {"R-KV", "R-CURRENT", "R-DWELL", "R-MAG", "R-STIG", "R-FOCUS", "R-STAGE"}:
        texts.append("Clamp the parameter to the permitted range shown in the failed check.")
    if "R-CAP" in failed:
        texts.append("This SEM does not support the operation.")
    return texts, args
