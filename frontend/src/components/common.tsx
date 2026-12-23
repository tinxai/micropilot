import { Bot, Cpu, FlaskConical, ListChecks, ShieldCheck, SlidersHorizontal, User, Workflow } from "lucide-react";
import { useStore } from "@/store";
import { cn, fmt } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";

export const AGENT: Record<string, { label: string; icon: any; color: string }> = {
  planner: { label: "Planner", icon: ListChecks, color: "text-violet" },
  controller: { label: "Instrument Control", icon: Cpu, color: "text-info" },
  analysis: { label: "Data Analysis", icon: FlaskConical, color: "text-ok" },
  optimizer: { label: "Optimization", icon: SlidersHorizontal, color: "text-warn" },
  safety: { label: "Safety & Verification", icon: ShieldCheck, color: "text-bad" },
  human: { label: "Researcher", icon: User, color: "text-primary" },
  orchestrator: { label: "Orchestrator", icon: Workflow, color: "text-muted" },
  system: { label: "System", icon: Bot, color: "text-muted" },
};
export const AgentIcon = ({ id, size = 14 }: { id: string; size?: number }) => { const a = AGENT[id] ?? AGENT.system; const I = a.icon; return <I size={size} className={a.color} />; };
export const AgentTag = ({ id }: { id: string }) => <span className="inline-flex items-center gap-1 text-[13px]"><AgentIcon id={id} size={12} /><span className={cn("font-semibold", (AGENT[id] ?? AGENT.system).color)}>{(AGENT[id] ?? AGENT.system).label}</span></span>;

export const statusVariant = (s: string): "ok" | "warn" | "bad" | "info" | "default" | "primary" =>
  ({ COMPLETED: "ok", success: "ok", completed: "ok", EXECUTING: "primary", running: "primary", WAITING_FOR_APPROVAL: "warn", waiting: "warn", waiting_approval: "warn", warning: "warn", BLOCKED: "bad", blocked: "bad", error: "bad", FAILED: "bad", failed: "bad", REJECTED: "bad", CANCELLED: "default", info: "info", modified: "warn" } as any)[s] ?? "default";

export function EvidenceChip({ id }: { id: string }) {
  const ev = useStore((s) => s.evidence[id]); const sel = useStore((s) => s.highlightEvidence.includes(id)); const select = useStore((s) => s.selectEvidence);
  if (!ev) return <span className="mono rounded border border-border px-1 text-[14px] text-muted">{id}</span>;
  const m = typeof ev.measurement === "number" ? fmt(ev.measurement, Math.abs(ev.measurement) < 10 ? 2 : 0) : null;
  return (
    <button onClick={() => select(id)} title={`${ev.label} · ${ev.analysis_method} · image ${ev.data_id}`}
      className={cn("inline-flex cursor-pointer items-center gap-1 rounded border px-1.5 py-0.5 text-[14px] hover:border-primary hover:text-primary", sel ? "border-primary bg-primary/10 text-primary" : "border-border bg-black/30 text-muted")}>
      <span className="mono font-semibold">{id.replace("EV-", "EV·")}</span><span className="max-w-32 truncate">{ev.label}</span>{m && <span className="mono text-foreground">{m}{ev.unit ? ` ${ev.unit.split(" ")[0]}` : ""}</span>}
    </button>
  );
}
export const ImageChip = ({ id }: { id: string }) => {
  const exists = useStore((s) => !!s.images[id]); const ui = useStore((s) => s.ui);
  return <button disabled={!exists} onClick={() => ui({ selectedImage: id, followLatest: false })} className="mono cursor-pointer rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[14px] text-primary hover:bg-primary/20">{id}</button>;
};
export const Pre = ({ data, max = 1400 }: { data: any; max?: number }) => {
  let t = typeof data === "string" ? data : JSON.stringify(data, null, 1); if (t.length > max) t = t.slice(0, max) + "\n…";
  return <pre className="mono max-h-44 overflow-auto rounded bg-black/40 p-2 text-[14px] leading-snug text-muted">{t}</pre>;
};
export const RiskBadge = ({ r }: { r: string }) => <Badge variant={r === "low" ? "ok" : r === "medium" ? "warn" : "bad"}>{r} risk</Badge>;

/** Tiny renderer: **bold**, `code`, [[EV:id]] / [[CLM:id]] / [[IMG:id]] reference chips. */
export function RichText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|\[\[(?:EV|CLM|IMG):[^\]]+\]\])/g);
  return <>{parts.map((p, i) => {
    if (p.startsWith("**")) return <strong key={i}>{p.slice(2, -2)}</strong>;
    const m = p.match(/^\[\[(EV|CLM|IMG):([^\]]+)\]\]$/);
    if (m) return m[1] === "EV" ? <EvidenceChip key={i} id={m[2]} /> : m[1] === "IMG" ? <ImageChip key={i} id={m[2]} /> : <ClaimRef key={i} id={m[2]} />;
    return <span key={i}>{p}</span>;
  })}</>;
}
export function ClaimRef({ id }: { id: string }) {
  const c = useStore((s) => s.claims[id]); const sel = useStore((s) => s.selectClaim);
  return <button onClick={() => sel(id)} className="mono cursor-pointer rounded border border-violet/40 bg-violet/10 px-1.5 py-0.5 text-[14px] text-violet hover:bg-violet/20" title={c?.text}>{id.replace("CLM-", "CLM·")}</button>;
}
