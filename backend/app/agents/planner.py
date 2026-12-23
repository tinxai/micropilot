"""Planner Agent: structured plans (objective, action, expected observation, deps, risk, status) and re-planning."""
from __future__ import annotations

import copy
from typing import Any

from ..schemas import Plan, PlanStep

SEGMENT_ACTIONS = {"segment_roi", "segment_all", "rank_unusual", "select_target", "goto_target", "closeup", "verify"}
ACQUIRE_ACTIONS = {"acquire", "redirect_acquire"}


def _s(i: int, objective: str, action: str, agent: str, required: str, expected: str, risk="low", args=None, deps=None) -> PlanStep:
    return PlanStep(step_id=f"S{i}", objective=objective, action=action, agent_id=agent, required_action=required,
                    expected_observation=expected, risk_level=risk, args=args or {}, dependencies=deps or [])


def make_plan(scenario: str, objective: str, params: dict | None = None) -> Plan:
    params = params or {}
    if scenario == "blur":
        steps = [
            _s(1, "Read instrument state and capabilities", "read_state", "controller", "get_instrument_state()", "Current focus, exposure, illumination, dose budget"),
            _s(2, "Acquire the image under investigation", "acquire", "controller", "capture_image()", "A raw image to assess", args={"label": "initial", "key": "initial"}),
            _s(3, "Measure image quality (blur, noise, saturation)", "assess_quality", "analysis", "assess_image_quality(image)", "Quantified sharpness vs in-focus reference; localised blur map", args={"key": "initial"}),
            _s(4, "Locate best focus with a short Z-scan", "focus_scan", "optimizer", "acquire_z_stack(7 slices) + focus curve", "A focus curve with a clear peak", "medium"),
            _s(5, "Move focus to the measured optimum", "apply_focus", "optimizer", "set_focus(z_opt)", "Sharper image at the proposed focus", "low"),
            _s(6, "Acquire a new image at the optimised focus", "acquire", "controller", "capture_image()", "Raw image with improved sharpness", args={"label": "refocused", "key": "after"}),
            _s(7, "Compare before and after quantitatively", "compare", "analysis", "compare_images(before, after)", "Measured sharpness / SNR difference", args={"a": "initial", "b": "after"}),
            _s(8, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Relative sharpness >= 0.8 of the in-focus reference at this objective",
                    "Improvement is supported by a before/after measurement", "No hard safety check violated"]
    elif scenario == "investigate":
        steps = [
            _s(1, "Read instrument state and capabilities", "read_state", "controller", "get_instrument_state()", "Stage limits, FOV, budget"),
            _s(2, "Scan sample with a 3x3 grid at 10x", "scan_grid", "controller", "move_stage + capture_image x9", "Nine overlapping fields covering the sample", "low", args={"n": 3}),
            _s(3, "Segment cellular structures in every field", "segment_all", "analysis", "segment_cells + measure_objects per field", "Cell counts and morphology per field"),
            _s(4, "Rank unusual structures by measured features", "rank_unusual", "analysis", "robust z-scores on area/shape/intensity", "Candidate regions with measured deviations"),
            _s(5, "Select a candidate and preview the stage move", "select_target", "planner", "choose top candidate; preview trajectory", "A target region with visible path"),
            _s(6, "Move to the candidate region", "goto_target", "controller", "move_stage(x, y)", "Candidate centred in the field of view", "medium"),
            _s(7, "Switch to a 40x objective and refocus", "closeup", "controller", "set_objective(40); autofocus()", "Higher-detail field, refocused", "medium"),
            _s(8, "Acquire a higher-detail observation", "acquire", "controller", "capture_image()", "Close-up of the candidate", args={"label": "closeup", "key": "closeup"}),
            _s(9, "Verify the finding at higher resolution", "verify", "analysis", "segment + measure; compare with field statistics", "Whether deviation reproduces"),
            _s(10, "Produce an evidence-grounded report", "report", "planner", "generate_experiment_report()", "Report (no diagnostic claims)"),
        ]
        criteria = ["Candidates are defined by measured deviations (robust z-score), not by appearance alone",
                    "Finding is re-measured at higher magnification before being called confirmed",
                    "Report makes no medical/diagnostic claims"]
    elif scenario == "clearest":
        steps = [
            _s(1, "Read instrument state and illumination budget", "read_state", "controller", "get_instrument_state()", "Current settings and remaining dose"),
            _s(2, "Acquire a baseline image", "acquire", "controller", "capture_image()", "Baseline raw image", args={"label": "baseline", "key": "baseline"}),
            _s(3, "Assess baseline image quality", "assess_quality", "analysis", "assess_image_quality(baseline)", "Quantified SNR, brightness, saturation", args={"key": "baseline"}),
            _s(4, "Locate the target structure and its local SNR", "segment_roi", "analysis", "segment_cells + local SNR", "Target ROI with measured local SNR"),
            _s(5, "Optimise signal (illumination)", "propose_illum", "optimizer", "set_illumination(power)", "Higher signal in the target ROI", "high"),
            _s(6, "Acquire image with optimised settings", "acquire", "controller", "capture_image()", "Improved raw image", args={"label": "optimised", "key": "final"}),
            _s(7, "Acquire a replicate for measured uncertainty", "acquire", "controller", "capture_image()", "Second frame at identical settings", args={"label": "replicate", "key": "replicate"}),
            _s(8, "Compare against baseline", "compare", "analysis", "compare_images(baseline, final)", "Measured SNR / saturation change", args={"a": "baseline", "b": "final"}),
            _s(9, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Contrast SNR >= 8 without saturation (> 0.5% pixels)", "Cumulative illumination dose stays within budget and reserve",
                    "No hard safety constraint is overridden"]
    elif scenario == "sweep":
        steps = [
            _s(1, "Read instrument state and constraints", "read_state", "controller", "get_instrument_state()", "Fixed settings to hold constant"),
            _s(2, "Design a controlled exposure sweep", "design_sweep", "optimizer", "design_parameter_sweep(exposure_ms)", "One-factor sweep with drift control and predicted cost"),
            _s(3, "Run the sweep (one parameter at a time)", "run_sweep", "controller", "set_exposure(v) + capture_image() per value", "One image per exposure setting", "medium"),
            _s(4, "Measure and compare all images", "analyze_sweep", "analysis", "assess_image_quality per image", "Brightness, noise, saturation, time vs exposure"),
            _s(5, "Recommend a setting under constraints", "recommend", "optimizer", "compare_experimental_results()", "Smallest exposure meeting SNR and saturation limits"),
            _s(6, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Only exposure varies between frames", "Photobleaching drift is quantified by a repeat of the first setting",
                    "Recommendation satisfies the stated SNR and saturation limits"]
    elif scenario == "sem_focus":
        steps = [
            _s(1, "Read SEM state and capabilities", "read_state", "controller", "get_instrument_state()", "Beam, magnification, focus, stigmation, local dose budget"),
            _s(2, "Acquire the image to improve", "acquire", "controller", "capture_image()", "A raw SE image", args={"label": "initial", "key": "initial"}),
            _s(3, "Measure sharpness, astigmatism and noise", "assess_quality", "analysis", "assess_image_quality(image)", "Relative sharpness and gradient anisotropy", args={"key": "initial"}),
            _s(4, "Locate best focus with a short Z-scan", "focus_scan", "optimizer", "acquire_z_stack(9 slices) + focus curve", "A focus curve with a clear peak", "medium"),
            _s(5, "Move focus to the measured optimum", "apply_focus", "optimizer", "set_focus(z_opt)", "Sharper, but possibly still astigmatic"),
            _s(6, "Correct astigmatism one axis at a time", "stig_scan", "optimizer", "set_stigmation + capture (5 values per axis)", "Sharpness peak on each stigmator axis", "medium"),
            _s(7, "Apply the measured stigmation", "apply_stig", "optimizer", "set_stigmation(x*, y*)", "Isotropic, sharper image"),
            _s(8, "Acquire the corrected image", "acquire", "controller", "capture_image()", "Corrected raw image", args={"label": "corrected", "key": "after"}),
            _s(9, "Compare before and after", "compare", "analysis", "compare_images(before, after)", "Measured sharpness and anisotropy change", args={"a": "initial", "b": "after"}),
            _s(10, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Relative sharpness >= 0.90 of the in-focus reference at this magnification", "Gradient anisotropy <= 0.10 (probe isotropic)", "Local beam dose stays within the damage budget"]
    elif scenario == "sem_dwell":
        steps = [
            _s(1, "Read SEM state and constraints", "read_state", "controller", "get_instrument_state()", "Settings to hold constant"),
            _s(2, "Design a controlled dwell-time sweep", "design_sweep", "optimizer", "design dwell sweep + repeat control", "One-factor sweep with predicted dose and scan time"),
            _s(3, "Run the sweep (one parameter at a time)", "run_sweep", "controller", "set_dwell_time(v) + capture_image() per value", "One frame per dwell time", "medium"),
            _s(4, "Measure and compare all frames", "analyze_sweep", "analysis", "assess_image_quality per frame", "SNR, noise, saturation, scan time vs dwell"),
            _s(5, "Recommend the shortest adequate dwell time", "recommend", "optimizer", "compare_experimental_results()", "Shortest dwell meeting SNR and saturation limits"),
            _s(6, "Measure the particle size distribution", "particles", "analysis", "segment_cells + measure_objects", "Particle diameters in nm"),
            _s(7, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Only dwell time varies between frames", "Beam-damage drift is quantified by a repeat of the first setting", "Recommendation satisfies SNR and saturation limits"]
    elif scenario == "sem_safe":
        steps = [
            _s(1, "Read SEM state and the local damage budget", "read_state", "controller", "get_instrument_state()", "Settings and remaining local dose"),
            _s(2, "Acquire a baseline image", "acquire", "controller", "capture_image()", "Baseline raw image", args={"label": "baseline", "key": "baseline"}),
            _s(3, "Assess baseline image quality", "assess_quality", "analysis", "assess_image_quality(baseline)", "Quantified SNR and brightness", args={"key": "baseline"}),
            _s(4, "Locate the target particle and its local SNR", "segment_roi", "analysis", "segment_cells + local SNR", "Target ROI with measured local SNR"),
            _s(5, "Optimise signal (dwell time)", "propose_illum", "optimizer", "set_dwell_time(us)", "Higher SNR in the target ROI", "high"),
            _s(6, "Acquire image with optimised settings", "acquire", "controller", "capture_image()", "Improved raw image", args={"label": "optimised", "key": "final"}),
            _s(7, "Acquire a replicate for measured uncertainty", "acquire", "controller", "capture_image()", "Second frame at identical settings", args={"label": "replicate", "key": "replicate"}),
            _s(8, "Compare against baseline", "compare", "analysis", "compare_images(baseline, final)", "Measured SNR change", args={"a": "baseline", "b": "final"}),
            _s(9, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Contrast SNR >= 8 without saturation", "Local beam dose stays within the damage budget and reserve (beam-sensitive sample)", "No hard safety constraint is overridden"]
    elif scenario == "odmr_find":
        steps = [
            _s(1, "Read ODMR state and safety limits", "read_state", "controller", "get_instrument_state()", "Laser, microwave, sweep settings, laser-energy budget"),
            _s(2, "Acquire a coarse survey sweep", "acquire", "controller", "acquire_spectrum()", "Raw spectrum showing resonance dips", args={"label": "coarse survey", "key": "survey"}),
            _s(3, "Assess the survey: SNR, contrast, dips", "assess_quality", "analysis", "analyze_spectrum(survey)", "Detected dips with measured SNR", args={"key": "survey"}),
            _s(4, "Correct the baseline drift", "baseline", "analysis", "correct_spectral_baseline(survey)", "A normalised spectrum (new processed record)", args={"key": "survey"}),
            _s(5, "Zoom the sweep onto the dips", "zoom_sweep", "optimizer", "set_freq_range + set_n_points + set_averages", "Finer frequency resolution around both dips", "low"),
            _s(6, "Acquire the zoomed spectrum", "acquire", "controller", "acquire_spectrum()", "Well-resolved dips", args={"label": "zoomed sweep", "key": "zoom"}),
            _s(7, "Fit Lorentzians and estimate the bias field", "fit_resonance", "analysis", "analyze_spectrum(zoom) with weighted fit", "Centres, linewidths and B with 1-sigma errors"),
            _s(8, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Both resonance dips located and fitted (reduced chi-squared near 1)", "Bias field reported with a measured 1-sigma uncertainty",
                    "Fit result cross-checked against the independent coarse survey", "Laser power stays below the detector damage threshold and within the energy budget"]
    elif scenario == "odmr_power":
        steps = [
            _s(1, "Read ODMR state and constraints", "read_state", "controller", "get_instrument_state()", "Settings to hold constant"),
            _s(2, "Design a controlled laser-power sweep", "design_sweep", "optimizer", "design laser sweep + repeat control", "One-factor sweep with predicted energy and time"),
            _s(3, "Run the sweep (one parameter at a time)", "run_sweep", "controller", "set_laser_power(v) + acquire_spectrum() per value", "One spectrum per laser power", "medium"),
            _s(4, "Fit every spectrum and compare", "analyze_sweep", "analysis", "analyze_spectrum per spectrum", "Contrast, linewidth, SNR, sensitivity figure of merit vs laser power"),
            _s(5, "Recommend a laser power", "recommend", "optimizer", "minimise the figure of merit within limits", "Best laser power respecting detector and energy limits"),
            _s(6, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Only laser power varies between spectra", "Repeatability is measured by repeating the first setting", "Recommendation respects the detector count-rate limit and the laser-energy budget"]
    elif scenario == "odmr_safe":
        steps = [
            _s(1, "Read ODMR state and detector limits", "read_state", "controller", "get_instrument_state()", "Settings, detector threshold, energy budget"),
            _s(2, "Acquire a baseline spectrum", "acquire", "controller", "acquire_spectrum()", "Baseline raw spectrum", args={"label": "baseline", "key": "baseline"}),
            _s(3, "Assess baseline quality", "assess_quality", "analysis", "analyze_spectrum(baseline)", "Measured SNR and dip visibility", args={"key": "baseline"}),
            _s(4, "Optimise signal (laser power)", "propose_illum", "optimizer", "set_laser_power(mw)", "Higher SNR", "high"),
            _s(5, "Acquire spectrum with optimised settings", "acquire", "controller", "acquire_spectrum()", "Improved raw spectrum", args={"label": "optimised", "key": "final"}),
            _s(6, "Acquire a replicate for measured repeatability", "acquire", "controller", "acquire_spectrum()", "Second spectrum at identical settings", args={"label": "replicate", "key": "replicate"}),
            _s(7, "Compare against baseline", "compare", "analysis", "analyze_spectrum before/after", "Measured SNR change", args={"a": "baseline", "b": "final"}),
            _s(8, "Report findings with provenance", "report", "planner", "generate_experiment_report()", "Evidence-linked report"),
        ]
        criteria = ["Dip SNR >= 5", "Detector count rate stays below its damage threshold", "No hard safety constraint is overridden"]
    else:
        steps, criteria = [], []
    for i, s in enumerate(steps):
        if i > 0 and not s.dependencies:
            s.dependencies = [steps[i - 1].step_id]
    return Plan(version=1, objective=objective, success_criteria=criteria, steps=steps,
                change_log=[{"version": 1, "summary": "Initial plan generated from the objective and available tools.", "changed_step_ids": [s.step_id for s in steps]}])


def _next_id(plan: Plan) -> str:
    return f"S{max(int(s.step_id[1:].split('.')[0]) for s in plan.steps) + 1}"


def _log(plan: Plan, summary: str, changed: list[str]):
    plan.version += 1
    plan.change_log.append({"version": plan.version, "summary": summary, "changed_step_ids": changed})
    return summary


def insert_after(plan: Plan, after_id: str, step: PlanStep):
    idx = next(i for i, s in enumerate(plan.steps) if s.step_id == after_id)
    nxt = plan.steps[idx + 1] if idx + 1 < len(plan.steps) else None
    step.dependencies = [after_id] if not step.dependencies else step.dependencies
    plan.steps.insert(idx + 1, step)
    if nxt and after_id in nxt.dependencies:
        nxt.dependencies = [step.step_id if d == after_id else d for d in nxt.dependencies]


def pending_captures(plan: Plan) -> int:
    return sum(1 for s in plan.steps if s.status in ("pending", "modified", "running") and s.action in ACQUIRE_ACTIONS)


def revise_after_block(plan: Plan, blocked_step_id: str, strategy: str, detail: str) -> str:
    """Scenario C: the optimiser's illumination proposal was blocked by the safety gateway."""
    s = next(x for x in plan.steps if x.step_id == blocked_step_id)
    s.status, s.changed = "blocked", "Blocked by hard safety constraint (dose budget); not executed."
    new = PlanStep(step_id=_next_id(plan), objective=f"Safer strategy: {detail}", required_action=strategy,
                   action="apply_safer", agent_id="optimizer", expected_observation="Signal gain within the remaining dose budget",
                   risk_level="medium", changed="NEW: inserted after the unsafe proposal was blocked", dependencies=[blocked_step_id])
    insert_after(plan, blocked_step_id, new)
    return _log(plan, f"Strategy revised: {s.step_id} was blocked; added {new.step_id} ({detail}). Remaining acquisitions unchanged.",
                [s.step_id, new.step_id])


def apply_skip_segmentation(plan: Plan, extra_label: str = "Acquire another image") -> tuple[str, list[str]]:
    changed = []
    for s in plan.steps:
        if s.status in ("pending", "modified") and s.action in SEGMENT_ACTIONS:
            s.status, s.changed, s.modified_by_researcher = "skipped", "Skipped at researcher's request (segmentation not wanted).", True
            changed.append(s.step_id)
    cur = next((s for s in plan.steps if s.status == "running"), None)
    anchor = cur.step_id if cur else next((s.step_id for s in reversed(plan.steps) if s.status == "completed"), plan.steps[0].step_id)
    rep = [s for s in plan.steps if s.action == "report"]
    new = PlanStep(step_id=_next_id(plan), objective=extra_label, required_action="capture_image()", action="redirect_acquire",
                   agent_id="controller", expected_observation="Additional raw image at the current field",
                   args={"label": "extra", "key": "extra"}, changed="NEW: researcher asked to skip segmentation and acquire another image",
                   modified_by_researcher=True, risk_level="low")
    # place before the report step
    if rep:
        idx = plan.steps.index(rep[0])
        new.dependencies = [plan.steps[idx - 1].step_id] if idx else []
        plan.steps.insert(idx, new)
        rep[0].dependencies = [new.step_id]
    else:
        insert_after(plan, anchor, new)
    changed.append(new.step_id)
    return _log(plan, f"Researcher intervention: skipped segmentation-dependent steps {', '.join(changed[:-1]) or '(none pending)'}; added {new.step_id} to acquire another image.", changed), changed


def apply_redirect(plan: Plan, direction: str, distance_um: float = 150.0) -> tuple[str, list[str]]:
    rep = [s for s in plan.steps if s.action == "report"]
    mv = PlanStep(step_id=_next_id(plan), objective=f"Investigate the region to the {direction} instead", required_action=f"move_stage {direction} by {distance_um:.0f} um",
                  action="redirect_move", agent_id="controller", args={"direction": direction, "distance_um": distance_um},
                  expected_observation=f"Field of view shifted {direction}", changed="NEW: researcher redirected the experiment",
                  modified_by_researcher=True, risk_level="low")
    ac = PlanStep(step_id=f"S{int(mv.step_id[1:]) + 1}", objective=f"Acquire image of the {direction} region", required_action="capture_image()",
                  action="redirect_acquire", agent_id="controller", args={"label": f"{direction} region", "key": f"redirect_{direction}"},
                  expected_observation="Raw image of the redirected region", changed="NEW: researcher redirected the experiment",
                  modified_by_researcher=True, dependencies=[mv.step_id])
    if rep:
        idx = plan.steps.index(rep[0])
        mv.dependencies = [plan.steps[idx - 1].step_id] if idx else []
        plan.steps[idx:idx] = [mv, ac]
        rep[0].dependencies = [ac.step_id]
    else:
        plan.steps += [mv, ac]
    return _log(plan, f"Researcher redirected the experiment to the {direction}: added {mv.step_id} and {ac.step_id}.", [mv.step_id, ac.step_id]), [mv.step_id, ac.step_id]


def apply_constraint_note(plan: Plan, constraint: str) -> str:
    changed = []
    for s in plan.steps:
        if s.status in ("pending", "modified") and s.action in ("propose_illum", "apply_safer") and "illumination" in constraint:
            s.status, s.changed, s.modified_by_researcher = "modified", "Will use exposure/gain instead of raising illumination (researcher constraint).", True
            s.required_action = "set_exposure(ms) instead of set_illumination"
            changed.append(s.step_id)
    return _log(plan, f"Researcher constraint applied: {constraint}. " + (f"Modified {', '.join(changed)}." if changed else "No pending step affected."), changed)


def make_custom_plan(objective: str, spec: dict) -> Plan:
    """Plan composed by the LLM Planner from a validated vocabulary of safe step actions."""
    agent = {"read_state": "controller", "acquire": "controller", "assess_quality": "analysis", "focus_scan": "optimizer",
             "apply_focus": "optimizer", "compare": "analysis", "report": "planner"}
    req = {"read_state": "get_instrument_state()", "acquire": "capture_image()", "assess_quality": "assess_image_quality(image)",
           "focus_scan": "acquire_z_stack + focus curve", "apply_focus": "set_focus(z_opt)", "compare": "compare_images(a, b)", "report": "generate_experiment_report()"}
    risk = {"focus_scan": "medium"}
    steps = []
    for i, st in enumerate(spec["steps"], 1):
        a = st["action"]
        steps.append(_s(i, st.get("objective") or a.replace("_", " ").capitalize(), a, agent[a], req[a], st.get("expected_observation", ""), risk.get(a, "low"), st.get("args") or {}))
    for i, s in enumerate(steps):
        if i:
            s.dependencies = [steps[i - 1].step_id]
    return Plan(version=1, objective=spec.get("objective") or objective, success_criteria=spec.get("success_criteria") or [], steps=steps,
                change_log=[{"version": 1, "summary": "Plan composed by the LLM Planner from the safe step vocabulary (validated).", "changed_step_ids": [s.step_id for s in steps]}])
