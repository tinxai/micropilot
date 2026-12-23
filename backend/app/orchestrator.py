"""Orchestrator: event-driven, plan-driven runner. Agents never talk to each other directly; they publish
structured events/evidence/proposals into the shared experiment state and the orchestrator advances the plan.
Instrument-changing proposals are serialised by the executor's lock."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from .agents import planner
from .agents.scenarios import ScenarioMixin
from .agents.sem_scenarios import SemMixin
from .agents.odmr_scenarios import OdmrMixin
from .config import BLOCK_WAIT_S, PACE
from .experiment import Experiment
from .schemas import ActionProposal, ActionStatus, ExecutionMode, TERMINAL
from .tools import registry as tools


class StepOutcome(Exception):
    def __init__(self, status: str, summary: str):
        self.status, self.summary = status, summary


class Orchestrator(ScenarioMixin, SemMixin, OdmrMixin):
    def __init__(self, exp: Experiment, params: dict | None = None):
        self.exp = exp
        self.params = params or {}
        self.images: dict[str, str] = {}          # logical key -> image id
        self.data: dict[str, Any] = {}            # scratch shared between steps of one scenario
        self.pending_interventions: list[dict] = []
        self.handlers = {
            "read_state": self.h_read_state, "acquire": self.h_acquire, "redirect_acquire": self.h_acquire,
            "assess_quality": self.h_assess, "focus_scan": self.h_focus_scan, "apply_focus": self.h_apply_focus,
            "compare": self.h_compare, "report": self.h_report, "segment_roi": self.h_segment_roi,
            "propose_illum": self.h_propose_illum, "apply_safer": self.h_apply_safer, "scan_grid": self.h_scan_grid,
            "segment_all": self.h_segment_all, "rank_unusual": self.h_rank_unusual, "select_target": self.h_select_target,
            "goto_target": self.h_goto_target, "closeup": self.h_closeup, "verify": self.h_verify,
            "design_sweep": self.h_design_sweep, "run_sweep": self.h_run_sweep, "analyze_sweep": self.h_analyze_sweep,
            "recommend": self.h_recommend, "redirect_move": self.h_redirect_move,
            "baseline": self.h_baseline, "zoom_sweep": self.h_zoom_sweep, "fit_resonance": self.h_fit_resonance,
            "stig_scan": self.h_stig_scan, "apply_stig": self.h_apply_stig, "particles": self.h_particles,
        }

    # ------------------------------------------------------------------ helpers
    async def pace(self, factor: float = 1.0):
        if PACE > 0:
            await asyncio.sleep(PACE * factor)

    def img(self, key: str) -> str:
        if key not in self.images:
            raise StepOutcome("skipped", f"required input '{key}' unavailable (an upstream step was skipped or failed)")
        return self.images[key]

    def details(self, inputs=None, tool=None, params=None, result=None, outputs=None, **kw) -> dict:
        d: dict[str, Any] = {"input_data": inputs or []}
        if tool:
            d["tool_call"] = {"tool": tool, "parameters": params or {}}
        if result is not None:
            d["tool_result"] = result
        if outputs:
            d["output_artifacts"] = outputs
        d.update(kw)
        return d

    async def propose(self, step, agent: str, tool: str, args: dict, purpose: str, evidence_ids=None, expected_effect: str = "",
                      alternatives=None, target_roi: str | None = None, risks=None) -> ActionProposal:
        ex = self.exp.executor
        p = ex.make_proposal(agent, tool, args, purpose, evidence_ids, expected_effect, alternatives, step.step_id if step else None, target_roi, risks)
        task = asyncio.ensure_future(ex.submit(p))
        try:
            while not task.done():
                if step:
                    cur = self.exp.step(step.step_id)
                    if cur and cur.status in ("running", "waiting_approval"):
                        want = "waiting_approval" if p.status == ActionStatus.WAITING_FOR_APPROVAL else "running"
                        if cur.status != want:
                            self.exp.update_step(step.step_id, status=want)
                await asyncio.sleep(0.05)
            return await task
        except asyncio.CancelledError:
            task.cancel()
            raise

    async def must(self, step, p: ActionProposal, what: str):
        """Raise a StepOutcome when a proposal did not complete."""
        if p.status == ActionStatus.COMPLETED:
            return
        if p.status == ActionStatus.BLOCKED:
            raise StepOutcome("blocked", f"{what} blocked: {p.block_reason}")
        if p.status == ActionStatus.REJECTED:
            raise StepOutcome("skipped", f"{what} rejected by researcher")
        raise StepOutcome("failed", f"{what} {p.status.value.lower()}: {p.error or ''}")

    def refresh_budget_view(self):
        self.exp.planned_captures_remaining = max(1, planner.pending_captures(self.exp.plan))
        self.exp.publish_instrument()

    # ------------------------------------------------------------------ main loop
    def next_step(self):
        done = {s.step_id for s in self.exp.plan.steps if s.status in ("completed", "skipped", "blocked")}
        for s in self.exp.plan.steps:
            if s.status in ("pending", "modified") and all(d in done for d in s.dependencies):
                return s
        return None

    async def run(self):
        exp = self.exp
        exp.set_status("running")
        exp.emit("planner", "plan_created", f"Planner generated a {len(exp.plan.steps)}-step plan for: {exp.objective}", "success",
                 details={"plan": exp.plan.model_dump(mode="json"), "success_criteria": exp.plan.success_criteria})
        exp.publish_instrument()
        try:
            while True:
                step = self.next_step()
                if step is None:
                    break
                await exp.wait_if_paused()
                if exp.stopped:
                    return
                await self.run_step(step)
                await self.pace(0.4)
            left = [s for s in exp.plan.steps if s.status in ("pending", "modified")]
            if left:
                exp.emit("planner", "plan_stalled", f"{len(left)} step(s) could not run (unmet dependencies after a failure/skip).", "warning")
                exp.set_status("failed")
            else:
                failed = [s for s in exp.plan.steps if s.status == "failed"]
                exp.set_status("failed" if failed else "completed")
                exp.emit("orchestrator", "experiment_finished", "Experiment finished." if not failed else "Experiment finished with failed step(s).",
                         "success" if not failed else "warning")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            exp.emit("orchestrator", "experiment_error", f"Unhandled error: {type(e).__name__}: {e}", "error")
            exp.set_status("failed")
            raise
        finally:
            for a in ("planner", "controller", "analysis", "optimizer", "safety"):
                exp.set_agent(a, "idle", "")
            exp.publish_instrument()

    async def run_step(self, step):
        exp = self.exp
        exp.update_step(step.step_id, status="running")
        exp.set_agent(step.agent_id, "acting", step.objective)
        exp.emit(step.agent_id, "step_started", f"{step.step_id}: {step.objective}", "running", step_id=step.step_id,
                 details={"required_action": step.required_action, "expected_observation": step.expected_observation,
                          "dependencies": step.dependencies})
        self.refresh_budget_view()
        try:
            out = await self.handlers[step.action](step)
            status, summary = ("completed", out or "") if not isinstance(out, tuple) else out
        except StepOutcome as o:
            status, summary = o.status, o.summary
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            status, summary = "failed", f"{type(e).__name__}: {e}"
        cur = exp.step(step.step_id)
        if cur and cur.status == "skipped" and status == "completed":
            status = "skipped"     # researcher skipped it while it was running
        exp.update_step(step.step_id, status=status, result_summary=summary)
        exp.set_agent(step.agent_id, "idle", "")
        evt_status = {"completed": "success", "blocked": "blocked", "skipped": "warning", "failed": "error"}.get(status, "info")
        exp.emit(step.agent_id, "step_finished", f"{step.step_id} {status}: {summary}", evt_status, step_id=step.step_id,
                 details={"status": status, "summary": summary})

    # ------------------------------------------------------------------ researcher interventions
    async def apply_intervention(self, act: dict, received: float) -> str:
        exp, plan = self.exp, self.exp.plan
        kind = act["kind"]
        msg = ""
        if kind == "constraint_no_illum":
            exp.constraints["no_increase_illumination"] = True
            msg = planner.apply_constraint_note(plan, "do not increase illumination")
        elif kind == "constraint_exposure":
            cur = exp.adapter.get_instrument_state()["exposure_ms"]
            cap = act.get("cap_ms") or max(1.0, round(cur * 0.5))
            exp.constraints["exposure_cap_ms"] = cap
            msg = planner.apply_constraint_note(plan, f"exposure capped at {cap} ms (lower exposure)")
        elif kind == "skip_segmentation":
            msg, _ = planner.apply_skip_segmentation(plan)
        elif kind == "redirect":
            by_action = {s.action: s for s in plan.steps}
            moved = by_action.get("goto_target") and by_action["goto_target"].status in ("completed", "running")
            if exp.scenario == "investigate" and not moved:
                self.data["region_filter"] = act["direction"]
                sel = [s for s in plan.steps if s.action in ("select_target", "goto_target", "closeup", "verify") and s.status in ("pending", "modified", "completed")
                       and s.action in ("select_target", "goto_target", "closeup", "verify")]
                sel = [s for s in sel if s.action == "select_target" or s.status != "completed"]
                for s in sel:
                    s.changed, s.modified_by_researcher, s.status = f"Re-targeted to the {act['direction']} region (researcher).", True, "modified"
                msg = planner._log(plan, f"Researcher redirected the investigation to candidates in the {act['direction']} half of the sample; target selection will re-run.", [s.step_id for s in sel])
            else:
                msg, _ = planner.apply_redirect(plan, act["direction"], act.get("distance_um", 150.0))
        else:
            return ""
        exp.pub("plan", plan)
        exp.stats["replans"] += 1
        exp.stats["intervention_latencies_s"].append(time.time() - received)
        exp.emit("planner", "plan_revised", msg, "warning", details={"cause": act, "plan_version": plan.version,
                                                                    "changed": plan.change_log[-1]["changed_step_ids"]})
        return msg
