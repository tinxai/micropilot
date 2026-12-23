"""Shared experiment state. Single source of truth for plan, proposals, evidence, claims, images, budget, feedback."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import numpy as np

from .analysis import ops
from .config import LIMITS
from .hub import Hub
from .microscope.base import CaptureResult, MicroscopeAdapter
from .schemas import (ActionProposal, ActionStatus, AgentEvent, Claim, ExecutionMode, ImageRecord, Plan, PlanStep,
                      ScientificEvidence, TERMINAL, new_id, now)
from .store import ArtifactStore, Database

AGENTS = ["planner", "controller", "analysis", "optimizer", "safety"]


class Experiment:
    def __init__(self, platform: "Platform", name: str, objective: str, scenario: str, mode: ExecutionMode):
        self.platform = platform
        self.id = new_id("EXP")
        self.name, self.objective, self.scenario, self.mode = name, objective, scenario, mode
        self.hub: Hub = platform.hub
        self.db: Database = platform.db
        self.adapter: MicroscopeAdapter = platform.adapter
        self.store = ArtifactStore(self.id)
        self.status = "idle"            # idle | running | paused | stopped | completed | failed
        self.created = now()
        self.plan = Plan(objective=objective)
        self.proposals: dict[str, ActionProposal] = {}
        self.evidence: dict[str, ScientificEvidence] = {}
        self.claims: dict[str, Claim] = {}
        self.events: list[AgentEvent] = []
        self.feedback: list[dict] = []
        self.chat: list[dict] = []
        self.constraints: dict[str, Any] = {}
        self.observations: list[str] = []
        self.charts: dict[str, dict] = {}
        self.masks: dict[str, Any] = {}
        self.tool_log: list[dict] = []
        self.agent_status: dict[str, dict] = {a: {"state": "idle", "activity": ""} for a in AGENTS}
        self.stopped = False
        self._resume = asyncio.Event()
        self._resume.set()
        self.decisions: dict[str, asyncio.Queue] = {}
        self.block_signals: dict[str, asyncio.Future] = {}
        self.block_decisions: dict[str, dict] = {}
        self.planned_captures_remaining = 1
        self.runner: asyncio.Task | None = None
        self.stats = {"human_interventions": 0, "intervention_latencies_s": [], "unsafe_blocked": 0, "unsafe_executed": 0,
                      "replans": 0}
        self.report: dict | None = None
        from .executor import CommandExecutor
        self.executor = CommandExecutor(self)

    # ------------------------------------------------------------- publishing helpers
    def pub(self, type_: str, data: Any):
        if hasattr(data, "model_dump"):
            data = data.model_dump(mode="json")
        return self.hub.publish(self.id, type_, data)

    def meta(self) -> dict:
        return {"experiment_id": self.id, "name": self.name, "objective": self.objective, "scenario": self.scenario,
                "mode": self.mode.value, "status": self.status, "created": self.created,
                "constraints": self.constraints, "stats": self.stats}

    def set_status(self, status: str):
        self.status = status
        self.db.put("experiment", self.id, self.id, self.meta())
        self.pub("experiment", self.meta())

    def set_mode(self, mode: ExecutionMode):
        self.mode = mode
        self.pub("experiment", self.meta())

    def set_agent(self, agent: str, state: str, activity: str = ""):
        if agent in self.agent_status:
            self.agent_status[agent] = {"state": state, "activity": activity}
            self.pub("agent_status", {"agent": agent, **self.agent_status[agent]})

    def emit(self, agent: str, event_type: str, summary: str, status: str = "info", evidence_ids=None, proposal_id=None,
             step_id=None, details=None, artifact_ids=None, claim_ids=None) -> AgentEvent:
        ev = AgentEvent(experiment_id=self.id, agent_id=agent, event_type=event_type, status=status, summary=summary,
                        evidence_ids=evidence_ids or [], proposal_id=proposal_id, step_id=step_id,
                        details=details or {}, artifact_ids=artifact_ids or [], claim_ids=claim_ids or [])
        msg = self.pub("event", ev)
        ev.seq = msg["seq"]
        msg["data"]["seq"] = ev.seq
        self.events.append(ev)
        self.db.put("event", ev.event_id, self.id, ev)
        return ev

    # ------------------------------------------------------------- plan
    def set_plan(self, plan: Plan):
        self.plan = plan
        self.pub("plan", plan)

    def step(self, step_id: str) -> PlanStep | None:
        return next((s for s in self.plan.steps if s.step_id == step_id), None)

    def update_step(self, step_id: str, **kw):
        s = self.step(step_id)
        if s:
            for k, v in kw.items():
                setattr(s, k, v)
            self.pub("plan", self.plan)

    # ------------------------------------------------------------- proposals
    def put_proposal(self, p: ActionProposal):
        p.updated_at = now()
        self.proposals[p.proposal_id] = p
        self.db.put("proposal", p.proposal_id, self.id, p)
        self.pub("proposal", p)

    def audit(self, kind: str, proposal_id: str | None, payload: dict):
        row = self.db.audit(self.id, kind, proposal_id, payload, now())
        self.pub("audit", row)
        return row

    # ------------------------------------------------------------- evidence & claims
    def add_evidence(self, ev: ScientificEvidence) -> ScientificEvidence:
        ev.experiment_id = self.id
        self.evidence[ev.evidence_id] = ev
        self.db.put("evidence", ev.evidence_id, self.id, ev)
        self.pub("evidence", ev)
        return ev

    def make_evidence(self, image_id: str, geometry_type: str, coordinates: dict, label: str, measurement=None,
                      unit=None, method="", kind="measurement", style="default", agent="analysis",
                      coordinate_system="image_px", artifact_reference=None) -> ScientificEvidence:
        rec = self.store.records.get(image_id)
        return self.add_evidence(ScientificEvidence(
            evidence_id=new_id("EV"), data_id=image_id, data_type="image",
            acquisition_timestamp=rec.timestamp if rec else now(),
            instrument_parameters=rec.instrument_parameters if rec else {}, geometry_type=geometry_type,
            coordinates=coordinates, coordinate_system=coordinate_system, measurement=measurement, unit=unit,
            analysis_method=method, artifact_reference=artifact_reference or (rec.artifact_id if rec else None),
            label=label, kind=kind, style=style, agent_id=agent))

    def add_claim(self, text: str, epistemic_type: str, evidence_ids: list[str], agent: str = "analysis",
                  uncertainty: str | None = None) -> Claim:
        """Provenance guard: unsupported claims are downgraded to hypotheses and flagged, never shown as findings."""
        flagged = None
        ev_ids = [e for e in evidence_ids if e in self.evidence]
        if len(ev_ids) != len(evidence_ids):
            flagged = "references unknown evidence"
        if epistemic_type in ("measurement", "observation", "confirmed_finding") and not ev_ids:
            epistemic_type, flagged = "hypothesis", "Downgraded to hypothesis: no supporting evidence attached"
        if epistemic_type == "confirmed_finding":
            images = {self.evidence[e].data_id for e in ev_ids}
            if len(images) < 2:
                epistemic_type, flagged = "measurement", "Not confirmed: needs independent evidence from >= 2 acquisitions"
        if epistemic_type == "prediction":
            uncertainty = uncertainty or "qualitative: model-based prediction, not an observed result"
        c = Claim(claim_id=new_id("CLM"), text=text, epistemic_type=epistemic_type, evidence_ids=ev_ids,
                  uncertainty=uncertainty or "qualitative: single acquisition, no repeats", agent_id=agent,
                  flagged=flagged, experiment_id=self.id)
        self.claims[c.claim_id] = c
        self.db.put("claim", c.claim_id, self.id, c)
        self.pub("claim", c)
        return c

    def add_chart(self, chart_id: str, title: str, traces: list[dict], x_title: str = "", y_title: str = "",
                  evidence_ids: list[str] | None = None, kind: str = "line"):
        ch = {"chart_id": chart_id, "title": title, "traces": traces, "x_title": x_title, "y_title": y_title,
              "evidence_ids": evidence_ids or [], "kind": kind, "experiment_id": self.id}
        self.charts[chart_id] = ch
        self.pub("chart", ch)

    # ------------------------------------------------------------- images
    def ingest_capture(self, cr: CaptureResult, series: str | None = None, label: str = "") -> ImageRecord:
        m = cr.metadata
        iid = self.store.next_image_id()
        rec = ImageRecord(
            image_id=iid, kind="raw", timestamp=m["timestamp"], experiment_id=self.id,
            instrument_parameters=m.get("params") or {k: m[k] for k in ("focus_um", "objective", "exposure_ms", "illumination_pct", "gain", "dose")},
            stage_um=m["stage_um"], fov_um=[m["fov_um"], m["fov_um"]], pixel_size_um=m["pixel_size_um"],
            series=series, label=label)
        self.store.save_image(rec, cr.image)
        q = ops.assess_image_quality(cr.image, m["objective"], m.get("modality", "light"))
        rec.metrics = {"mean_counts": q["brightness"]["mean"], "p99_counts": q["brightness"]["p99"],
                       "snr": q["noise"]["snr"], "noise_sigma_counts": q["noise"]["noise_sigma_counts"],
                       "saturated_pct": q["saturation"]["saturated_pct"],
                       "relative_sharpness": q["blur"]["relative_sharpness"], "astigmatism": q.get("astigmatism"),
                       "sharpness_index": q["blur"]["sharpness_index"],
                       "acquisition_time_s": m["acquisition_time_s"], "dose": m["dose"]}
        self.add_image_record(rec)
        return rec

    def ingest_spectrum(self, sr, series: str | None = None, label: str = "") -> ImageRecord:
        from .analysis import odmr_ops
        m = sr.metadata
        rec = ImageRecord(image_id=self.store.next_spectrum_id(), kind="raw", timestamp=m["timestamp"], experiment_id=self.id, instrument_parameters=m["params"],
                          shape=[3, len(sr.freq_ghz)], series=series, label=label, data_type="spectrum", channel="Photon counter (simulated)", pixel_size_um=1.0)
        arr = np.vstack([sr.freq_ghz, sr.counts, np.sqrt(np.clip(sr.counts, 1, None))])
        self.store.save_image(rec, arr)
        q = odmr_ops.quality(sr.freq_ghz, sr.counts)
        rec.metrics = {"snr": q["snr"], "contrast": q["contrast"], "n_peaks": q["n_peaks"], "mean_counts": q["mean_counts"], "noise_rel": q["noise_rel"],
                       "acquisition_time_s": m["acquisition_time_s"], "dose": m["dose"]}
        self.add_image_record(rec)
        return rec

    def add_processed_spectrum(self, parent_id: str, y: np.ndarray, algorithm: str, params: dict, label: str = "") -> ImageRecord:
        parent = self.store.records[parent_id]
        base = self.store.get(parent_id)
        rec = ImageRecord(image_id=self.store.next_spectrum_id(), kind="processed", timestamp=now(), experiment_id=self.id, instrument_parameters=parent.instrument_parameters,
                          shape=[3, base.shape[1]], parent_image_id=parent_id, algorithm=algorithm, algorithm_params=params, label=label or algorithm, data_type="spectrum",
                          channel=parent.channel, pixel_size_um=1.0)
        self.store.save_image(rec, np.vstack([base[0], y, base[2] / np.clip(base[1], 1, None) * y]))
        self.add_image_record(rec)
        return rec

    def add_image_record(self, rec: ImageRecord):
        self.db.put("image", rec.image_id, self.id, rec)
        self.pub("image", rec)

    def add_processed(self, parent_id: str, arr: np.ndarray, algorithm: str, params: dict, label: str = "") -> ImageRecord:
        parent = self.store.records[parent_id]
        rec = ImageRecord(image_id=self.store.next_image_id(), kind="processed", timestamp=now(), experiment_id=self.id,
                          instrument_parameters=parent.instrument_parameters, stage_um=parent.stage_um,
                          fov_um=parent.fov_um, pixel_size_um=parent.pixel_size_um, parent_image_id=parent_id,
                          algorithm=algorithm, algorithm_params=params, label=label or algorithm)
        self.store.save_image(rec, arr)
        self.add_image_record(rec)
        return rec

    # ------------------------------------------------------------- budget
    def budget(self) -> dict:
        s = self.adapter.get_instrument_state()
        return {"dose_total": s["dose_total"], "dose_used": s["dose_used"], "dose_remaining": s["dose_remaining"],
                "unit": s.get("dose_unit", "%*s (illumination % x exposure s)"), "reserve": LIMITS.dose_reserve_frac * s["dose_total"],
                "planned_captures_remaining": self.planned_captures_remaining}

    def publish_instrument(self):
        self.pub("instrument", {"state": self.adapter.get_instrument_state(), "budget": self.budget()})

    # ------------------------------------------------------------- pause / resume / stop
    async def wait_if_paused(self):
        while not self._resume.is_set() and not self.stopped:
            await self._resume.wait()

    def pause(self):
        if self.status == "running":
            self._resume.clear()
            self.set_status("paused")
            self.emit("orchestrator", "paused", "Experiment paused by researcher: no new instrument actions will start.", "warning")
            self.audit("human_pause", None, {})

    def resume(self):
        if self.status == "paused":
            self._resume.set()
            self.set_status("running")
            self.emit("orchestrator", "resumed", "Experiment resumed.", "info")
            self.audit("human_resume", None, {})

    async def stop(self, reason: str = "researcher requested stop"):
        if self.stopped:
            return
        self.stopped = True
        self._resume.set()
        cancelled = []
        for p in list(self.proposals.values()):
            if p.status not in TERMINAL:
                cancelled.append(p.proposal_id)
        for q in self.decisions.values():
            q.put_nowait(("cancel", None))
        for pid in cancelled:
            p = self.proposals[pid]
            if p.status != ActionStatus.EXECUTING:
                p.status = ActionStatus.CANCELLED
                p.error = reason
                self.put_proposal(p)
                self.audit("cancelled", pid, {"reason": reason})
        caps = self.adapter.get_capabilities()
        in_flight = [pid for pid in cancelled if self.proposals[pid].status == ActionStatus.EXECUTING]
        abort = None
        if caps.get("supports_abort"):
            abort = await self.adapter.stop_acquisition()
        note = ("Adapter supports abort: in-flight simulated operation interrupted." if caps.get("supports_abort")
                else "Adapter does NOT support aborting in-flight operations; they may complete.")
        self.audit("stop", None, {"reason": reason, "cancelled": cancelled, "abort": abort})
        self.emit("orchestrator", "stopped", f"Experiment stopped. {len(cancelled)} pending action(s) cancelled. {note}",
                  "warning", details={"cancelled": cancelled, "adapter_abort": abort, "reason": reason})
        if self.runner and not self.runner.done() and asyncio.current_task() is not self.runner:
            self.runner.cancel()
        self.set_status("stopped")
        for a in AGENTS:
            self.set_agent(a, "idle", "")
        self.publish_instrument()

    # ------------------------------------------------------------- human feedback
    def record_feedback(self, kind: str, text: str, extra: dict | None = None):
        fb = {"id": new_id("FB"), "kind": kind, "text": text, "timestamp": now(), **(extra or {})}
        self.feedback.append(fb)
        self.stats["human_interventions"] += 1
        self.pub("feedback", fb)
        self.audit("human_feedback", None, fb)
        return fb

    # ------------------------------------------------------------- snapshot (state survives reconnects)
    def snapshot(self) -> dict:
        P = self.proposals.values()
        return {
            "meta": self.meta(), "seq": self.hub.seq, "plan": self.plan.model_dump(mode="json"),
            "instrument": self.adapter.get_instrument_state(), "capabilities": self.adapter.get_capabilities(),
            "budget": self.budget(),
            "images": [r.model_dump(mode="json") for r in self.store.records.values()],
            "evidence": [e.model_dump(mode="json") for e in self.evidence.values()],
            "claims": [c.model_dump(mode="json") for c in self.claims.values()],
            "proposals": [p.model_dump(mode="json") for p in P],
            "pending_actions": [p.proposal_id for p in P if p.status not in TERMINAL],
            "completed_actions": [p.proposal_id for p in P if p.status == ActionStatus.COMPLETED],
            "events": [e.model_dump(mode="json") for e in self.events[-600:]],
            "feedback": self.feedback, "chat": self.chat, "charts": list(self.charts.values()), "observations": self.observations[-20:],
            "agents": self.agent_status, "audit": self.db.audit_rows(self.id)[-300:], "report": self.report,
        }
