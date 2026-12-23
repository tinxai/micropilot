"""Glue: launch scenarios, handle chat / interventions, answer grounded questions."""
from __future__ import annotations

import asyncio
import time

from . import brain, intents, llm
from .agents import planner
from .orchestrator import Orchestrator
from .platform import Platform
from .report import build_report, run_metrics
from .schemas import ExecutionMode, new_id, now


def setup_scenario(plat: Platform, scenario: str):
    a = plat.adapter
    if scenario.startswith("odmr_"):
        if getattr(a, "modality", "light") != "odmr":
            raise RuntimeError("ODMR scenarios need the ODMR instrument: switch the instrument first")
        a.reset()
        if scenario == "odmr_power":
            a.f_start, a.f_stop, a.n_points, a.dwell_ms, a.n_avg = 2.78, 2.96, 241, 2.0, 8
        elif scenario == "odmr_safe":
            a.laser_mw, a.dwell_ms, a.n_avg = 2.0, 2.0, 3
            a.f_start, a.f_stop, a.n_points = 2.60, 3.10, 201
        return
    if scenario.startswith("sem_"):
        if getattr(a, "modality", "light") != "sem":
            raise RuntimeError("SEM scenarios need the SEM instrument: switch the instrument to SEM first")
        a.reset()
        if scenario == "sem_focus":
            a.focus_um = a.z_best(a.stage_x, a.stage_y) + 7.0
            a.stig_x, a.stig_y = 0.0, 0.0
        elif scenario == "sem_safe":
            a.beam_sensitive = True
            a.beam_current_pa, a.dwell_us = 15.0, 1.0
            a.stig_x, a.stig_y = 0.35, -0.22
            a.dose_limit = 400.0
            a.damage[:] = 300.0        # prior exposure of this sample area (simulated session history)
        elif scenario == "sem_dwell":
            a.stig_x, a.stig_y = 0.35, -0.22
        return
    if getattr(a, "modality", "light") != "light":
        raise RuntimeError("This scenario needs the light microscope: switch the instrument first")
    if scenario == "blur":
        a.reset()
        a.focus_um = a.z_best(a.stage_x, a.stage_y, a.objective) + 13.0
    elif scenario == "clearest":
        a.reset(illumination_pct=4.0, exposure_ms=30.0, dose_used=48.0)
    elif scenario == "sweep":
        a.reset(illumination_pct=25.0, exposure_ms=50.0)
    else:
        a.reset()


def start_scenario(plat: Platform, scenario: str, objective: str, mode: ExecutionMode | None = None, params: dict | None = None):
    setup_scenario(plat, scenario)
    exp = plat.new_experiment(intents.SCENARIO_NAMES.get(scenario, scenario), objective, scenario, mode)
    exp.set_plan(planner.make_plan(scenario, objective, params))
    orch = Orchestrator(exp, params)
    plat.orchestrators[exp.id] = orch
    exp.publish_instrument()
    exp.runner = asyncio.create_task(orch.run())
    return exp


def start_custom(plat: Platform, objective: str, spec: dict, mode: ExecutionMode | None = None):
    setup_scenario(plat, "custom")
    exp = plat.new_experiment("Custom: " + (spec.get("objective") or objective)[:48], spec.get("objective") or objective, "custom", mode)
    exp.set_plan(planner.make_custom_plan(objective, spec))
    orch = Orchestrator(exp, {})
    plat.orchestrators[exp.id] = orch
    exp.publish_instrument()
    exp.runner = asyncio.create_task(orch.run())
    return exp


def say(exp, text: str, refs: list[dict] | None = None, role: str = "assistant"):
    m = {"id": new_id("MSG"), "role": role, "text": text, "ts": now(), "refs": refs or []}
    exp.chat.append(m)
    exp.pub("chat", m)
    return m


def _refs_for(exp, claims) -> list[dict]:
    refs = []
    for c in claims:
        refs.append({"type": "claim", "id": c.claim_id})
        refs += [{"type": "evidence", "id": e} for e in c.evidence_ids[:3]]
    return refs[:12]


def grounded_summary(exp) -> tuple[str, list[dict]]:
    order = ["confirmed_finding", "measurement", "observation", "prediction", "hypothesis"]
    cl = sorted(exp.claims.values(), key=lambda c: order.index(c.epistemic_type))
    if not cl:
        return "No claims have been made yet; the agents haven't produced measurements for this experiment.", []
    lines = [f"- ({c.epistemic_type.replace('_', ' ')}) {c.text}" for c in cl[:6]]
    return "Findings so far (each is linked to evidence):\n" + "\n".join(lines), _refs_for(exp, cl[:6])


async def answer_question(exp, text: str) -> tuple[str, list[dict]]:
    t = text.lower()
    st = exp.adapter.get_instrument_state()
    if llm.enabled():
        ctx = {"instrument": st, "claims": [{"id": c.claim_id, "type": c.epistemic_type, "text": c.text, "evidence": c.evidence_ids} for c in exp.claims.values()],
               "plan": [{"id": s.step_id, "objective": s.objective, "status": s.status} for s in exp.plan.steps]}
        a = await llm.chat("You answer questions about a microscopy experiment. Use ONLY the JSON context. Never invent numbers. "
                           "Cite claims as [[CLM:id]]. Distinguish hypotheses from measurements.", f"Context: {ctx}\nQuestion: {text}")
        if a:
            return a, []
    if any(w in t for w in ("budget", "dose", "remaining")):
        b = exp.budget()
        return f"Illumination dose used {b['dose_used']:.1f} of {b['dose_total']:.0f} %*s (remaining {b['dose_remaining']:.1f}; reserve {b['reserve']:.1f}). Dose is irreversible.", []
    if any(w in t for w in ("illumination", "exposure", "focus", "objective", "stage", "state", "where", "setting")):
        return (f"Current instrument state (simulated): {st['objective']}x, focus {st['focus_um']} um, exposure {st['exposure_ms']} ms, illumination {st['illumination_pct']}%, "
                f"gain {st['gain']}, stage ({st['stage_x_um']:.0f}, {st['stage_y_um']:.0f}) um, status {st['status']}."), []
    if any(w in t for w in ("why", "found", "finding", "summar", "explain", "result", "what")):
        return grounded_summary(exp)
    return ("I can run these experiments: (1) 'Why does this image look blurry, and how can we improve it?', (2) 'Scan this sample, identify unusual cellular structures, and investigate suspicious regions.', "
            "(3) 'Acquire the clearest possible image of this sample.', (4) 'How does exposure time affect the quality of this image?'. "
            "During a run you can say e.g. 'Do not increase illumination', 'Use a lower exposure', 'Investigate the region on the left instead', 'Skip segmentation and acquire another image', or 'Stop the experiment and explain the findings so far'."), []


async def handle_chat(plat: Platform, text: str) -> dict:
    exp = plat.experiment
    received = time.time()
    m = say(exp, text, role="user")
    running = exp.status in ("running", "paused")
    acts = intents.parse_interventions(text)
    if not acts and running and llm.enabled():
        acts = await intents.parse_with_llm(text)
    if running and acts:
        replies = []
        orch = plat.orchestrators.get(exp.id)
        exp.record_feedback("natural_language", text, {"actions": acts})
        for a in acts:
            k = a["kind"]
            if k == "pause":
                exp.pause(); replies.append("Paused. No new instrument actions will start until you resume.")
            elif k == "resume":
                exp.resume(); replies.append("Resumed.")
            elif k == "stop":
                await exp.stop("researcher requested stop via chat")
                replies.append("Stopped. Pending actions were cancelled; the simulated adapter supports aborting in-flight operations.")
                if a.get("explain"):
                    s, refs = grounded_summary(exp)
                    replies.append(s)
            elif orch:
                msg = await orch.apply_intervention(a, received)
                replies.append(f"Plan re-evaluated. {msg}")
        refs = []
        if exp.status == "stopped":
            _, refs = grounded_summary(exp)
        say(exp, "\n".join(replies), refs)
        return {"ok": True, "kind": "intervention", "actions": acts}
    if not running:
        sc = intents.detect_scenario(text, getattr(plat.adapter, "modality", "light"))
        if sc:
            ex = start_scenario(plat, sc, text)
            say(ex, f"Starting **{intents.SCENARIO_NAMES[sc]}**. The planner is drafting the experiment plan; every instrument action passes the safety gateway ({ex.mode.value.replace('_', ' ')}).")
            return {"ok": True, "kind": "launch", "scenario": sc, "experiment_id": ex.id}
    if not running and llm.enabled() and len(text.split()) >= 4 and not text.strip().endswith("?"):
        spec = await brain.plan_freeform(text)
        if spec:
            ex = start_custom(plat, text, spec)
            say(ex, f"The Planner (LLM) composed a {len(spec['steps'])}-step plan for your request. Every instrument action still passes the safety gateway ({ex.mode.value.replace('_', ' ')}).")
            return {"ok": True, "kind": "launch", "scenario": "custom", "experiment_id": ex.id}
    ans, refs = await answer_question(exp, text)
    say(exp, ans, refs)
    return {"ok": True, "kind": "answer"}
