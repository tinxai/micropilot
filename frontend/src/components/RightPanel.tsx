import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, CircleSlash, FileText, ShieldAlert, ShieldCheck, Sparkles, X, Pencil, Lightbulb } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, Progress, SectionTitle } from "@/components/ui/card";
import { AGENT, AgentIcon, AgentTag, ClaimRef, EvidenceChip, ImageChip, Pre, RiskBadge, statusVariant } from "@/components/common";
import { cn, doseUnit, fmt, timeStr } from "@/lib/utils";
import type { AgentEvent, Proposal } from "@/lib/types";

const ARGS: Record<string, string[]> = { set_exposure: ["milliseconds"], set_illumination: ["power"], set_focus: ["z"], set_objective: ["magnification"], set_gain: ["gain"], move_stage: ["x", "y"] };
const show = (v: any) => (Array.isArray(v) ? `(${v.map((x) => fmt(x, 0)).join(", ")})` : typeof v === "number" ? fmt(v, Math.abs(v) < 100 ? 1 : 0) : v == null ? "—" : String(v));

function AgentCards() {
  const agents = useStore((s) => s.agents);
  return (
    <div className="grid grid-cols-5 gap-1.5 px-3">
      {["planner", "controller", "analysis", "optimizer", "safety"].map((id) => {
        const a = agents[id] ?? { state: "idle", activity: "" }; const act = a.state !== "idle";
        return (
          <div key={id} title={`${AGENT[id].label}: ${a.activity || "idle"}`} className={cn("rounded-md border p-1.5 text-center", act ? "border-primary/50 bg-primary/5" : "border-border bg-black/20")}>
            <div className="relative mx-auto mb-1 grid h-7 w-7 place-items-center rounded-full bg-panel-2"><AgentIcon id={id} size={15} />{act && <span className={cn("pulse absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full", a.state === "waiting" ? "bg-warn" : "bg-primary")} />}</div>
            <div className="truncate text-[13px] font-semibold uppercase tracking-wide text-muted">{AGENT[id].label.split(" ")[0]}</div>
            <div className={cn("truncate text-[13px]", act ? "text-primary" : "text-muted/60")}>{act ? a.activity || a.state : "idle"}</div>
          </div>
        );
      })}
    </div>
  );
}

function BudgetBar({ p }: { p: Proposal }) {
  const b = useStore((s) => s.budget); const ins = useStore((s) => s.instrument);
  if (!b || !p.safety) return null;
  const tot = b.dose_total; const used = b.dose_used; const proj = p.safety.projected_dose;
  const pct = (x: number) => `${Math.min(100, (x / tot) * 100)}%`;
  const over = used + proj > tot - b.reserve;
  return (
    <div className="mt-2">
      <div className="mb-1 flex justify-between text-[14px] text-muted"><span>Safety budget (simulated)</span><span className="mono">{fmt(b.dose_remaining, 1)} / {fmt(tot, 0)} {doseUnit(ins)} left</span></div>
      <div className="relative h-3 overflow-hidden rounded bg-black/50">
        <div className="absolute inset-y-0 left-0 bg-muted/50" style={{ width: pct(used) }} title="already delivered (irreversible)" />
        {proj > 0 && <div className={cn("absolute inset-y-0", over ? "bg-bad/80" : "bg-warn/80")} style={{ left: pct(used), width: pct(Math.min(proj, tot - used)) }} title="projected by this proposal" />}
        <div className="absolute inset-y-0 border-l border-dashed border-ok" style={{ left: pct(tot - b.reserve) }} title="mandatory reserve" />
      </div>
      <div className="mt-1 flex gap-3 text-[13px] text-muted"><span><i className="mr-1 inline-block h-1.5 w-1.5 bg-muted/60" />used {fmt(used, 1)}</span><span><i className={cn("mr-1 inline-block h-1.5 w-1.5", over ? "bg-bad" : "bg-warn")} />projected {fmt(proj, 1)}</span><span><i className="mr-1 inline-block h-1.5 w-1.5 border-l border-dashed border-ok" />reserve {fmt(b.reserve, 1)}</span></div>
    </div>
  );
}

function SafetyView({ p }: { p: Proposal }) {
  const s = p.safety; if (!s) return null;
  const failed = s.checks.filter((c) => !c.passed);
  return (
    <div className="mt-2 rounded-md border border-border bg-black/20 p-2">
      <div className="mb-1 flex items-center gap-2 text-[13px] font-semibold">{s.hard_blocked ? <ShieldAlert size={14} className="text-bad" /> : <ShieldCheck size={14} className="text-ok" />}Safety assessment <Badge variant={s.verdict === "block" ? "bad" : s.verdict === "needs_approval" ? "warn" : "ok"}>{s.verdict.replace("_", " ")}</Badge><span className="ml-auto text-[14px] font-normal text-muted">deterministic gateway · state v{s.state_version}</span></div>
      <div className="max-h-40 space-y-0.5 overflow-auto">
        {s.checks.map((c, i) => (
          <div key={i} className={cn("flex items-start gap-1.5 rounded px-1 py-0.5 text-[14px]", !c.passed && "bg-bad/10")}>
            {c.passed ? <Check size={11} className="mt-0.5 shrink-0 text-ok" /> : <X size={11} className="mt-0.5 shrink-0 text-bad" />}
            <span className="mono shrink-0 text-muted">{c.rule_id}</span><span className={cn(!c.passed && "text-bad")}>{c.detail}</span>
          </div>
        ))}
      </div>
      {s.semantic_notes.length > 0 && <div className="mt-1.5 space-y-0.5 border-t border-border pt-1.5 text-[14px] text-muted">{s.semantic_notes.map((n, i) => <div key={i} className="flex gap-1"><Lightbulb size={10} className="mt-0.5 shrink-0 text-warn" />{n}</div>)}</div>}
      {failed.length > 0 && s.safer_alternatives.length > 0 && <div className="mt-1.5 border-t border-border pt-1.5 text-[14px]"><div className="font-semibold text-ok">Safer alternatives (safety agent)</div>{s.safer_alternatives.map((a, i) => <div key={i} className="text-muted">• {a}</div>)}</div>}
    </div>
  );
}

function Controls({ p }: { p: Proposal }) {
  const notify = useStore((s) => s.notify);
  const keys = ARGS[p.tool_name] ?? [];
  const [vals, setVals] = useState<Record<string, string>>({});
  useEffect(() => setVals(Object.fromEntries(keys.map((k) => [k, String(p.arguments[k] ?? "")]))), [p.proposal_id, p.arguments]);
  const act = async (action: string, args?: any) => { try { await api(`/api/proposals/${p.proposal_id}/decide`, { action, args }); } catch (e: any) { notify(e.message, "bad"); } };
  const blocked = p.status === "BLOCKED"; const waiting = p.status === "WAITING_FOR_APPROVAL";
  if (!blocked && !waiting) return null;
  const modify = () => act("modify", Object.fromEntries(keys.map((k) => [k, parseFloat(vals[k])])));
  return (
    <div className={cn("mt-2 rounded-md border p-2", blocked ? "border-bad/50 bg-bad/5" : "border-warn/50 bg-warn/5")}>
      {blocked ? <div className="mb-2 flex items-start gap-1.5 text-[13px] text-bad"><CircleSlash size={14} className="mt-0.5 shrink-0" /><div><b>Blocked before execution by a hard safety constraint.</b> Approval cannot override it; the instrument was not touched. Reject it, modify the parameters (re-validated as a new proposal), or ask for a safer alternative.</div></div>
        : <div className="mb-2 text-[13px] font-semibold text-warn">Waiting for researcher approval</div>}
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="success" disabled={blocked} title={blocked ? "Hard-blocked actions cannot be approved" : "Execute exactly this action"} onClick={() => act("approve")}><Check size={13} />Approve</Button>
        <Button size="sm" variant="destructive" onClick={() => act("reject")}><X size={13} />Reject</Button>
        {blocked && <Button size="sm" variant="secondary" onClick={() => act("request_alternative")}><Sparkles size={13} />Request safer alternative</Button>}
      </div>
      {keys.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[13px]"><Pencil size={11} className="text-muted" /><span className="text-muted">Modify:</span>
          {keys.map((k) => <label key={k} className="flex items-center gap-1 text-muted">{k}<input value={vals[k] ?? ""} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} className="mono h-6 w-16 rounded border border-border bg-black/40 px-1 text-foreground" /></label>)}
          <Button size="xs" variant="outline" onClick={modify}>Apply &amp; re-validate</Button></div>
      )}
    </div>
  );
}

export function ActionPreview({ p }: { p: Proposal }) {
  const [open, setOpen] = useState(true);
  return (
    <Card className={cn("mx-3 p-3", p.status === "BLOCKED" && "border-bad/60", p.status === "WAITING_FOR_APPROVAL" && "border-warn/60")}>
      <div className="flex items-center gap-2"><AgentTag id={p.agent_id} /><Badge variant={statusVariant(p.status)}>{p.status.replaceAll("_", " ")}</Badge><RiskBadge r={p.risk_level} /><span className="mono ml-auto text-[14px] text-muted">{p.proposal_id}</span></div>
      <div className="mt-2 text-[16px] font-semibold">{p.title}</div>
      <div className="mt-1 flex items-center gap-2 rounded bg-black/30 px-2 py-1.5">
        <div className="min-w-0"><div className="text-[13px] uppercase tracking-wider text-muted">Current · {p.parameter}</div><div className="mono text-[17px]">{show(p.current_value)}</div></div>
        <ChevronRight className="text-primary" size={18} />
        <div className="min-w-0"><div className="text-[13px] uppercase tracking-wider text-muted">Proposed</div><div className={cn("mono text-[17px]", p.status === "BLOCKED" ? "text-bad line-through" : "text-primary")}>{show(p.proposed_value)}</div></div>
      </div>
      <button className="mt-2 flex w-full cursor-pointer items-center gap-1 text-[14px] font-bold uppercase tracking-widest text-muted" onClick={() => setOpen(!open)}>{open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}Why · evidence · risk</button>
      {open && (
        <div className="mt-1.5 space-y-2 text-[13px]">
          <div><span className="text-muted">Purpose · </span>{p.purpose}</div>
          {p.evidence_ids.length > 0 ? <div className="flex flex-wrap items-center gap-1"><span className="text-muted">Evidence ·</span>{p.evidence_ids.map((e) => <EvidenceChip key={e} id={e} />)}</div> : <div className="text-warn">No supporting evidence cited.</div>}
          {p.expected_effect && <div className="rounded border border-violet/30 bg-violet/5 p-1.5"><Badge variant="violet" className="mr-1.5">prediction</Badge>{p.expected_effect.replace(/^Prediction( \(not observed\))?:\s*/, "")}</div>}
          {p.risks.length > 0 && <div><span className="text-bad">Risks · </span>{p.risks.join(" · ")}</div>}
          {(p.safety?.semantic_notes?.length ?? 0) > 0 && p.risks.length === 0 && <div><span className="text-bad">Risks · </span>{p.safety!.semantic_notes.join(" · ")}</div>}
          {p.alternatives.length > 0 && <div><span className="text-ok">Safer alternatives · </span>{p.alternatives.join(" · ")}</div>}
          <div className="text-muted">Human approval · <b className={p.requires_approval || p.status === "WAITING_FOR_APPROVAL" ? "text-warn" : "text-ok"}>{p.status === "BLOCKED" ? "n/a (blocked)" : p.requires_approval || p.status === "WAITING_FOR_APPROVAL" ? "required" : "not required (policy allows)"}</b>{p.revalidation_count > 0 && <> · re-validated ×{p.revalidation_count} (state changed)</>}</div>
        </div>
      )}
      <BudgetBar p={p} />
      <SafetyView p={p} />
      <Controls p={p} />
      {p.status === "COMPLETED" && p.result && <div className="mt-2 text-[14px] text-ok">Executed: {JSON.stringify(p.result).slice(0, 140)}</div>}
      {(p.status === "FAILED" || p.status === "CANCELLED" || p.status === "REJECTED") && <div className="mt-2 text-[14px] text-muted">{p.error ?? p.human_decision}</div>}
    </Card>
  );
}

function EvidenceDetail() {
  const { selectedEvidence, evidence, claims, proposals, ui } = useStore();
  const ev = selectedEvidence ? evidence[selectedEvidence] : null; if (!ev) return null;
  const linkedC = Object.values(claims).filter((c) => c.evidence_ids.includes(ev.evidence_id));
  const linkedP = Object.values(proposals).filter((p) => p.evidence_ids.includes(ev.evidence_id) || p.target_roi_evidence_id === ev.evidence_id);
  return (
    <Card className="mx-3 border-primary/40 p-3">
      <div className="flex items-center gap-2"><Badge variant="primary">{ev.kind}</Badge><span className="text-[14px] font-semibold">{ev.label}</span><button className="ml-auto cursor-pointer text-muted hover:text-foreground" onClick={() => ui({ selectedEvidence: null, highlightEvidence: [] })}><X size={13} /></button></div>
      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[14px]">
        <div><span className="text-muted">Measurement </span><b className="mono text-[14px] text-primary">{typeof ev.measurement === "object" && ev.measurement ? "structured" : fmt(ev.measurement, 3)} {ev.unit}</b></div>
        <div><span className="text-muted">Geometry </span><span className="mono">{ev.geometry_type}</span></div>
        <div><span className="text-muted">Image </span><ImageChip id={ev.data_id} /></div><div><span className="text-muted">Coord. system </span><span className="mono">{ev.coordinate_system}</span></div>
        <div className="col-span-2"><span className="text-muted">Acquired </span><span className="mono">{timeStr(ev.acquisition_timestamp)}</span> · <span className="text-muted">method </span>{ev.analysis_method}</div>
      </div>
      {typeof ev.measurement === "object" && ev.measurement && <Pre data={ev.measurement} max={500} />}
      {linkedC.length > 0 && <div className="mt-2 text-[14px]"><span className="text-muted">Supports claims · </span><span className="flex flex-wrap gap-1">{linkedC.map((c) => <ClaimRef key={c.claim_id} id={c.claim_id} />)}</span></div>}
      {linkedP.length > 0 && <div className="mt-1 text-[14px]"><span className="text-muted">Referenced by actions · </span>{linkedP.map((p) => <button key={p.proposal_id} onClick={() => ui({ selectedProposal: p.proposal_id, rightTab: "decision" })} className="mono mr-1 cursor-pointer rounded border border-border px-1 text-warn">{p.title}</button>)}</div>}
    </Card>
  );
}

function DecisionTab() {
  const { proposals, selectedProposal, events, ui } = useStore();
  const list = useMemo(() => Object.values(proposals).sort((a, b) => a.timestamp - b.timestamp), [proposals]);
  const pending = [...list].reverse().find((p) => ["WAITING_FOR_APPROVAL", "BLOCKED"].includes(p.status));
  const current = (selectedProposal && proposals[selectedProposal]) || pending || list[list.length - 1];
  const obs = events.filter((e) => ["quality_assessed", "comparison", "candidates_ranked", "verification", "roi_located", "focus_curve", "sweep_analyzed", "recommendation", "segmentation", "image_acquired"].includes(e.event_type)).slice(-5).reverse();
  return (
    <div className="space-y-3 pb-4">
      <div><SectionTitle>Active agents</SectionTitle><AgentCards /></div>
      <div>
        <SectionTitle right={list.length > 1 && <select className="max-w-36 rounded border border-border bg-panel-2 px-1 text-[14px] normal-case" value={current?.proposal_id ?? ""} onChange={(e) => ui({ selectedProposal: e.target.value })}>{list.map((p) => <option key={p.proposal_id} value={p.proposal_id}>{p.title} · {p.status.slice(0, 5)}</option>)}</select>}>Current decision &amp; proposed action</SectionTitle>
        {current ? <ActionPreview p={current} /> : <div className="mx-3 rounded border border-dashed border-border p-4 text-center text-[13px] text-muted">No proposals yet. Start a demo scenario or ask the agents a question.</div>}
      </div>
      <EvidenceDetail />
      <div>
        <SectionTitle>Latest observations</SectionTitle>
        <div className="space-y-1.5 px-3">
          {obs.length === 0 && <div className="text-[13px] text-muted">Nothing observed yet.</div>}
          {obs.map((e) => <div key={e.event_id} className="rounded border border-border bg-black/20 p-2 text-[13px]"><div className="mb-0.5 flex items-center gap-1.5"><AgentTag id={e.agent_id} /><span className="mono ml-auto text-[13px] text-muted">{timeStr(e.timestamp)}</span></div>{e.summary}{e.evidence_ids.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{e.evidence_ids.slice(0, 4).map((id) => <EvidenceChip key={id} id={id} />)}</div>}</div>)}
        </div>
      </div>
    </div>
  );
}

function EventRow({ e, i }: { e: AgentEvent; i: number }) {
  const [open, setOpen] = useState(false);
  const { proposals, feedback, selectEvidence, ui } = useStore();
  const p = e.proposal_id ? proposals[e.proposal_id] : null;
  const d = e.details ?? {};
  const fb = feedback.filter((f) => f.proposal_id && f.proposal_id === e.proposal_id);
  const inputs: string[] = d.input_data ?? [];
  const tc = d.tool_call ?? (p ? { tool: p.tool_name, arguments: p.arguments } : null);
  const click = () => { setOpen(!open); if (e.evidence_ids[0]) selectEvidence(e.evidence_ids[0]); if (e.proposal_id) ui({ selectedProposal: e.proposal_id }); };
  const dot = { success: "bg-ok", warning: "bg-warn", blocked: "bg-bad", error: "bg-bad", waiting: "bg-warn", running: "bg-primary", info: "bg-info" }[e.status] ?? "bg-muted";
  return (
    <div className="relative pl-6">
      <span className={cn("absolute left-[7px] top-3 h-2.5 w-2.5 rounded-full ring-4 ring-panel", dot)} /><span className="absolute bottom-0 left-[11px] top-5 w-px bg-border" />
      <button onClick={click} className="flex w-full cursor-pointer items-start gap-2 rounded px-1.5 py-1.5 text-left hover:bg-panel-2">
        <span className="mono mt-0.5 w-5 shrink-0 text-[13px] text-muted">{i + 1}</span>
        <div className="min-w-0 flex-1"><div className="flex items-center gap-1.5"><AgentTag id={e.agent_id} /><span className="mono text-[13px] text-muted">{e.event_type}</span>{d.llm && <Badge variant="violet">LLM</Badge>}<span className="mono ml-auto text-[13px] text-muted">{timeStr(e.timestamp)}</span></div><div className="mt-0.5 text-[13px] leading-snug">{e.summary}</div></div>
        {open ? <ChevronDown size={13} className="mt-1 text-muted" /> : <ChevronRight size={13} className="mt-1 text-muted" />}
      </button>
      {open && (
        <div className="mb-2 ml-7 space-y-2 rounded-md border border-border bg-black/20 p-2 text-[14px]">
          {inputs.length > 0 && <div><b className="text-muted">INPUT DATA </b>{inputs.map((id) => <ImageChip key={id} id={id} />)}</div>}
          {e.evidence_ids.length > 0 && <div><b className="text-muted">SCIENTIFIC EVIDENCE </b><span className="inline-flex flex-wrap gap-1">{e.evidence_ids.map((id) => <EvidenceChip key={id} id={id} />)}</span></div>}
          {e.claim_ids.length > 0 && <div><b className="text-muted">CLAIMS </b>{e.claim_ids.map((id) => <ClaimRef key={id} id={id} />)}</div>}
          {tc && <div><b className="text-muted">TOOL CALL </b><span className="mono text-primary">{tc.tool}</span><Pre data={tc.parameters ?? tc.arguments ?? {}} max={500} /></div>}
          {(d.tool_result ?? p?.result) && <div><b className="text-muted">TOOL RESULT</b><Pre data={d.tool_result ?? p?.result} /></div>}
          {(d.safety || p?.safety) && <div><b className="text-muted">SAFETY DECISION </b><Badge variant={(d.safety ?? p?.safety).verdict === "block" ? "bad" : (d.safety ?? p?.safety).verdict === "allow" ? "ok" : "warn"}>{(d.safety ?? p?.safety).verdict}</Badge> <span className="text-muted">risk {(d.safety ?? p?.safety).risk_level}</span>{((d.safety ?? p?.safety).checks as any[]).filter((c) => !c.passed).map((c, i) => <div key={i} className="text-bad">✗ [{c.rule_id}] {c.detail}</div>)}</div>}
          {(e.agent_id === "human" || fb.length > 0 || p?.human_decision) && <div><b className="text-muted">HUMAN INTERVENTION </b>{p?.human_decision && <Badge variant="info">{p.human_decision}</Badge>}{fb.map((f) => <div key={f.id}>{timeStr(f.timestamp)} · {f.text}</div>)}</div>}
          {(e.artifact_ids.length > 0 || d.output_artifacts) && <div><b className="text-muted">OUTPUT ARTIFACTS </b>{[...(e.artifact_ids ?? []), ...(d.output_artifacts ?? [])].filter((v, i, a) => a.indexOf(v) === i).map((a: string) => <span key={a} className="mono mr-1 rounded border border-border px-1 text-ok">{a}</span>)}</div>}
          {d.plan_version && <div><b className="text-muted">PLAN </b>version {d.plan_version}, changed: {(d.changed ?? []).join(", ")}</div>}
          {d.llm && <div><b className="text-muted">LLM DECISION </b><span className="text-violet">{d.model}</span><Pre data={d.response} max={700} /></div>}
          {!tc && !d.tool_result && !d.safety && !d.llm && Object.keys(d).length > 0 && <Pre data={d} max={900} />}
        </div>
      )}
    </div>
  );
}

function TimelineTab() {
  const events = useStore((s) => s.events); const ref = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState("all");
  const list = events.filter((e) => !["step_started"].includes(e.event_type)).filter((e) => filter === "all" || e.agent_id === filter);
  useEffect(() => { ref.current?.scrollTo({ top: ref.current.scrollHeight }); }, [events.length]);
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap gap-1 border-b border-border px-3 py-1.5">{["all", "planner", "controller", "analysis", "optimizer", "safety", "human"].map((a) => <button key={a} onClick={() => setFilter(a)} className={cn("cursor-pointer rounded px-1.5 py-0.5 text-[14px] uppercase", filter === a ? "bg-primary/15 text-primary" : "text-muted hover:text-foreground")}>{a}</button>)}</div>
      <div ref={ref} className="min-h-0 flex-1 overflow-auto px-2 py-2">{list.length === 0 && <div className="p-4 text-center text-[13px] text-muted">No activity yet.</div>}{list.map((e, i) => <EventRow key={e.event_id} e={e} i={i} />)}</div>
    </div>
  );
}

const CT: Record<string, { label: string; v: any }> = { confirmed_finding: { label: "Confirmed finding", v: "ok" }, measurement: { label: "Measurement", v: "info" }, observation: { label: "Observation", v: "default" }, prediction: { label: "Prediction", v: "violet" }, hypothesis: { label: "Hypothesis", v: "warn" } };
function ClaimsTab() {
  const { claims, highlightEvidence } = useStore(); const sel = useStore((s) => s.selectClaim);
  const list = Object.values(claims).sort((a, b) => ["confirmed_finding", "measurement", "observation", "prediction", "hypothesis"].indexOf(a.epistemic_type) - ["confirmed_finding", "measurement", "observation", "prediction", "hypothesis"].indexOf(b.epistemic_type));
  return (
    <div className="space-y-2 p-3">
      <div className="rounded border border-border bg-black/20 p-2 text-[14px] text-muted">Every claim links to its evidence. Click a claim to highlight the supporting regions and images. Unsupported claims are automatically downgraded to hypotheses.</div>
      {list.length === 0 && <div className="p-4 text-center text-[13px] text-muted">No claims yet.</div>}
      {list.map((c) => {
        const on = c.evidence_ids.length > 0 && c.evidence_ids.every((e) => highlightEvidence.includes(e));
        return (
          <Card key={c.claim_id} className={cn("cursor-pointer p-2.5 hover:border-primary/50", on && "border-primary")}>
            <div onClick={() => sel(c.claim_id)}>
              <div className="mb-1 flex items-center gap-1.5"><Badge variant={CT[c.epistemic_type].v}>{CT[c.epistemic_type].label}</Badge><AgentTag id={c.agent_id} />{c.flagged && <Badge variant="bad" title={c.flagged}>flagged</Badge>}<span className="mono ml-auto text-[13px] text-muted">{c.claim_id}</span></div>
              <div className="text-[13px] leading-snug">{c.text}</div>
              <div className="mt-1 text-[14px] text-muted">Uncertainty · {c.uncertainty}</div>
              {c.flagged && <div className="mt-0.5 text-[14px] text-bad">{c.flagged}</div>}
              <div className="mt-1.5 flex flex-wrap gap-1">{c.evidence_ids.length ? c.evidence_ids.map((e) => <EvidenceChip key={e} id={e} />) : <span className="text-[14px] text-warn">no evidence — not a finding</span>}</div>
            </div>
          </Card>
        );
      })}
    </div>
  );
}

export function RightPanel() {
  const tab = useStore((s) => s.rightTab); const ui = useStore((s) => s.ui);
  const n = useStore((s) => Object.keys(s.claims).length);
  const pending = useStore((s) => Object.values(s.proposals).filter((p) => p.status === "WAITING_FOR_APPROVAL").length);
  return (
    <Tabs value={tab} onValueChange={(v) => ui({ rightTab: v })} className="flex h-full min-h-0 flex-col bg-panel">
      <TabsList><TabsTrigger value="decision">Decision{pending > 0 && <span className="ml-1 rounded-full bg-warn px-1.5 text-[13px] text-black">{pending}</span>}</TabsTrigger><TabsTrigger value="timeline">Timeline</TabsTrigger><TabsTrigger value="claims">Claims · {n}</TabsTrigger></TabsList>
      <TabsContent value="decision"><DecisionTab /></TabsContent>
      <TabsContent value="timeline" className="overflow-hidden"><TimelineTab /></TabsContent>
      <TabsContent value="claims"><ClaimsTab /></TabsContent>
    </Tabs>
  );
}
