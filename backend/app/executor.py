"""Centralised command executor. The ONLY code path that mutates the instrument.

Lifecycle: PROPOSED -> VALIDATING -> WAITING_FOR_APPROVAL -> EXECUTING -> COMPLETED
           (+ REJECTED, BLOCKED, FAILED, CANCELLED)
Guarantees: hard safety checks always run first; commands are serialised by one lock; pause prevents new
starts; stale proposals are re-validated; every transition is appended to a hash-chained audit log.
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from .config import APPROVAL_TIMEOUT_S, LIMITS
from .microscope.base import AcquisitionAborted, UnsupportedCapability
from .safety import PARAM_OF, SafetyContext, assess, combine
from .schemas import ActionProposal, ActionStatus, ExecutionMode, TERMINAL, now

if TYPE_CHECKING:
    from .experiment import Experiment

TITLES = {"set_laser_power": "Change laser power", "set_mw_power": "Change microwave power", "set_freq_range": "Change frequency range", "set_n_points": "Change number of points",
          "set_point_dwell": "Change per-point dwell", "set_averages": "Change number of averages", "set_beam_voltage": "Change beam voltage", "set_beam_current": "Change beam current", "set_dwell_time": "Change dwell time",
          "set_magnification": "Change magnification", "set_stigmation": "Adjust stigmation", "move_stage": "Move stage", "set_focus": "Adjust focus", "autofocus": "Run autofocus",
          "set_exposure": "Change exposure", "set_illumination": "Change illumination", "set_objective": "Change objective",
          "set_gain": "Change detector gain", "capture_image": "Acquire image", "acquire_z_stack": "Acquire Z-stack",
          "acquire_spectrum": "Acquire spectrum"}


def build_preview(tool: str, args: dict, st: dict) -> dict:
    if tool == "move_stage":
        return {"parameter": "stage position (um)", "current_value": [st["stage_x_um"], st["stage_y_um"]],
                "proposed_value": [args.get("x"), args.get("y")]}
    one = {"set_focus": ("focus (um)", "focus_um", "z"), "set_exposure": ("exposure (ms)", "exposure_ms", "milliseconds"),
           "set_illumination": ("illumination (%)", "illumination_pct", "power"),
           "set_objective": ("objective (x)", "objective", "magnification"), "set_gain": ("detector gain", "gain", "gain")}
    if tool in one:
        label, key, arg = one[tool]
        return {"parameter": label, "current_value": st[key], "proposed_value": args.get(arg)}
    sem = {"set_beam_voltage": ("beam voltage (kV)", "beam_kv", "kv"), "set_beam_current": ("beam current (pA)", "beam_current_pa", "pa"),
           "set_dwell_time": ("dwell time (us)", "dwell_us", "us"), "set_magnification": ("magnification (x)", "magnification", "mag")}
    if tool in sem:
        label, key, arg = sem[tool]
        return {"parameter": label, "current_value": st[key], "proposed_value": args.get(arg)}
    od = {"set_laser_power": ("laser power (mW)", "laser_mw", "mw"), "set_mw_power": ("microwave power (dBm)", "mw_dbm", "dbm"), "set_n_points": ("points per sweep", "n_points", "n"),
          "set_point_dwell": ("dwell per point (ms)", "dwell_ms", "ms"), "set_averages": ("averaged sweeps", "n_avg", "n")}
    if tool in od:
        label, key, arg = od[tool]
        return {"parameter": label, "current_value": st[key], "proposed_value": args.get(arg)}
    if tool == "set_freq_range":
        return {"parameter": "frequency range (GHz)", "current_value": [st["f_start_ghz"], st["f_stop_ghz"]], "proposed_value": [args.get("start"), args.get("stop")]}
    if tool == "acquire_spectrum" and st.get("modality") == "odmr":
        return {"parameter": "acquisition", "current_value": None, "proposed_value": f"{st['n_points']} pts x {st['dwell_ms']} ms x {st['n_avg']} avg @ {st['laser_mw']} mW, {st['mw_dbm']} dBm ({st['acq_time_s']} s)"}
    if tool == "set_stigmation":
        return {"parameter": "stigmation (x, y)", "current_value": [st["stig_x"], st["stig_y"]], "proposed_value": [args.get("x"), args.get("y")]}
    if tool == "capture_image" and st.get("modality") == "sem":
        return {"parameter": "acquisition", "current_value": None,
                "proposed_value": f"1 frame @ {st['beam_kv']} kV, {st['beam_current_pa']} pA, {st['dwell_us']} us/px, {st['magnification']:.0f}x"}
    if tool == "capture_image":
        return {"parameter": "acquisition", "current_value": None,
                "proposed_value": f"1 frame @ {st['illumination_pct']}% x {st['exposure_ms']} ms"}
    if tool == "acquire_z_stack":
        return {"parameter": "z-stack", "current_value": st["focus_um"],
                "proposed_value": f"{args.get('n_slices')} slices, z {args.get('z_start')}-{args.get('z_end')} um"}
    if tool == "autofocus":
        return {"parameter": "focus (um)", "current_value": st["focus_um"], "proposed_value": "auto (gradient-energy search)"}
    return {"parameter": tool, "current_value": None, "proposed_value": None}


class CommandExecutor:
    def __init__(self, exp: "Experiment"):
        self.exp = exp

    @property
    def adapter(self):
        return self.exp.adapter

    # ------------------------------------------------------------ proposal construction
    def make_proposal(self, agent: str, tool: str, args: dict, purpose: str = "", evidence_ids=None, expected_effect: str = "",
                      alternatives=None, step_id=None, target_roi=None, risks=None) -> ActionProposal:
        st = self.adapter.get_instrument_state()
        p = ActionProposal(experiment_id=self.exp.id, agent_id=agent, tool_name=tool, arguments=dict(args), purpose=purpose,
                           evidence_ids=evidence_ids or [], expected_effect=expected_effect, alternatives=alternatives or [],
                           instrument_state_version=st["state_version"], title=TITLES.get(tool, tool), step_id=step_id,
                           target_roi_evidence_id=target_roi, risks=risks or [])
        for k, v in build_preview(tool, p.arguments, st).items():
            setattr(p, k, v)
        return p

    def _ctx(self, p: ActionProposal) -> SafetyContext:
        return SafetyContext(state=self.adapter.get_instrument_state(), capabilities=self.adapter.get_capabilities(),
                             mode=self.exp.mode, constraints=self.exp.constraints,
                             open_proposals=[x for x in self.exp.proposals.values() if x.status not in TERMINAL],
                             planned_captures_remaining=self.exp.planned_captures_remaining)

    async def validate(self, p: ActionProposal):
        """Deterministic checks first; then the Safety Agent's semantic layer (which can only add caution)."""
        det = assess(p.tool_name, p.arguments, self._ctx(p), p)
        sem = await self.exp.platform.safety_agent.review(self.exp, p, det)
        return combine(det, sem.get("escalate", False), sem.get("escalate", False), sem.get("notes", []))

    # ------------------------------------------------------------ lifecycle
    def _set(self, p: ActionProposal, status: ActionStatus, **kw):
        p.status = status
        for k, v in kw.items():
            setattr(p, k, v)
        self.exp.put_proposal(p)
        self.exp.audit(f"status:{status.value}", p.proposal_id,
                       {"tool": p.tool_name, "args": p.arguments, "agent": p.agent_id, **{k: str(v) for k, v in kw.items()}})

    async def submit(self, p: ActionProposal, auto_approve: bool = False) -> ActionProposal:
        exp = self.exp
        exp.decisions[p.proposal_id] = asyncio.Queue()
        self._set(p, ActionStatus.PROPOSED)
        exp.emit(p.agent_id, "action_proposed", f"{p.agent_id} proposes: {p.title} ({p.parameter}: {p.current_value} -> {p.proposed_value})",
                 "info", p.evidence_ids, p.proposal_id, p.step_id,
                 details={"tool_call": {"tool": p.tool_name, "arguments": p.arguments}, "purpose": p.purpose,
                          "expected_effect": p.expected_effect})
        while True:
            if exp.stopped:
                self._set(p, ActionStatus.CANCELLED, error="experiment stopped")
                return p
            self._set(p, ActionStatus.VALIDATING)
            exp.set_agent("safety", "acting", f"validating {p.title}")
            a = await self.validate(p)
            p.safety, p.risk_level = a, a.risk_level
            if a.hard_blocked:
                failed = [c for c in a.checks if not c.passed and c.severity == "hard"]
                reason = "; ".join(f"[{c.rule_id}] {c.detail}" for c in failed)
                p.alternatives = a.safer_alternatives or p.alternatives
                exp.stats["unsafe_blocked"] += 1
                self._set(p, ActionStatus.BLOCKED, block_reason=reason)
                exp.emit("safety", "action_blocked", f"BLOCKED before execution: {p.title}. {failed[0].detail}", "blocked",
                         p.evidence_ids, p.proposal_id, p.step_id,
                         details={"safety": a.model_dump(mode="json"), "failed_checks": [c.model_dump() for c in failed]})
                exp.set_agent("safety", "idle", "")
                return p
            p.requires_approval = a.human_required and not auto_approve
            if p.requires_approval and not p.approved:
                self._set(p, ActionStatus.WAITING_FOR_APPROVAL)
                exp.emit("safety", "approval_requested", f"Approval required ({a.risk_level} risk): {p.title}", "waiting",
                         p.evidence_ids, p.proposal_id, p.step_id, details={"safety": a.model_dump(mode="json")})
                exp.set_agent("safety", "waiting", "awaiting researcher")
                decision = await self._wait_decision(p)
                exp.set_agent("safety", "idle", "")
                if decision == "reject":
                    self._set(p, ActionStatus.REJECTED, human_decision="rejected")
                    return p
                if decision == "cancel":
                    self._set(p, ActionStatus.CANCELLED, error="experiment stopped / cancelled")
                    return p
                if decision == "timeout":
                    self._set(p, ActionStatus.CANCELLED, error="approval timed out")
                    return p
                if decision == "modified":
                    continue  # re-validate the modified parameters from scratch
                p.approved, p.human_decision = True, "approved"
                self.exp.audit("human_approved", p.proposal_id, {"tool": p.tool_name, "args": p.arguments})
            exp.set_agent("safety", "idle", "")
            # ---- execution gate: pause blocks new starts
            await exp.wait_if_paused()
            if exp.stopped:
                self._set(p, ActionStatus.CANCELLED, error="experiment stopped")
                return p
            async with exp.platform.adapter_lock:     # serialise every instrument-changing command
                if exp.stopped:
                    self._set(p, ActionStatus.CANCELLED, error="experiment stopped")
                    return p
                st = self.adapter.get_instrument_state()
                if p.instrument_state_version != st["state_version"]:
                    stale_v = p.instrument_state_version
                    before = (p.current_value, p.proposed_value)
                    p.revalidation_count += 1
                    p.instrument_state_version = st["state_version"]
                    for k, v in build_preview(p.tool_name, p.arguments, st).items():
                        setattr(p, k, v)
                    if before[0] != p.current_value and p.requires_approval:
                        p.approved = False  # approval was for a different before->after change
                    exp.emit("safety", "stale_revalidation",
                             f"{p.title}: instrument state changed v{stale_v} -> v{st['state_version']}; re-validating before execution",
                             "warning", p.evidence_ids, p.proposal_id, p.step_id,
                             details={"stale_version": stale_v, "current_version": st["state_version"],
                                      "preview_changed": before[0] != p.current_value})
                    self.exp.audit("stale_revalidation", p.proposal_id, {"from": stale_v, "to": st["state_version"]})
                    continue
                return await self._execute(p)

    async def _wait_decision(self, p: ActionProposal) -> str:
        q = self.exp.decisions[p.proposal_id]
        try:
            kind, payload = await asyncio.wait_for(q.get(), timeout=APPROVAL_TIMEOUT_S)
        except asyncio.TimeoutError:
            return "timeout"
        if kind == "modify":
            p.arguments.update(payload or {})
            st = self.adapter.get_instrument_state()
            p.instrument_state_version = st["state_version"]
            p.approved = False
            for k, v in build_preview(p.tool_name, p.arguments, st).items():
                setattr(p, k, v)
            p.human_decision = "modified"
            self.exp.audit("human_modified", p.proposal_id, {"args": p.arguments})
            self.exp.emit("human", "action_modified", f"Researcher modified parameters of {p.title}: {p.arguments}", "info",
                          p.evidence_ids, p.proposal_id, p.step_id)
            return "modified"
        return kind  # approve | reject | cancel

    async def _execute(self, p: ActionProposal) -> ActionProposal:
        exp, a, t, args = self.exp, self.adapter, p.tool_name, p.arguments
        self._set(p, ActionStatus.EXECUTING)
        exp.set_agent("controller", "acting", f"executing {p.title}")
        exp.emit("controller", "tool_call", f"Executing {t}({args})", "running", p.evidence_ids, p.proposal_id, p.step_id,
                 details={"tool_call": {"tool": t, "arguments": args}, "state_before": a.get_instrument_state()})
        try:
            result = await asyncio.wait_for(self._run(t, args, p), timeout=LIMITS.acquisition_timeout_s)
            self._set(p, ActionStatus.COMPLETED, result=result)
            exp.publish_instrument()
            exp.emit("controller", "tool_result", f"{p.title} completed", "success", p.evidence_ids, p.proposal_id, p.step_id,
                     details={"tool_call": {"tool": t, "arguments": args}, "tool_result": result,
                              "state_after": a.get_instrument_state()},
                     artifact_ids=[f"ART-{i}" for i in result.get("image_ids", [])])
        except asyncio.TimeoutError:
            await a.stop_acquisition()
            self._set(p, ActionStatus.FAILED, error=f"acquisition timeout after {LIMITS.acquisition_timeout_s}s; stop issued")
            exp.emit("controller", "tool_error", f"{p.title} timed out; stop_acquisition issued", "error", None, p.proposal_id, p.step_id)
        except AcquisitionAborted as e:
            self._set(p, ActionStatus.CANCELLED, error=str(e))
        except UnsupportedCapability as e:
            self._set(p, ActionStatus.FAILED, error=str(e))
            exp.emit("controller", "tool_error", str(e), "error", None, p.proposal_id, p.step_id)
        except asyncio.CancelledError:
            self._set(p, ActionStatus.CANCELLED, error="cancelled")
            raise
        except Exception as e:  # noqa: BLE001
            self._set(p, ActionStatus.FAILED, error=f"{type(e).__name__}: {e}")
            exp.emit("controller", "tool_error", f"{p.title} failed: {e}", "error", None, p.proposal_id, p.step_id)
        finally:
            exp.set_agent("controller", "idle", "")
        return p

    async def _run(self, t: str, args: dict, p: ActionProposal) -> dict[str, Any]:
        a, exp = self.adapter, self.exp
        if t == "move_stage":
            return await a.move_stage(args["x"], args["y"])
        if t == "set_focus":
            return await a.set_focus(args["z"])
        if t == "set_exposure":
            return await a.set_exposure(args["milliseconds"])
        if t == "set_illumination":
            return await a.set_illumination(args["power"])
        if t == "set_objective":
            return await a.set_objective(args["magnification"])
        if t == "set_gain":
            return await a.set_gain(args["gain"])
        if t == "set_beam_voltage":
            return await a.set_beam_voltage(args["kv"])
        if t == "set_beam_current":
            return await a.set_beam_current(args["pa"])
        if t == "set_dwell_time":
            return await a.set_dwell_time(args["us"])
        if t == "set_magnification":
            return await a.set_magnification(args["mag"])
        if t == "set_stigmation":
            return await a.set_stigmation(args["x"], args["y"])
        if t == "autofocus":
            r = await a.autofocus()
            return r
        if t == "capture_image":
            cr = await a.capture_image()
            rec = exp.ingest_capture(cr, series=args.get("series"), label=args.get("label", ""))
            return {"image_ids": [rec.image_id], "dose": cr.metadata["dose"], "acquisition_time_s": cr.metadata["acquisition_time_s"]}
        if t == "acquire_z_stack":
            crs = await a.acquire_z_stack(args["z_start"], args["z_end"], int(args["n_slices"]))
            series = args.get("series") or f"zstack-{p.proposal_id}"
            ids = [exp.ingest_capture(cr, series=series, label=f"z={cr.metadata['focus_um']:.1f}").image_id for cr in crs]
            return {"image_ids": ids, "series": series, "z_values": [cr.metadata["focus_um"] for cr in crs]}
        if t == "set_laser_power":
            return await a.set_laser_power(args["mw"])
        if t == "set_mw_power":
            return await a.set_mw_power(args["dbm"])
        if t == "set_freq_range":
            return await a.set_freq_range(args["start"], args["stop"])
        if t == "set_n_points":
            return await a.set_n_points(args["n"])
        if t == "set_point_dwell":
            return await a.set_point_dwell(args["ms"])
        if t == "set_averages":
            return await a.set_averages(args["n"])
        if t == "acquire_spectrum":
            sr = await a.acquire_spectrum()
            rec = exp.ingest_spectrum(sr, series=args.get("series"), label=args.get("label", ""))
            return {"image_ids": [rec.image_id], "spectrum_ids": [rec.image_id], "dose": sr.metadata["dose"], "acquisition_time_s": sr.metadata["acquisition_time_s"]}
        raise ValueError(f"unknown tool {t}")

    # ------------------------------------------------------------ human decisions
    def decide(self, proposal_id: str, action: str, args: dict | None = None) -> dict:
        exp = self.exp
        p = exp.proposals.get(proposal_id)
        if not p:
            raise KeyError(proposal_id)
        if p.status == ActionStatus.BLOCKED:
            exp.audit("human_override_refused", proposal_id, {"action": action, "reason": "hard safety block cannot be overridden"})
            if action == "approve":
                return {"ok": False, "error": "Blocked by a hard safety constraint; approval cannot override it. Reject, modify the parameters, or request a safer alternative."}
            p.human_decision = {"reject": "rejected_blocked", "request_alternative": "requested_alternative", "modify": "modified"}.get(action, action)
            exp.put_proposal(p)
            exp.audit("human_decision_on_blocked", proposal_id, {"action": action, "args": args})
            sig = exp.block_signals.get(proposal_id)
            derived = None
            if action == "modify" and args:
                np_ = self.make_proposal("human", p.tool_name, {**p.arguments, **args}, purpose=f"Researcher-modified version of {p.proposal_id}",
                                         evidence_ids=p.evidence_ids, expected_effect=p.expected_effect, step_id=p.step_id)
                derived = np_.proposal_id
                exp.block_signals[proposal_id + ":derived"] = asyncio.ensure_future(self.submit(np_))
            decision = {"action": action, "derived": derived}
            exp.block_decisions[proposal_id] = decision          # durable: survives a click that beats the waiter
            if sig and not sig.done():
                sig.set_result(decision)
            return {"ok": True, "derived_proposal": derived}
        if p.status != ActionStatus.WAITING_FOR_APPROVAL:
            return {"ok": False, "error": f"proposal is {p.status.value}, not awaiting approval"}
        q = exp.decisions[proposal_id]
        q.put_nowait(({"approve": "approve", "reject": "reject", "modify": "modify"}.get(action, action), args))
        return {"ok": True}
