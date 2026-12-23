"""Validated data contracts shared by agents, gateway, API and frontend."""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class ExecutionMode(str, Enum):
    MANUAL = "manual_approval"
    SUPERVISED = "supervised_autonomy"
    SIMULATION = "simulation_autonomy"


class ActionStatus(str, Enum):
    PROPOSED = "PROPOSED"
    VALIDATING = "VALIDATING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    EXECUTING = "EXECUTING"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL = {ActionStatus.COMPLETED, ActionStatus.REJECTED, ActionStatus.BLOCKED,
            ActionStatus.FAILED, ActionStatus.CANCELLED}

RiskLevel = Literal["low", "medium", "high"]
AgentId = Literal["orchestrator", "planner", "controller", "analysis", "optimizer", "safety", "human", "system"]


class SafetyCheck(BaseModel):
    rule_id: str
    name: str
    passed: bool
    severity: Literal["hard", "advisory"] = "hard"
    detail: str
    measured: Optional[float | str] = None
    limit: Optional[float | str] = None


class SafetyAssessment(BaseModel):
    verdict: Literal["allow", "needs_approval", "block"]
    risk_level: RiskLevel
    hard_blocked: bool
    human_required: bool
    checks: list[SafetyCheck]
    semantic_notes: list[str] = []          # advisory reasoning from the Safety Agent (never overrides hard checks)
    safer_alternatives: list[str] = []
    safer_alternative_args: list[dict[str, Any]] = []   # machine-usable alternatives (tool, arguments)
    state_version: int
    remaining_budget: float
    projected_dose: float = 0.0
    timestamp: float = Field(default_factory=now)


class ActionProposal(BaseModel):
    proposal_id: str = Field(default_factory=lambda: new_id("ACT"))
    experiment_id: str
    agent_id: str
    tool_name: str
    arguments: dict[str, Any] = {}
    purpose: str = ""
    evidence_ids: list[str] = []
    expected_effect: str = ""                # a PREDICTION, never an observed result
    risk_level: RiskLevel = "low"
    alternatives: list[str] = []
    requires_approval: bool = False
    instrument_state_version: int = 0
    status: ActionStatus = ActionStatus.PROPOSED
    timestamp: float = Field(default_factory=now)
    # --- extras for action preview ---
    title: str = ""
    parameter: str = ""
    current_value: Any = None
    proposed_value: Any = None
    risks: list[str] = []
    safety: Optional[SafetyAssessment] = None
    human_decision: Optional[str] = None
    approved: bool = False
    revalidation_count: int = 0
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    target_roi_evidence_id: Optional[str] = None
    step_id: Optional[str] = None
    updated_at: float = Field(default_factory=now)
    block_reason: Optional[str] = None


class ScientificEvidence(BaseModel):
    evidence_id: str
    data_id: str                              # image id (or other data id) this evidence refers to
    data_type: str = "image"
    acquisition_timestamp: float
    instrument_parameters: dict[str, Any] = {}
    geometry_type: Literal["bbox", "mask", "point", "contour", "arrow", "roi", "heatmap",
                           "trajectory", "line", "peak", "band", "none"] = "none"
    coordinates: dict[str, Any] = {}
    coordinate_system: Literal["image_px", "stage_um", "sample_px", "freq_ghz"] = "image_px"
    measurement: Optional[float | str | dict[str, Any]] = None
    unit: Optional[str] = None
    analysis_method: str = ""
    artifact_reference: Optional[str] = None
    # --- extras ---
    label: str = ""
    kind: Literal["measurement", "observation", "region", "prediction"] = "measurement"
    experiment_id: str = ""
    agent_id: str = "analysis"
    style: str = "default"                    # hint for overlay colour: warn / ok / target / info


class Claim(BaseModel):
    claim_id: str
    text: str
    epistemic_type: Literal["observation", "hypothesis", "prediction", "measurement", "confirmed_finding"]
    evidence_ids: list[str] = []
    uncertainty: Optional[str] = None         # measured uncertainty or an explicitly *qualitative* label
    agent_id: str = "analysis"
    flagged: Optional[str] = None             # set by Safety/Verification when unsupported/downgraded
    timestamp: float = Field(default_factory=now)
    experiment_id: str = ""


class AgentEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("EVT"))
    experiment_id: str
    agent_id: str
    event_type: str
    status: str = "info"                      # info | running | success | warning | blocked | error | waiting
    summary: str
    evidence_ids: list[str] = []
    proposal_id: Optional[str] = None
    timestamp: float = Field(default_factory=now)
    # --- extras for expandable timeline ---
    step_id: Optional[str] = None
    details: dict[str, Any] = {}              # input data, tool call, params, result, safety, human, outputs
    artifact_ids: list[str] = []
    claim_ids: list[str] = []
    seq: int = 0


PlanStatus = Literal["pending", "running", "completed", "waiting_approval", "blocked", "failed",
                     "modified", "skipped"]


class PlanStep(BaseModel):
    step_id: str
    objective: str
    required_action: str
    action: str                               # handler key understood by the orchestrator
    args: dict[str, Any] = {}
    agent_id: str = "controller"
    expected_observation: str = ""
    dependencies: list[str] = []
    risk_level: RiskLevel = "low"
    status: PlanStatus = "pending"
    result_summary: str = ""
    changed: Optional[str] = None             # human readable description of last change to this step
    modified_by_researcher: bool = False


class Plan(BaseModel):
    version: int = 1
    objective: str = ""
    success_criteria: list[str] = []
    steps: list[PlanStep] = []
    change_log: list[dict[str, Any]] = []


class ImageRecord(BaseModel):
    image_id: str
    kind: Literal["raw", "processed"] = "raw"
    timestamp: float
    experiment_id: str = ""
    instrument_parameters: dict[str, Any] = {}
    stage_um: list[float] = [0, 0]
    fov_um: list[float] = [0, 0]
    pixel_size_um: float = 1.0
    shape: list[int] = [0, 0]
    parent_image_id: Optional[str] = None
    algorithm: Optional[str] = None
    algorithm_params: dict[str, Any] = {}
    artifact_id: str = ""
    sha256: str = ""
    series: Optional[str] = None
    label: str = ""
    metrics: dict[str, Any] = {}
    channel: str = "Ch1 (simulated fluorescence)"
    data_type: str = "image"                  # "image" | "spectrum" (spectra are stored as a (3, N) array: x, y, sigma)
