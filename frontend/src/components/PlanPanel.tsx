import { useEffect, useState } from "react";
import { Ban, CheckCircle2, CircleDashed, Clock, Loader2, PencilLine, SkipForward, XCircle, Play } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SectionTitle } from "@/components/ui/card";
import { AgentTag } from "@/components/common";
import { cn } from "@/lib/utils";

const ST: Record<string, { icon: any; cls: string; label: string }> = {
  pending: { icon: CircleDashed, cls: "text-muted", label: "Pending" }, running: { icon: Loader2, cls: "text-primary animate-spin", label: "Running" },
  completed: { icon: CheckCircle2, cls: "text-ok", label: "Completed" }, waiting_approval: { icon: Clock, cls: "text-warn", label: "Waiting for approval" },
  blocked: { icon: Ban, cls: "text-bad", label: "Blocked" }, failed: { icon: XCircle, cls: "text-bad", label: "Failed" },
  modified: { icon: PencilLine, cls: "text-warn", label: "Modified by researcher" }, skipped: { icon: SkipForward, cls: "text-muted", label: "Skipped" },
};
export const DEMOS = [
  { id: "blur", title: "A · Why is this blurry?", sub: "Measure → Z-scan → refocus → compare", q: "Why does this image look blurry, and how can we improve it?" },
  { id: "investigate", title: "B · Scan & investigate", sub: "Segment, rank outliers, verify at 40×", q: "Scan this sample, identify unusual cellular structures, and investigate suspicious regions." },
  { id: "clearest", title: "C · Clearest image (safety)", sub: "Unsafe illumination proposal is blocked", q: "Acquire the clearest possible image of this sample." },
  { id: "sweep", title: "D · Exposure investigation", sub: "Controlled sweep, plots, recommendation", q: "How does exposure time affect the quality of this image?" },
];

export const SEM_DEMOS = [
  { id: "sem_focus", title: "E1 · Sharpen focus + astigmatism", sub: "Z-scan, then correct the stigmator one axis at a time", q: "Why does this SEM image look soft and streaky?" },
  { id: "sem_dwell", title: "E2 · Dwell time vs noise", sub: "Controlled sweep: SNR, scan time, dose, particle sizes", q: "How does dwell time affect the noise?" },
  { id: "sem_safe", title: "E3 · Clearest image (beam damage)", sub: "Beam-sensitive sample: an unsafe dwell is blocked", q: "Acquire the clearest possible SEM image." },
];
export const ODMR_DEMOS = [
  { id: "odmr_find", title: "Q1 · Find resonances + fit the field", sub: "Survey, baseline, zoom, Lorentzian fit with uncertainties", q: "Find the resonances and fit the bias field." },
  { id: "odmr_power", title: "Q2 · Optimise laser power", sub: "Controlled sweep: contrast, linewidth, sensitivity", q: "How does laser power affect sensitivity?" },
  { id: "odmr_safe", title: "Q3 · Clearest spectrum (detector safety)", sub: "A laser setting that would damage the detector is blocked", q: "Acquire the clearest ODMR spectrum." },
];
export const demosFor = (modality?: string) => (modality === "odmr" ? ODMR_DEMOS : modality === "sem" ? SEM_DEMOS : DEMOS);

export function PlanPanel() {
  const { plan, meta, proposals, planFlash, instrument } = useStore(); const notify = useStore((s) => s.notify);
  const [flash, setFlash] = useState(false);
  useEffect(() => { if (planFlash) { setFlash(true); const t = setTimeout(() => setFlash(false), 4000); return () => clearTimeout(t); } }, [planFlash]);
  const start = async (id: string) => { try { await api("/api/experiments", { scenario: id }); } catch (e: any) { notify(e.message, "bad"); } };
  const waiting = Object.values(proposals).filter((p) => p.status === "WAITING_FOR_APPROVAL");
  const decide = (id: string, action: string) => api(`/api/proposals/${id}/decide`, { action }).catch((e) => notify(e.message, "bad"));
  const last = plan?.change_log[plan.change_log.length - 1];
  const changedNow = new Set(flash && last && last.version > 1 ? last.changed_step_ids : []);
  const empty = !plan || plan.steps.length === 0;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <SectionTitle right={plan && !empty ? <Badge variant="primary">plan v{plan.version}</Badge> : null}>Experimental plan</SectionTitle>
      <div className="min-h-0 flex-1 overflow-auto px-3 pb-3">
        {meta && meta.scenario !== "manual" && <div className="mb-2 rounded-md border border-border bg-black/20 p-2"><div className="text-[13px] font-bold uppercase tracking-widest text-muted">Scientific objective</div><div className="mt-0.5 text-[14px] leading-snug">{meta.objective}</div></div>}
        {empty && (
          <div className="space-y-2">
            <div className="rounded-md border border-dashed border-border p-3 text-[13px] text-muted">No experiment running. Launch a demo scenario — real tools run on the simulated instrument — or type an objective in the chat.</div>
            {demosFor(instrument?.modality).map((d) => <button key={d.id} onClick={() => start(d.id)} className="flex w-full cursor-pointer items-center gap-2 rounded-md border border-border bg-panel-2/60 p-2.5 text-left hover:border-primary/60"><Play size={14} className="shrink-0 text-primary" /><div><div className="text-[14px] font-semibold">{d.title}</div><div className="text-[14px] text-muted">{d.sub}</div></div></button>)}
          </div>
        )}
        {!empty && last && last.version > 1 && (
          <div className={cn("mb-2 rounded-md border border-warn/40 bg-warn/5 p-2 text-[14px] leading-snug", flash && "flash")}><b className="text-warn">Plan changed (v{last.version}):</b> {last.summary}</div>
        )}
        {!empty && plan!.success_criteria.length > 0 && <details className="mb-2 text-[14px] text-muted"><summary className="cursor-pointer font-semibold uppercase tracking-wider">Success criteria</summary><ul className="mt-1 list-disc space-y-0.5 pl-4">{plan!.success_criteria.map((c, i) => <li key={i}>{c}</li>)}</ul></details>}
        <div className="relative">
          {plan?.steps.map((s, i) => {
            const st = ST[s.status] ?? ST.pending; const I = st.icon; const hot = changedNow.has(s.step_id);
            return (
              <div key={s.step_id} className={cn("relative mb-1.5 rounded-md border p-2 pl-8", s.status === "running" ? "border-primary/60 bg-primary/5" : s.status === "waiting_approval" ? "border-warn/60 bg-warn/5" : s.status === "blocked" || s.status === "failed" ? "border-bad/40 bg-bad/5" : "border-border bg-panel-2/40", s.status === "skipped" && "opacity-50", hot && "flash ring-1 ring-warn")}>
                <I size={16} className={cn("absolute left-2 top-2.5", st.cls)} />
                {i < plan.steps.length - 1 && <span className="absolute -bottom-2 left-[15px] h-2.5 w-px bg-border" />}
                <div className="flex items-start gap-1.5"><span className="mono mt-px text-[13px] text-muted">{s.step_id}</span><div className="text-[14px] font-medium leading-snug">{s.objective}</div></div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5"><AgentTag id={s.agent_id} /><Badge variant={s.status === "completed" ? "ok" : s.status === "running" ? "primary" : s.status === "blocked" || s.status === "failed" ? "bad" : s.status === "pending" || s.status === "skipped" ? "default" : "warn"}>{st.label}</Badge>{s.risk_level !== "low" && <Badge variant={s.risk_level === "high" ? "bad" : "warn"}>{s.risk_level}</Badge>}{s.modified_by_researcher && <Badge variant="info">researcher</Badge>}</div>
                <div className="mt-1 text-[14px] text-muted"><span className="mono">{s.required_action}</span></div>
                {s.expected_observation && s.status === "pending" && <div className="text-[14px] text-muted/80">expects: {s.expected_observation}</div>}
                {s.changed && <div className="mt-1 rounded bg-warn/10 px-1.5 py-0.5 text-[14px] text-warn">{s.changed}</div>}
                {s.result_summary && s.status !== "pending" && <div className="mt-1 text-[14px] text-foreground/80">→ {s.result_summary}</div>}
              </div>
            );
          })}
        </div>
        {!empty && plan!.change_log.length > 1 && <details className="mt-2 text-[14px] text-muted"><summary className="cursor-pointer font-semibold uppercase tracking-wider">Plan history ({plan!.change_log.length})</summary><ul className="mt-1 space-y-1">{plan!.change_log.map((c) => <li key={c.version}><b>v{c.version}</b> {c.summary}</li>)}</ul></details>}
      </div>
      {waiting.length > 0 && (
        <div className="border-t border-warn/40 bg-warn/5 p-2">
          <div className="mb-1 text-[14px] font-bold uppercase tracking-widest text-warn">Pending approvals ({waiting.length})</div>
          {waiting.map((p) => <div key={p.proposal_id} className="mb-1 flex items-center gap-1.5 rounded border border-border bg-black/30 p-1.5"><div className="min-w-0 flex-1 text-[14px]"><div className="truncate font-semibold">{p.title}</div><div className="mono truncate text-muted">{JSON.stringify(p.current_value)} → {JSON.stringify(p.proposed_value)}</div></div><Button size="xs" variant="success" onClick={() => decide(p.proposal_id, "approve")}>Approve</Button><Button size="xs" variant="destructive" onClick={() => decide(p.proposal_id, "reject")}>Reject</Button></div>)}
        </div>
      )}
    </div>
  );
}
