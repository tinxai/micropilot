# Architecture

```
React UI ──REST/WebSocket──▶ FastAPI ──▶ Platform ─▶ Experiment (shared state, versioned) ◀── Orchestrator (plan-driven runner)
                                              │            │  plan · proposals · evidence · claims · images · budget · feedback
                                              │            ▼
                                              │     CommandExecutor ─▶ Safety gateway (deterministic) ─▶ [human approval] ─▶ adapter lock ─▶ MicroscopeAdapter
                                              ▼
                                       Hub (sequenced events) · SQLite (docs + hash-chained audit) · ArtifactStore (immutable raw arrays)
```

## Agents and collaboration
Agents never converse with each other. They publish structured **events, evidence, claims and proposals** into the shared
`Experiment`; the `Orchestrator` advances a **plan** (list of `PlanStep`s with objective, action, expected observation,
dependencies, risk, status). This avoids agent-to-agent loops. Analysis/planning run asynchronously; **all instrument-changing
commands are serialised by one lock** in the executor.

| Agent | Where | Role |
|---|---|---|
| Planner | `agents/planner.py` | plan templates, success criteria, re-planning after blocks and researcher interventions |
| Instrument Control | `orchestrator.propose`, `executor.py` | proposes/acquires; *never* touches hardware directly |
| Data Analysis | `analysis/ops.py` via `tools/registry.py` | quality, blur, noise, segmentation, measurements, outliers, comparisons |
| Optimization | `agents/scenarios.py` | focus scan, illumination/exposure strategies, one-factor sweeps |
| Safety & Verification | `safety.py` (hard) + `agents/safety_agent.py` (semantic) | see below |

## Safety model
1. **Deterministic gateway** (`safety.py`, pure functions): capability support, stage/focus/exposure/illumination/gain/objective
   ranges, focus step, invalid combinations, per-action dose cap, **projected plan dose with mandatory reserve**, predicted acquisition
   duration, busy instrument, agent-vs-agent conflicts, researcher constraints. Hard failures ⇒ `BLOCKED`.
2. **Semantic Safety Agent** can add notes or *escalate* to human approval (e.g. no evidence cited, signal increase despite saturation).
   `safety.combine()` guarantees it can never relax a hard block (tested). An LLM, if enabled, cannot reach this layer either.
3. **Execution modes** decide approval only for *permitted* actions: manual (all), supervised (medium/high risk), simulation (none).
4. **Lifecycle**: `PROPOSED → VALIDATING → WAITING_FOR_APPROVAL → EXECUTING → COMPLETED` (+ `REJECTED, BLOCKED, FAILED, CANCELLED`).
5. **Stale state**: each proposal carries `instrument_state_version`; if the instrument changed before execution it is re-validated,
   its preview refreshed, and approval is re-requested if the before→after change differs.
6. **Pause** blocks new command starts; **Stop** cancels pending proposals and calls `stop_acquisition()` (the virtual adapter declares
   `supports_abort`; adapters that don't are reported honestly). A watchdog fails commands exceeding the acquisition timeout.
7. **Audit**: append-only SQLite table (UPDATE/DELETE rejected by triggers) with SHA-256 hash chaining; verified at `/api/audit`.
Dose is irreversible; the UI never presents physical sample changes as undoable.

## Interpretability
* **Evidence** (`ScientificEvidence`): image id, coordinate system (`image_px` / `stage_um`), acquisition timestamp, geometry
  (bbox, mask, contour, point, arrow, ROI, heatmap, trajectory, line), measurement + unit + method + artifact ref. The viewer renders
  these as SVG in image-pixel space; the minimap renders stage-space evidence.
* **Claims** carry an epistemic type (observation / hypothesis / prediction / measurement / confirmed finding), evidence ids and either a
  measured uncertainty or an explicit *qualitative* label — no invented confidence percentages. `Experiment.add_claim` downgrades
  unsupported claims to hypotheses and refuses "confirmed" without evidence from ≥2 acquisitions.
* **Action preview** (`ActionPreview`): agent, current→proposed, purpose, evidence chips, *prediction* (labelled), risks, alternatives,
  approval requirement, budget bar, per-rule safety checks.
* **Timeline** events are expandable: inputs, evidence, tool call/params/result, safety decision, human intervention, artifacts.
* **Plan** is a live workflow with all eight statuses; plan revisions are highlighted with a concise reason.

## Data integrity
Raw arrays are write-once, hashed, set read-only, and re-verifiable (`/api/images/{id}/verify`). Processed images are new records with
`parent_image_id`, `algorithm`, `algorithm_params`, `artifact_id`.

## Tools / MCP
`tools/registry.py` is the single source of truth. `python -m app.mcp_server` exposes the same functions via FastMCP (stdio, or
`--http`). Instrument tools create proposals that pass the identical gateway. Only implemented tools are exposed.

## State survival
The server owns all experiment state. A WebSocket connect subscribes first, then sends a full snapshot (seq-stamped); live messages
with lower seq are ignored. Closing the browser does not affect a running experiment.
