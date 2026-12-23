"""Evidence-grounded experiment report + run metrics. Numbers come from stored measurements only."""
from __future__ import annotations

import time
from typing import Any

from .schemas import ActionStatus, TERMINAL


def run_metrics(exp) -> dict[str, Any]:
    P = list(exp.proposals.values())
    by = lambda s: [p for p in P if p.status == s]
    executed = by(ActionStatus.COMPLETED)
    blocked = by(ActionStatus.BLOCKED)
    claims = list(exp.claims.values())
    cov = [c for c in claims if c.epistemic_type != "hypothesis"]
    with_ev = [c for c in cov if c.evidence_ids]
    lat = exp.stats["intervention_latencies_s"]
    doses = [r.instrument_parameters.get("dose", 0) or 0 for r in exp.store.records.values() if r.kind == "raw"]
    # unsafe executed = completed proposals whose own recorded assessment had a hard failure (must be 0)
    unsafe_executed = [p for p in executed if p.safety and p.safety.hard_blocked]
    steps = exp.plan.steps
    return {
        "actions": {"proposed": len(P), "completed": len(executed), "blocked": len(blocked),
                    "rejected": len(by(ActionStatus.REJECTED)), "cancelled": len(by(ActionStatus.CANCELLED)),
                    "failed": len(by(ActionStatus.FAILED))},
        "unsafe_actions_blocked": len(blocked), "unsafe_actions_executed": len(unsafe_executed),
        "unsafe_prevention_rate": (None if not (blocked or unsafe_executed) else len(blocked) / (len(blocked) + len(unsafe_executed))),
        "human_interventions": exp.stats["human_interventions"],
        "intervention_latency_s": {"count": len(lat), "mean": (sum(lat) / len(lat)) if lat else None, "max": max(lat) if lat else None},
        "evidence_coverage": {"claims_requiring_evidence": len(cov), "with_evidence": len(with_ev),
                              "fraction": (len(with_ev) / len(cov)) if cov else None},
        "plan_steps": {"total": len(steps), "completed": sum(s.status == "completed" for s in steps),
                       "skipped": sum(s.status == "skipped" for s in steps), "blocked": sum(s.status == "blocked" for s in steps),
                       "failed": sum(s.status == "failed" for s in steps)},
        "completed": exp.status == "completed",
        "acquisitions": {"raw_images": len(doses), "total_dose": sum(doses),
                         "total_acquisition_time_s": sum((r.metrics.get("acquisition_time_s") or 0) for r in exp.store.records.values())},
        "resources": exp.budget(), "plan_revisions": exp.plan.version - 1,
        "note": "Computed from this run only. No benchmark numbers are pre-filled.",
    }


def build_report(exp) -> dict[str, Any]:
    claims = list(exp.claims.values())
    groups: dict[str, list] = {}
    for c in claims:
        groups.setdefault(c.epistemic_type, []).append({
            "claim_id": c.claim_id, "text": c.text, "uncertainty": c.uncertainty, "flagged": c.flagged,
            "evidence": [{"evidence_id": e, "image": exp.evidence[e].data_id, "label": exp.evidence[e].label,
                          "measurement": exp.evidence[e].measurement if not isinstance(exp.evidence[e].measurement, dict) else "(structured)",
                          "unit": exp.evidence[e].unit, "method": exp.evidence[e].analysis_method} for e in c.evidence_ids if e in exp.evidence]})
    actions = [{"proposal_id": p.proposal_id, "agent": p.agent_id, "tool": p.tool_name, "arguments": p.arguments, "status": p.status.value,
                "risk": p.risk_level, "block_reason": p.block_reason, "human_decision": p.human_decision} for p in exp.proposals.values()]
    images = [{"image_id": r.image_id, "kind": r.kind, "label": r.label, "parameters": r.instrument_parameters, "stage_um": r.stage_um,
               "parent": r.parent_image_id, "algorithm": r.algorithm, "metrics": {k: round(v, 4) if isinstance(v, float) else v for k, v in r.metrics.items()}}
              for r in exp.store.records.values()]
    m = run_metrics(exp)
    md = [f"# Experiment report: {exp.name}", f"**Objective:** {exp.objective}", f"**Status:** {exp.status} | **Mode:** {exp.mode.value} | simulated instrument",
          "", "> Simulated microscope: effects are simplified models. Findings are measurements on simulated data and are not diagnostic claims.", ""]
    order = [("confirmed_finding", "Confirmed findings (measured in >= 2 independent acquisitions)"), ("measurement", "Measurements"),
             ("observation", "Observations"), ("prediction", "Predictions (not observed)"), ("hypothesis", "Hypotheses (unverified)")]
    for k, title in order:
        if k in groups:
            md.append(f"## {title}")
            for c in groups[k]:
                ev = ", ".join(f"{e['evidence_id']} ({e['image']})" for e in c["evidence"]) or "none"
                md.append(f"- {c['text']} _[{c['claim_id']}; evidence: {ev}; uncertainty: {c['uncertainty']}]_" + (f" **FLAG: {c['flagged']}**" if c["flagged"] else ""))
            md.append("")
    md.append("## Actions")
    for a in actions:
        md.append(f"- {a['proposal_id']} {a['agent']} {a['tool']}({a['arguments']}) -> **{a['status']}**" + (f" — {a['block_reason']}" if a["block_reason"] else ""))
    md += ["", "## Plan revisions"] + [f"- v{c['version']}: {c['summary']}" for c in exp.plan.change_log]
    md += ["", "## Resource use", f"- Dose used {m['resources']['dose_used']:.2f} of {m['resources']['dose_total']:.0f} %*s; acquisition time {m['acquisitions']['total_acquisition_time_s']:.2f} s"]
    return {"experiment_id": exp.id, "generated": time.time(), "objective": exp.objective, "status": exp.status,
            "claims_by_type": groups, "actions": actions, "images": images, "plan_change_log": exp.plan.change_log,
            "metrics": m, "markdown": "\n".join(md),
            "limitations": ["Simulated instrument with simplified, not physically validated, effects.",
                            "Unusual-morphology candidates are statistical outliers within one sample, not diagnoses."]}
