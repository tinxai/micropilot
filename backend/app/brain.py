"""LLM decision layer. The LLM *chooses* (tool + arguments + rationale); it never executes and never overrides safety.
Every choice is returned to the caller, which turns it into an ActionProposal that still passes the deterministic gateway.
All calls fall back to deterministic behaviour when the LLM is disabled or returns something invalid."""
from __future__ import annotations

import json
from typing import Any

from . import llm

SYS = ("You are the {agent} agent in MicroPilot, a human-supervised microscopy system (simulated instrument). "
       "You choose ONE next action to achieve the goal. Rules: use only tools listed in OPTIONS; arguments must be numbers within sensible ranges; "
       "cite only measurements present in CONTEXT (never invent numbers and do NOT do your own dose arithmetic: the safety gateway computes doses; dose unit = illumination percent x exposure seconds); the rationale is <= 2 sentences; expected_effect is a PREDICTION, not a result. "
       "A separate deterministic safety gateway and the human researcher review your proposal, so propose what you genuinely believe is best. "
       'Return JSON: {{"tool": str, "arguments": object, "rationale": str, "expected_effect": str}}.')


async def decide(exp, agent: str, goal: str, context: dict, options: dict[str, dict[str, list]]) -> dict | None:
    if not llm.enabled():
        return None
    payload = {"goal": goal, "context": context, "OPTIONS": options}
    r = await llm.chat_json(SYS.format(agent=agent), json.dumps(payload, default=str), timeout=45)
    if not r or r.get("tool") not in options:
        return None
    spec = options[r["tool"]]
    args = r.get("arguments") or {}
    try:
        clean = {k: float(args[k]) for k in spec}
    except Exception:  # noqa: BLE001
        return None
    out = {"tool": r["tool"], "arguments": clean, "rationale": str(r.get("rationale", ""))[:400],
           "expected_effect": str(r.get("expected_effect", ""))[:300]}
    exp.emit(agent, "llm_reasoning", f"{out['tool']}({clean}) — {out['rationale']}", "info",
             details={"llm": True, "model": __import__("app.config", fromlist=["x"]).LLM_MODEL, "goal": goal, "context": context, "options": options, "response": out})
    return out


PLAN_SYS = ("You are the Planner agent of MicroPilot (simulated microscope). Turn the researcher's request into a plan using ONLY these step actions: "
            "read_state; acquire{key,label}; assess_quality{key}; focus_scan; apply_focus; compare{a,b}; report. "
            "Rules: first step read_state; acquire keys must be unique short ids; assess_quality/compare reference keys that were acquired EARLIER; "
            "apply_focus only right after focus_scan; always end with report; 3-9 steps. If the request cannot be done with these actions or is only a question, "
            'return {{"kind":"question"}}. Otherwise return {{"kind":"plan","objective":str,"success_criteria":[str],"steps":[{{"action":str,"args":object,"objective":str,"expected_observation":str}}]}}. '
            "The four ready-made scenarios (blur, investigate, clearest, sweep) are handled elsewhere; this is for other requests.")
VOCAB = {"read_state", "acquire", "assess_quality", "focus_scan", "apply_focus", "compare", "report"}


async def plan_freeform(text: str) -> dict | None:
    if not llm.enabled():
        return None
    r = await llm.chat_json(PLAN_SYS, text, timeout=45)
    if not r or r.get("kind") != "plan":
        return None
    steps = r.get("steps") or []
    seen_keys, ok = set(), len(steps) >= 2 and steps[0].get("action") == "read_state" and steps[-1].get("action") == "report"
    scanned = False
    for s in steps:
        a, args = s.get("action"), s.get("args") or {}
        if a not in VOCAB:
            ok = False
        elif a == "acquire":
            k = str(args.get("key", ""))
            ok = ok and bool(k) and k not in seen_keys
            seen_keys.add(k)
        elif a == "assess_quality":
            ok = ok and args.get("key") in seen_keys
        elif a == "compare":
            ok = ok and args.get("a") in seen_keys and args.get("b") in seen_keys and args.get("a") != args.get("b")
        elif a == "focus_scan":
            scanned = True
        elif a == "apply_focus":
            ok = ok and scanned
    return r if ok else None


async def safety_review(exp, proposal, checks_summary: list[str], facts: dict | None = None) -> dict | None:
    """Semantic reviewer: advisory only (can add concerns or request human approval; can never unblock)."""
    if not llm.enabled():
        return None
    ev = [{"id": e, "label": exp.evidence[e].label, "measurement": exp.evidence[e].measurement if not isinstance(exp.evidence[e].measurement, dict) else "structured",
           "unit": exp.evidence[e].unit} for e in proposal.evidence_ids if e in exp.evidence]
    sysm = ("You are the Safety & Verification agent for a simulated microscope. Review ONE proposed action for scientific or sample-safety concerns the "
            "deterministic checks might miss (unsupported reasoning, evidence that contradicts the action, artifact risk, irreversible dose). Be concise and concrete; "
            'do not repeat the listed checks. Return JSON {"concerns":[str],"escalate":bool}; escalate=true only for a real unresolved concern.')
    r = await llm.chat_json(sysm, json.dumps({"proposal": {"agent": proposal.agent_id, "tool": proposal.tool_name, "arguments": proposal.arguments,
                                                           "purpose": proposal.purpose, "expected_effect": proposal.expected_effect},
                                              "evidence": ev, "deterministic_checks": checks_summary, "FACTS": facts or {}}, default=str), timeout=25)
    if not r:
        return None
    return {"concerns": [str(c)[:240] for c in (r.get("concerns") or [])][:3], "escalate": bool(r.get("escalate"))}
