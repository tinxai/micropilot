import { useEffect, useState } from "react";
import { Circle, FlaskConical, Pause, Play, Plus, Square, Cpu } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { statusVariant } from "@/components/common";
import { demosFor } from "@/components/PlanPanel";
import { cn } from "@/lib/utils";

const MODES = [{ v: "manual_approval", l: "Manual approval" }, { v: "supervised_autonomy", l: "Supervised autonomy" }, { v: "simulation_autonomy", l: "Simulation autonomy" }];

export function TopBar() {
  const { meta, connected, instrument } = useStore(); const notify = useStore((s) => s.notify);
  const [health, setHealth] = useState<any>(null);
  useEffect(() => { fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => {}); }, [connected]);
  const st = meta?.status ?? "idle"; const running = st === "running"; const paused = st === "paused";
  const call = (p: string) => api(p).catch((e) => notify(e.message, "bad"));
  return (
    <header className="flex h-full items-center gap-3 border-b border-border bg-panel px-3">
      <div className="flex items-center gap-2"><div className="relative grid h-6 w-6 place-items-center rounded-full bg-primary/15"><span className="h-2.5 w-2.5 rounded-full bg-primary" /><span className="absolute inset-0 rounded-full border border-primary/50" /></div><span className="text-[18px] font-bold tracking-tight">Micro<span className="text-primary">Pilot</span></span></div>
      <span className="h-5 w-px bg-border" />
      <div className="flex min-w-0 items-center gap-2"><FlaskConical size={14} className="text-muted" /><span className="max-w-60 truncate text-[14px] font-medium">{meta?.name ?? "—"}</span><Badge variant={statusVariant(st)}>{st}</Badge></div>
      <div className="flex items-center gap-1.5 text-[13px] text-muted"><Cpu size={13} /><span>{instrument?.adapter ?? "—"}</span><Badge variant="warn">simulated</Badge><span className="flex items-center gap-1"><Circle size={8} className={cn("fill-current", connected ? "text-ok" : "text-bad")} />{connected ? "connected" : "reconnecting…"}</span></div>
      {health && <Badge variant={health.llm_enabled ? "violet" : "default"} title={health.mode}>{health.llm_enabled ? `LLM · ${health.model}` : "deterministic demo mode"}</Badge>}
      <div className="ml-auto flex items-center gap-2">
        <label className="flex items-center gap-1 text-[13px] text-muted">Instrument
          <select className="h-9 rounded border border-border bg-panel-2 px-2 text-[14px] text-foreground" value={instrument?.modality ?? "light"} disabled={running || paused}
            onChange={(e) => api("/api/modality", { modality: e.target.value }).catch((x) => notify(x.message, "bad"))}><option value="light">Light microscope</option><option value="sem">Electron microscope (SEM)</option><option value="odmr">Quantum sensing (ODMR)</option></select></label>
        <select className="h-7 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value="" onChange={(e) => e.target.value && api("/api/experiments", { scenario: e.target.value }).catch((x) => notify(x.message, "bad"))} disabled={running || paused}>
          <option value="">▶ Run demo scenario…</option>{demosFor(instrument?.modality).map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
        </select>
        <label className="flex items-center gap-1 text-[14px] uppercase tracking-wider text-muted">Mode
          <select className="h-7 rounded border border-border bg-panel-2 px-1.5 text-[13px] normal-case tracking-normal text-foreground" value={meta?.mode ?? "supervised_autonomy"} onChange={(e) => api("/api/mode", { mode: e.target.value })}>{MODES.map((m) => <option key={m.v} value={m.v}>{m.l}</option>)}</select></label>
        {paused ? <Button size="sm" variant="success" onClick={() => call("/api/experiment/resume")}><Play size={13} />Resume</Button> : <Button size="sm" variant="warn" disabled={!running} onClick={() => call("/api/experiment/pause")}><Pause size={13} />Pause</Button>}
        <Button size="sm" variant="destructive" disabled={!running && !paused} onClick={() => call("/api/experiment/stop")}><Square size={12} />Stop</Button>
        <Button size="icon" variant="outline" title="Show the quick guide" onClick={() => useStore.getState().ui({ guide: true } as any)}>?</Button>
        <Button size="icon" variant="outline" title="New session (resets the virtual microscope)" disabled={running || paused} onClick={() => call("/api/new-session")}><Plus size={14} /></Button>
      </div>
    </header>
  );
}
