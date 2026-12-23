export type Json = any;
export interface SafetyCheck { rule_id: string; name: string; passed: boolean; severity: "hard" | "advisory"; detail: string; measured?: any; limit?: any }
export interface Safety {
  verdict: "allow" | "needs_approval" | "block"; risk_level: "low" | "medium" | "high"; hard_blocked: boolean; human_required: boolean;
  checks: SafetyCheck[]; semantic_notes: string[]; safer_alternatives: string[]; safer_alternative_args: any[]; state_version: number;
  remaining_budget: number; projected_dose: number;
}
export interface Proposal {
  proposal_id: string; experiment_id: string; agent_id: string; tool_name: string; arguments: Record<string, any>; purpose: string;
  evidence_ids: string[]; expected_effect: string; risk_level: "low" | "medium" | "high"; alternatives: string[]; requires_approval: boolean;
  instrument_state_version: number; status: string; timestamp: number; title: string; parameter: string; current_value: any; proposed_value: any;
  risks: string[]; safety: Safety | null; human_decision: string | null; approved: boolean; revalidation_count: number; result: any; error: string | null;
  target_roi_evidence_id: string | null; step_id: string | null; block_reason: string | null; updated_at: number;
}
export interface Evidence {
  evidence_id: string; data_id: string; data_type: string; acquisition_timestamp: number; instrument_parameters: Record<string, any>;
  geometry_type: "bbox" | "mask" | "point" | "contour" | "arrow" | "roi" | "heatmap" | "trajectory" | "line" | "peak" | "band" | "none"; coordinates: any;
  coordinate_system: "image_px" | "stage_um" | "sample_px" | "freq_ghz"; measurement: any; unit: string | null; analysis_method: string; artifact_reference: string | null;
  label: string; kind: string; agent_id: string; style: string;
}
export interface Claim { claim_id: string; text: string; epistemic_type: "observation" | "hypothesis" | "prediction" | "measurement" | "confirmed_finding"; evidence_ids: string[]; uncertainty: string | null; agent_id: string; flagged: string | null; timestamp: number }
export interface AgentEvent { event_id: string; agent_id: string; event_type: string; status: string; summary: string; evidence_ids: string[]; proposal_id: string | null; timestamp: number; step_id: string | null; details: Record<string, any>; artifact_ids: string[]; claim_ids: string[]; seq: number }
export interface PlanStep { step_id: string; objective: string; required_action: string; action: string; agent_id: string; expected_observation: string; dependencies: string[]; risk_level: string; status: string; result_summary: string; changed: string | null; modified_by_researcher: boolean }
export interface Plan { version: number; objective: string; success_criteria: string[]; steps: PlanStep[]; change_log: { version: number; summary: string; changed_step_ids: string[] }[] }
export interface ImageRec { data_type?: string; image_id: string; kind: "raw" | "processed"; timestamp: number; instrument_parameters: Record<string, any>; stage_um: number[]; fov_um: number[]; pixel_size_um: number; shape: number[]; parent_image_id: string | null; algorithm: string | null; algorithm_params: Record<string, any>; artifact_id: string; sha256: string; series: string | null; label: string; metrics: Record<string, any>; channel: string }
export interface Instrument { laser_mw?: number; mw_dbm?: number; f_start_ghz?: number; f_stop_ghz?: number; n_points?: number; dwell_ms?: number; n_avg?: number; acq_time_s?: number; count_rate_mcps?: number; detector_max_mcps?: number; acq_energy_mj?: number; modality?: string; beam_kv?: number; beam_current_pa?: number; dwell_us?: number; magnification?: number; stig_x?: number; stig_y?: number; frame_time_s?: number; frame_dose?: number; pixel_size_nm?: number; dose_unit?: string; beam_sensitive?: boolean; stage_x_um: number; stage_y_um: number; focus_um: number; objective: number; exposure_ms: number; illumination_pct: number; gain: number; fov_um: number; pixel_size_um: number; status: string; dose_used: number; dose_total: number; dose_remaining: number; sample_condition: { label: string; local_fluorescence_remaining: number; dose_fraction_of_budget: number; note: string }; n_acquisitions: number; state_version: number; sample_extent_um: number; channel: string; adapter: string; simulated: boolean }
export interface Budget { dose_total: number; dose_used: number; dose_remaining: number; unit: string; reserve: number; planned_captures_remaining: number }
export interface ChatMsg { id: string; role: "user" | "assistant"; text: string; ts: number; refs: { type: string; id: string }[] }
export interface Chart { chart_id: string; title: string; traces: any[]; x_title: string; y_title: string; evidence_ids: string[] }
export interface Meta { experiment_id: string; name: string; objective: string; scenario: string; mode: string; status: string; created: number; constraints: Record<string, any>; stats: Record<string, any> }
export interface AuditRow { seq: number; ts: number; kind: string; proposal_id: string | null; payload: any; hash: string; prev_hash?: string }
