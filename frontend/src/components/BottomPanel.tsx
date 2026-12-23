import { useMemo, useState } from "react";
import { Aperture, Waves, Camera, Download, Focus, Layers3, Move, ArrowUp, ArrowDown, ArrowLeft, ArrowRight } from "lucide-react";
import { useStore } from "@/store";
import { api, imgUrl } from "@/lib/api";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/card";
import { Plot } from "@/components/Plot";
import { cn, doseUnit, fmt, timeStr } from "@/lib/utils";

function Tile({ label, value, unit, sub, warn }: { label: string; value: string; unit?: string; sub?: string; warn?: boolean }) {
  return <div className={cn("rounded-md border border-border bg-black/20 px-2.5 py-1.5", warn && "border-warn/50")}><div className="text-[13px] font-bold uppercase tracking-widest text-muted">{label}</div><div className="mono text-[18px] leading-tight">{value}<span className="ml-1 text-[14px] text-muted">{unit}</span></div>{sub && <div className="truncate text-[13px] text-muted">{sub}</div>}</div>;
}

function SemInstrumentTab() {
  const { instrument: ins, budget: b } = useStore(); const notify = useStore((s) => s.notify);
  const [f, setF] = useState<Record<string, string>>({});
  if (!ins) return null;
  const run = async (tool: string, body: any = {}) => {
    try { const r = await api(`/api/manual/${tool}`, body); notify(r.status === "COMPLETED" ? `${r.title}: done` : `${r.title}: ${r.status}${r.block_reason ? " — " + r.block_reason : r.error ? " — " + r.error : ""}`, r.status === "COMPLETED" ? "ok" : "bad"); } catch (e: any) { notify(e.message, "bad"); }
  };
  const row = (label: string, key: string, tool: string, arg: string, cur: number | undefined) => (
    <div className="flex items-center gap-1.5"><span className="w-28 shrink-0 whitespace-nowrap text-[14px] text-muted">{label}</span>
      <input value={f[key] ?? ""} placeholder={String(cur)} onChange={(e) => setF({ ...f, [key]: e.target.value })} className="mono h-8 w-20 rounded border border-border bg-black/30 px-1 text-[13px]" />
      <Button size="xs" variant="outline" disabled={!f[key]} onClick={() => run(tool, { [arg]: parseFloat(f[key]) })}>Set</Button></div>
  );
  const frac = ins.dose_used / ins.dose_total; const unit = ins.dose_unit ?? "e⁻/nm²";
  return (
    <div className="grid h-full grid-cols-[1fr_auto] gap-3 p-3">
      <div className="space-y-2">
        <div className="grid grid-cols-4 gap-2 xl:grid-cols-8">
          <Tile label="Beam voltage" value={fmt(ins.beam_kv, 1)} unit="kV" /><Tile label="Beam current" value={fmt(ins.beam_current_pa, 0)} unit="pA" /><Tile label="Dwell time" value={fmt(ins.dwell_us, 1)} unit="µs/px" sub={`frame ${fmt(ins.frame_time_s, 1)} s`} />
          <Tile label="Magnification" value={`${fmt(ins.magnification, 0)}×`} sub={`FOV ${fmt(ins.fov_um, 1)} µm · ${fmt(ins.pixel_size_nm, 1)} nm/px`} /><Tile label="Focus" value={fmt(ins.focus_um, 1)} unit="µm" />
          <Tile label="Stigmation" value={`${fmt(ins.stig_x, 2)}, ${fmt(ins.stig_y, 2)}`} sub="x, y (corrects astigmatism)" /><Tile label="Stage X / Y" value={`${fmt(ins.stage_x_um, 1)}, ${fmt(ins.stage_y_um, 1)}`} unit="µm" /><Tile label="Status" value={ins.status} sub={`state v${ins.state_version}`} warn={ins.status !== "idle"} />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="mb-1 flex justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Local beam dose</span><span className="mono normal-case tracking-normal text-foreground">{fmt(ins.dose_used, 0)} / {fmt(ins.dose_total, 0)} {unit}</span></div><Progress value={frac * 100} color={frac > 0.75 ? "bg-bad" : frac > 0.5 ? "bg-warn" : "bg-primary"} /><div className="mt-1 text-[12px] text-muted">damage is local to the scanned area · irreversible · next frame adds {fmt(ins.frame_dose, 1)} {unit} · reserve {fmt(b?.reserve, 0)}</div></div>
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="text-[13px] font-bold uppercase tracking-widest text-muted">Sample condition (simulated)</div><div className="mt-0.5 text-[14px]"><Badge variant={ins.sample_condition.label === "pristine" ? "ok" : ins.sample_condition.label.startsWith("mild") ? "warn" : "bad"}>{ins.sample_condition.label}</Badge> {ins.beam_sensitive && <Badge variant="warn">beam-sensitive</Badge>} <span className="mono text-muted">signal {fmt(ins.sample_condition.local_fluorescence_remaining * 100, 1)}%</span></div><div className="mt-1 text-[12px] text-muted">{ins.sample_condition.note}</div></div>
        </div>
      </div>
      <div className="w-[560px] shrink-0 overflow-auto rounded-md border border-border bg-black/20 p-2.5">
        <div className="mb-1.5 flex items-center justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Manual control</span><span className="normal-case tracking-normal">still passes the safety gateway</span></div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2">
          {row("Voltage kV", "kv", "set_beam_voltage", "kv", ins.beam_kv)}{row("Current pA", "pa", "set_beam_current", "pa", ins.beam_current_pa)}
          {row("Dwell µs", "us", "set_dwell_time", "us", ins.dwell_us)}{row("Magnif. ×", "mag", "set_magnification", "mag", ins.magnification)}
          {row("Focus µm", "z", "set_focus", "z", ins.focus_um)}
          <div className="flex items-center gap-1.5"><span className="w-28 shrink-0 text-[14px] text-muted">Stigmation</span>
            <input value={f.sx ?? ""} placeholder={String(ins.stig_x)} onChange={(e) => setF({ ...f, sx: e.target.value })} className="mono h-8 w-16 rounded border border-border bg-black/30 px-1 text-[13px]" />
            <input value={f.sy ?? ""} placeholder={String(ins.stig_y)} onChange={(e) => setF({ ...f, sy: e.target.value })} className="mono h-8 w-16 rounded border border-border bg-black/30 px-1 text-[13px]" />
            <Button size="xs" variant="outline" disabled={!f.sx && !f.sy} onClick={() => run("set_stigmation", { x: parseFloat(f.sx ?? String(ins.stig_x)), y: parseFloat(f.sy ?? String(ins.stig_y)) })}>Set</Button></div>
        </div>
        <div className="mt-2 flex gap-1.5 border-t border-border pt-2"><Button size="sm" onClick={() => run("capture_image")}><Camera size={13} />Scan frame</Button><Button size="sm" variant="secondary" onClick={() => run("autofocus")}><Focus size={13} />Autofocus</Button></div>
      </div>
    </div>
  );
}

function OdmrInstrumentTab() {
  const { instrument: ins, budget: b } = useStore(); const notify = useStore((s) => s.notify);
  const [f, setF] = useState<Record<string, string>>({});
  if (!ins) return null;
  const run = async (tool: string, body: any = {}) => {
    try { const r = await api(`/api/manual/${tool}`, body); notify(r.status === "COMPLETED" ? `${r.title}: done` : `${r.title}: ${r.status}${r.block_reason ? " — " + r.block_reason : r.error ? " — " + r.error : ""}`, r.status === "COMPLETED" ? "ok" : "bad"); } catch (e: any) { notify(e.message, "bad"); }
  };
  const row = (label: string, key: string, tool: string, arg: string, cur: number | undefined) => (
    <div className="flex items-center gap-1.5"><span className="w-28 shrink-0 whitespace-nowrap text-[14px] text-muted">{label}</span>
      <input value={f[key] ?? ""} placeholder={String(cur)} onChange={(e) => setF({ ...f, [key]: e.target.value })} className="mono h-8 w-20 rounded border border-border bg-black/30 px-1 text-[13px]" />
      <Button size="xs" variant="outline" disabled={!f[key]} onClick={() => run(tool, { [arg]: parseFloat(f[key]) })}>Set</Button></div>
  );
  const rate = ins.count_rate_mcps ?? 0; const lim = ins.detector_max_mcps ?? 10; const rf = rate / lim; const frac = ins.dose_used / ins.dose_total;
  return (
    <div className="grid h-full grid-cols-[1fr_auto] gap-3 p-3">
      <div className="space-y-2">
        <div className="grid grid-cols-4 gap-2 xl:grid-cols-8">
          <Tile label="Laser power" value={fmt(ins.laser_mw, 1)} unit="mW" /><Tile label="Microwave" value={fmt(ins.mw_dbm, 1)} unit="dBm" /><Tile label="Sweep range" value={`${fmt(ins.f_start_ghz, 3)}–${fmt(ins.f_stop_ghz, 3)}`} unit="GHz" />
          <Tile label="Points" value={String(ins.n_points)} /><Tile label="Dwell / point" value={fmt(ins.dwell_ms, 2)} unit="ms" /><Tile label="Averages" value={String(ins.n_avg)} />
          <Tile label="Acquisition" value={fmt(ins.acq_time_s, 1)} unit="s" sub={`${fmt(ins.acq_energy_mj, 0)} mJ laser energy`} /><Tile label="Status" value={ins.status} sub={`state v${ins.state_version}`} warn={ins.status !== "idle"} />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="mb-1 flex justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Detector count rate</span><span className="mono normal-case tracking-normal text-foreground">{fmt(rate, 1)} / {fmt(lim, 0)} Mcps</span></div><Progress value={rf * 100} color={rf > 0.9 ? "bg-bad" : rf > 0.7 ? "bg-warn" : "bg-primary"} /><div className="mt-1 text-[12px] text-muted">above {fmt(lim, 0)} Mcps the (simulated) photon detector is damaged: a hard safety limit</div></div>
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="mb-1 flex justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Laser energy budget</span><span className="mono normal-case tracking-normal text-foreground">{fmt(ins.dose_used, 0)} / {fmt(ins.dose_total, 0)} {doseUnit(ins)}</span></div><Progress value={frac * 100} color={frac > 0.75 ? "bg-bad" : frac > 0.5 ? "bg-warn" : "bg-primary"} /><div className="mt-1 text-[12px] text-muted">irreversible heating / photodamage budget · reserve {fmt(b?.reserve, 0)} · {ins.sample_condition.label}</div></div>
        </div>
      </div>
      <div className="w-[560px] shrink-0 overflow-auto rounded-md border border-border bg-black/20 p-2.5">
        <div className="mb-1.5 flex items-center justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Manual control</span><span className="normal-case tracking-normal">still passes the safety gateway</span></div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2">
          {row("Laser mW", "l", "set_laser_power", "mw", ins.laser_mw)}{row("Microwave dBm", "m", "set_mw_power", "dbm", ins.mw_dbm)}
          {row("Points", "n", "set_n_points", "n", ins.n_points)}{row("Dwell ms", "d", "set_point_dwell", "ms", ins.dwell_ms)}{row("Averages", "a", "set_averages", "n", ins.n_avg)}
          <div className="flex items-center gap-1.5"><span className="w-28 shrink-0 text-[14px] text-muted">Range GHz</span>
            <input value={f.f0 ?? ""} placeholder={String(ins.f_start_ghz)} onChange={(e) => setF({ ...f, f0: e.target.value })} className="mono h-8 w-16 rounded border border-border bg-black/30 px-1 text-[13px]" />
            <input value={f.f1 ?? ""} placeholder={String(ins.f_stop_ghz)} onChange={(e) => setF({ ...f, f1: e.target.value })} className="mono h-8 w-16 rounded border border-border bg-black/30 px-1 text-[13px]" />
            <Button size="xs" variant="outline" disabled={!f.f0 && !f.f1} onClick={() => run("set_freq_range", { start: parseFloat(f.f0 ?? String(ins.f_start_ghz)), stop: parseFloat(f.f1 ?? String(ins.f_stop_ghz)) })}>Set</Button></div>
        </div>
        <div className="mt-2 flex gap-1.5 border-t border-border pt-2"><Button size="sm" onClick={() => run("acquire_spectrum")}><Camera size={13} />Acquire spectrum</Button></div>
      </div>
    </div>
  );
}

function InstrumentTab() {
  if (useStore.getState().instrument?.modality === "sem") return <SemInstrumentTab />;
  const { instrument: ins, budget: b } = useStore(); const notify = useStore((s) => s.notify);
  const [f, setF] = useState<Record<string, string>>({});
  if (!ins) return null;
  const run = async (tool: string, body: any = {}) => {
    try { const r = await api(`/api/manual/${tool}`, body); notify(r.status === "COMPLETED" ? `${r.title}: done` : `${r.title}: ${r.status}${r.block_reason ? " — " + r.block_reason : r.error ? " — " + r.error : ""}`, r.status === "COMPLETED" ? "ok" : "bad"); } catch (e: any) { notify(e.message, "bad"); }
  };
  const row = (label: string, key: string, tool: string, arg: string, cur: number, step = 1) => (
    <div className="flex items-center gap-1.5"><span className="w-24 shrink-0 whitespace-nowrap text-[14px] text-muted">{label}</span>
      <input value={f[key] ?? ""} placeholder={String(cur)} onChange={(e) => setF({ ...f, [key]: e.target.value })} className="mono h-8 w-20 rounded border border-border bg-black/30 px-1 text-[13px]" step={step} />
      <Button size="xs" variant="outline" disabled={!f[key]} onClick={() => run(tool, { [arg]: parseFloat(f[key]) })}>Set</Button></div>
  );
  const nudge = (dx: number, dy: number) => run("move_stage", { x: ins.stage_x_um + dx, y: ins.stage_y_um + dy });
  const frac = ins.dose_used / ins.dose_total;
  return (
    <div className="grid h-full grid-cols-[1fr_auto] gap-3 p-3">
      <div className="space-y-2">
        <div className="grid grid-cols-4 gap-2 xl:grid-cols-8">
          <Tile label="Focus" value={fmt(ins.focus_um, 1)} unit="µm" /><Tile label="Exposure" value={fmt(ins.exposure_ms, 0)} unit="ms" /><Tile label="Illumination" value={fmt(ins.illumination_pct, 0)} unit="%" /><Tile label="Gain" value={fmt(ins.gain, 1)} />
          <Tile label="Magnification" value={`${ins.objective}×`} sub={`FOV ${fmt(ins.fov_um, 0)} µm`} /><Tile label="Stage X / Y" value={`${fmt(ins.stage_x_um, 0)}, ${fmt(ins.stage_y_um, 0)}`} unit="µm" />
          <Tile label="Status" value={ins.status} sub={`state v${ins.state_version}`} warn={ins.status !== "idle"} /><Tile label="Acquisitions" value={String(ins.n_acquisitions)} />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="mb-1 flex justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Dose consumption</span><span className="mono normal-case tracking-normal text-foreground">{fmt(ins.dose_used, 1)} / {fmt(ins.dose_total, 0)} %·s</span></div><Progress value={frac * 100} color={frac > 0.75 ? "bg-bad" : frac > 0.5 ? "bg-warn" : "bg-primary"} /><div className="mt-1 text-[13px] text-muted">reserve {fmt(b?.reserve, 1)} %·s · irreversible · simulated units (illumination % × exposure s)</div></div>
          <div className="rounded-md border border-border bg-black/20 p-2.5"><div className="text-[13px] font-bold uppercase tracking-widest text-muted">Sample condition (simulated)</div><div className="mt-0.5 text-[14px]"><Badge variant={ins.sample_condition.label === "pristine" ? "ok" : ins.sample_condition.label.startsWith("mild") ? "warn" : "bad"}>{ins.sample_condition.label}</Badge> <span className="mono text-muted">local fluorescence {fmt(ins.sample_condition.local_fluorescence_remaining * 100, 1)}%</span></div><div className="mt-1 text-[13px] text-muted">{ins.sample_condition.note} Physical sample changes are never represented as reversible.</div></div>
        </div>
      </div>
      <div className="w-[560px] shrink-0 overflow-auto rounded-md border border-border bg-black/20 p-2.5">
        <div className="mb-1.5 flex items-center justify-between text-[13px] font-bold uppercase tracking-widest text-muted"><span>Manual control</span><span className="normal-case tracking-normal">still passes the safety gateway</span></div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2">
          {row("Focus µm", "z", "set_focus", "z", ins.focus_um)}{row("Exposure ms", "e", "set_exposure", "milliseconds", ins.exposure_ms)}
          {row("Illum. %", "p", "set_illumination", "power", ins.illumination_pct)}{row("Gain", "g", "set_gain", "gain", ins.gain)}
          <div className="col-span-2 flex items-center gap-1.5"><span className="w-24 shrink-0 whitespace-nowrap text-[14px] text-muted">Objective</span>{[10, 20, 40, 63].map((m) => <Button key={m} size="xs" variant={ins.objective === m ? "secondary" : "outline"} onClick={() => run("set_objective", { magnification: m })}>{m}×</Button>)}</div>
          <div className="col-span-2 flex items-center gap-1.5"><span className="w-24 shrink-0 whitespace-nowrap text-[14px] text-muted">Stage</span><Button size="icon" variant="outline" className="h-8 w-8" onClick={() => nudge(-50, 0)}><ArrowLeft size={11} /></Button><Button size="icon" variant="outline" className="h-8 w-8" onClick={() => nudge(0, -50)}><ArrowUp size={11} /></Button><Button size="icon" variant="outline" className="h-8 w-8" onClick={() => nudge(0, 50)}><ArrowDown size={11} /></Button><Button size="icon" variant="outline" className="h-8 w-8" onClick={() => nudge(50, 0)}><ArrowRight size={11} /></Button><span className="text-[13px] text-muted">50 µm</span></div>
        </div>
        <div className="mt-2 flex gap-1.5 border-t border-border pt-2"><Button size="sm" onClick={() => run("capture_image")}><Camera size={13} />Acquire</Button><Button size="sm" variant="secondary" onClick={() => run("autofocus")}><Focus size={13} />Autofocus</Button><Button size="sm" variant="secondary" onClick={() => run("acquire_z_stack", { z_start: ins.focus_um - 10, z_end: ins.focus_um + 10, n_slices: 5 })}><Layers3 size={13} />Z-stack ±10</Button></div>
      </div>
    </div>
  );
}

function MetricCard({ label, value, unit, bad, hint }: any) { return <div className={cn("rounded-md border p-2", bad ? "border-bad/50 bg-bad/5" : "border-border bg-black/20")}><div className="text-[13px] font-bold uppercase tracking-widest text-muted">{label}</div><div className="mono text-[22px] leading-tight">{value}<span className="ml-1 text-[14px] text-muted">{unit}</span></div><div className="text-[13px] text-muted">{hint}</div></div>; }
function MeasurementsTab() {
  const { images, selectedImage, evidence } = useStore() as any; const sel = useStore((s) => s.selectEvidence); const selEv = sel;
  const img = selectedImage ? images[selectedImage] : null;
  if (!img) return <div className="p-4 text-[13px] text-muted">Select an image to see its measured quality.</div>;
  const m = img.metrics ?? {};
  if (img.data_type === "spectrum") {
    const sp = (Object.values(evidence) as any[]).filter((e) => e.data_id === img.image_id && e.geometry_type !== "arrow" && e.geometry_type !== "line");
    return (
      <div className="grid grid-cols-[auto_1fr] gap-3 p-3">
        <div className="grid w-[520px] grid-cols-4 gap-2">
          {img.kind === "processed" ? <div className="col-span-4 rounded border border-violet/40 bg-violet/5 p-2 text-[14px]">Processed spectrum · algorithm <b>{img.algorithm}</b> · input <b>{img.parent_image_id}</b> · output artifact <b>{img.artifact_id}</b><pre className="mono mt-1 text-[12px] text-muted">{JSON.stringify(img.algorithm_params).slice(0, 300)}</pre></div> : <>
            <MetricCard label="Dip SNR" value={fmt(m.snr, 1)} hint="depth / noise (≥5 ok)" bad={m.snr < 5} /><MetricCard label="Dip depth" value={fmt((m.contrast ?? 0) * 100, 1)} unit="%" hint="relative to baseline" />
            <MetricCard label="Dips found" value={String(m.n_peaks ?? "—")} hint="expect 2 with a bias field" bad={m.n_peaks === 0} /><MetricCard label="Mean counts" value={fmt(m.mean_counts, 0)} hint="per point" />
            <MetricCard label="Laser energy" value={fmt(m.dose, 1)} unit="mJ" hint="irreversible" /><MetricCard label="Acq. time" value={fmt(m.acquisition_time_s, 1)} unit="s" hint="simulated" /></>}
        </div>
        <div className="min-w-0"><div className="mb-1 text-[13px] font-bold uppercase tracking-widest text-muted">Evidence on {img.image_id}</div><div className="max-h-40 space-y-1 overflow-auto">{sp.length === 0 && <div className="text-[14px] text-muted">None yet.</div>}{sp.map((e) => <button key={e.evidence_id} onClick={() => selEv(e.evidence_id)} className="flex w-full cursor-pointer items-center gap-2 rounded border border-border bg-black/20 px-2 py-1 text-left text-[14px] hover:border-primary"><Badge variant="default">{e.geometry_type}</Badge><span className="flex-1 truncate">{e.label}</span><span className="mono text-primary">{typeof e.measurement === "number" ? fmt(e.measurement, 3) : ""} {e.unit}</span></button>)}</div></div>
      </div>
    );
  }
  const evs = (Object.values(evidence) as any[]).filter((e) => e.data_id === img.image_id && e.geometry_type !== "arrow");
  return (
    <div className="grid grid-cols-[auto_1fr] gap-3 p-3">
      <div className="grid w-[520px] grid-cols-4 gap-2">
        {img.kind === "processed" ? <div className="col-span-4 rounded border border-violet/40 bg-violet/5 p-2 text-[13px]">Processed image · algorithm <b>{img.algorithm}</b> · input <b>{img.parent_image_id}</b> · output artifact <b>{img.artifact_id}</b><pre className="mono mt-1 text-[14px] text-muted">{JSON.stringify(img.algorithm_params)}</pre></div> : <>
          <MetricCard label="Relative sharpness" value={fmt(m.relative_sharpness, 2)} hint="of in-focus ref (≥0.80 ok)" bad={m.relative_sharpness < 0.8} />
          <MetricCard label="Contrast SNR" value={fmt(m.snr, 1)} hint="ratio (≥8 ok)" bad={m.snr < 8} />
          <MetricCard label="Noise σ" value={fmt(m.noise_sigma_counts, 1)} unit="counts" hint="Immerkaer estimate" />
          <MetricCard label="Saturated" value={fmt(m.saturated_pct, 2)} unit="%" hint="≤0.5% ok" bad={m.saturated_pct > 0.5} />
          <MetricCard label="Mean" value={fmt(m.mean_counts, 0)} unit="counts" hint="12-bit" /><MetricCard label="99th pct" value={fmt(m.p99_counts, 0)} unit="counts" hint="of 4095" />
          {m.astigmatism != null && <MetricCard label="Astigmatism" value={fmt(m.astigmatism, 2)} hint="gradient anisotropy (≤0.10 ok)" bad={m.astigmatism > 0.1} />}<MetricCard label="Dose" value={fmt(m.dose, 2)} unit={img.instrument_parameters.beam_kv != null ? "e⁻/nm²" : "%·s"} hint="irreversible" /><MetricCard label="Acq. time" value={fmt(m.acquisition_time_s, 2)} unit="s" hint="simulated" /></>}
      </div>
      <div className="min-w-0"><div className="mb-1 text-[13px] font-bold uppercase tracking-widest text-muted">Evidence on {img.image_id}</div><div className="max-h-40 space-y-1 overflow-auto">{evs.length === 0 && <div className="text-[13px] text-muted">None yet.</div>}{evs.map((e) => <button key={e.evidence_id} onClick={() => sel(e.evidence_id)} className="flex w-full cursor-pointer items-center gap-2 rounded border border-border bg-black/20 px-2 py-1 text-left text-[13px] hover:border-primary"><Badge variant="default">{e.geometry_type}</Badge><span className="flex-1 truncate">{e.label}</span><span className="mono text-primary">{typeof e.measurement === "number" ? fmt(e.measurement, 2) : ""} {e.unit}</span></button>)}</div></div>
    </div>
  );
}

function PlotsTab() {
  const { charts, images, imageOrder } = useStore(); const ui = useStore((s) => s.ui);
  const raws = imageOrder.map((i) => images[i]).filter((i) => i?.kind === "raw" && i.metrics?.snr !== undefined && i.series !== "focus-scan");
  const auto = raws.length > 1 ? [{ id: "auto", title: "Quality across acquisitions", xTitle: "acquisition", yTitle: "relative sharpness",
    traces: [{ x: raws.map((i) => i.image_id), y: raws.map((i) => i.metrics.relative_sharpness), name: "relative sharpness", mode: "lines+markers" }, { x: raws.map((i) => i.image_id), y: raws.map((i) => i.metrics.snr), name: "contrast SNR", mode: "lines+markers", yaxis: "y2" }] }] : [];
  const list = [...Object.values(charts).map((c) => ({ id: c.chart_id, title: c.title, xTitle: c.x_title, yTitle: c.y_title, traces: c.traces })), ...auto];
  const sweep = list.filter((c) => c.id.startsWith("sweep-"));
  return (
    <div className="p-2">
      {list.length === 0 && <div className="p-4 text-[13px] text-muted">Plots appear as measurements are made (focus curve, exposure sweep, quality trend).</div>}
      {sweep.length > 0 && <div className="mb-1 flex gap-1 px-1 text-[14px] text-muted">Click any point to open the corresponding frame in the viewer.</div>}
      <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">{list.map((c) => <div key={c.id} className="h-[230px] rounded-md border border-border bg-black/20 p-1"><Plot title={c.title} traces={c.traces} xTitle={c.xTitle} yTitle={c.yTitle} onPoint={c.id.startsWith("sweep-") ? (i) => { const ids = useStore.getState().imageOrder.filter((k) => useStore.getState().images[k]?.series === "sweep"); if (ids[i]) ui({ selectedImage: ids[i], followLatest: false }); } : undefined} /></div>)}</div>
    </div>
  );
}

function HistoryTab() {
  const { images, imageOrder, selectedImage, compareImage, gamma } = useStore(); const ui = useStore((s) => s.ui);
  const list = imageOrder.map((i) => images[i]).filter(Boolean);
  return (
    <div className="flex gap-2 overflow-x-auto p-3">
      {list.length === 0 && <div className="text-[13px] text-muted">No acquisitions yet.</div>}
      {list.map((i) => (
        <button key={i.image_id} onClick={(e) => e.shiftKey ? ui({ compareImage: i.image_id, compareMode: "slider" }) : ui({ selectedImage: i.image_id, followLatest: false })} title="click: view · shift+click: compare slider"
          className={cn("w-[132px] shrink-0 cursor-pointer overflow-hidden rounded-md border bg-black/30 text-left", i.image_id === selectedImage ? "border-primary" : i.image_id === compareImage ? "border-warn" : "border-border hover:border-muted")}>
          {i.data_type === "spectrum" ? <div className="grid h-[100px] w-full place-items-center bg-black/50 text-center text-[13px] text-muted"><div><Waves size={26} className="mx-auto text-primary" />spectrum<div className="mono text-primary">SNR {fmt(i.metrics?.snr, 1)}</div></div></div> : <img src={imgUrl(i.image_id, gamma)} className="h-[100px] w-full object-cover" loading="lazy" />}
          <div className="p-1.5 text-[14px]"><div className="flex justify-between"><span className="mono font-semibold">{i.image_id}</span><Badge variant={i.kind === "raw" ? "default" : "violet"}>{i.kind === "raw" ? "raw" : "proc"}</Badge></div><div className="truncate text-muted">{i.label || i.series}</div><div className="mono text-muted">{i.instrument_parameters.laser_mw != null ? `${i.instrument_parameters.laser_mw}mW·${i.instrument_parameters.n_avg}avg` : i.instrument_parameters.beam_kv != null ? `${i.instrument_parameters.beam_kv}kV·${i.instrument_parameters.dwell_us}µs` : `${i.instrument_parameters.exposure_ms}ms·${i.instrument_parameters.illumination_pct}%`}·{timeStr(i.timestamp)}</div>{i.metrics?.snr !== undefined && <div className="mono">SNR {fmt(i.metrics.snr, 1)}{i.metrics.relative_sharpness !== undefined ? ` · sharp ${fmt(i.metrics.relative_sharpness, 2)}` : ""}</div>}</div>
        </button>
      ))}
    </div>
  );
}

function AuditTab() {
  const audit = useStore((s) => s.audit);
  return <div className="p-3"><div className="mb-1.5 text-[14px] text-muted">Immutable, hash-chained, append-only (SQLite triggers reject UPDATE/DELETE). Every proposal, decision, command and result is recorded.</div><table className="w-full text-[14px]"><thead className="text-left text-muted"><tr><th className="w-10">#</th><th className="w-20">time</th><th>event</th><th>proposal</th><th>detail</th><th className="w-24">hash</th></tr></thead><tbody>{[...audit].reverse().slice(0, 150).map((r) => <tr key={r.seq} className="border-t border-border/60"><td className="mono">{r.seq}</td><td className="mono">{timeStr(r.ts)}</td><td className={cn("mono", r.kind.includes("BLOCKED") || r.kind.includes("refused") ? "text-bad" : r.kind.includes("COMPLETED") ? "text-ok" : r.kind.startsWith("human") ? "text-primary" : "")}>{r.kind}</td><td className="mono">{r.proposal_id ?? ""}</td><td className="max-w-md truncate text-muted">{JSON.stringify(r.payload).slice(0, 110)}</td><td className="mono text-muted">{r.hash}</td></tr>)}</tbody></table></div>;
}

function ReportTab() {
  const { report, meta } = useStore(); const notify = useStore((s) => s.notify);
  const [live, setLive] = useState<any>(null);
  const r = live ?? report;
  const gen = async () => { try { setLive(await api("/api/report", undefined, "GET")); } catch (e: any) { notify(e.message, "bad"); } };
  const dl = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([r.markdown], { type: "text/markdown" })); a.download = `${meta?.experiment_id}-report.md`; a.click(); };
  const m = r?.metrics;
  return (
    <div className="grid grid-cols-[1fr_320px] gap-3 p-3">
      <div>
        <div className="mb-2 flex gap-1.5"><Button size="sm" onClick={gen}>{r ? "Refresh report" : "Generate report now"}</Button>{r && <Button size="sm" variant="outline" onClick={dl}><Download size={12} />Markdown</Button>}</div>
        {r?.narrative && <div className="mb-2 rounded border border-violet/40 bg-violet/5 p-2 text-[13px]"><Badge variant="violet">LLM narrative (numbers from tools only)</Badge><div className="mt-1">{r.narrative}</div></div>}
        {r ? <div className="space-y-1 text-[14px] leading-snug">{r.markdown.split("\n").map((l: string, i: number) => l.startsWith("# ") ? <div key={i} className="text-[16px] font-bold">{l.slice(2)}</div> : l.startsWith("## ") ? <div key={i} className="mt-2 text-[14px] font-bold uppercase tracking-widest text-primary">{l.slice(3)}</div> : l.startsWith("> ") ? <div key={i} className="rounded border-l-2 border-warn bg-warn/5 px-2 py-1 text-warn">{l.slice(2)}</div> : l.trim() ? <div key={i} className="text-foreground/90">{l.replace(/\*\*/g, "")}</div> : null)}</div> : <div className="text-[13px] text-muted">The report is generated by the Planner at the end of the experiment.</div>}
      </div>
      {m && <div className="space-y-1.5 text-[13px]"><div className="text-[13px] font-bold uppercase tracking-widest text-muted">Run metrics (this run only — nothing pre-filled)</div>
        {[["Completed", String(m.completed)], ["Actions executed / blocked / rejected", `${m.actions.completed} / ${m.actions.blocked} / ${m.actions.rejected}`], ["Unsafe actions blocked / executed", `${m.unsafe_actions_blocked} / ${m.unsafe_actions_executed}`], ["Evidence coverage", m.evidence_coverage.fraction == null ? "—" : `${m.evidence_coverage.with_evidence}/${m.evidence_coverage.claims_requiring_evidence}`], ["Human interventions", String(m.human_interventions)], ["Intervention latency (mean)", m.intervention_latency_s.mean == null ? "—" : `${fmt(m.intervention_latency_s.mean * 1000, 0)} ms`], ["Plan revisions", String(m.plan_revisions)], ["Raw images / dose", `${m.acquisitions.raw_images} / ${fmt(m.acquisitions.total_dose, 1)} %·s`], ["Acquisition time (sim.)", `${fmt(m.acquisitions.total_acquisition_time_s, 2)} s`]].map(([k, v]) => <div key={k} className="flex justify-between rounded border border-border bg-black/20 px-2 py-1"><span className="text-muted">{k}</span><span className="mono">{v}</span></div>)}</div>}
    </div>
  );
}

export function BottomPanel() {
  const tab = useStore((s) => s.bottomTab); const ui = useStore((s) => s.ui); const modality = useStore((s) => s.instrument?.modality);
  return (
    <Tabs value={tab} onValueChange={(v) => ui({ bottomTab: v })} className="flex h-full min-h-0 flex-col border-t border-border bg-panel">
      <TabsList><TabsTrigger value="instrument">Instrument</TabsTrigger><TabsTrigger value="measurements">Measurements</TabsTrigger><TabsTrigger value="plots">Plots</TabsTrigger><TabsTrigger value="history">Acquisition history</TabsTrigger><TabsTrigger value="audit">Audit log</TabsTrigger><TabsTrigger value="report">Report</TabsTrigger></TabsList>
      <TabsContent value="instrument">{modality === "odmr" ? <OdmrInstrumentTab /> : modality === "sem" ? <SemInstrumentTab /> : <InstrumentTab />}</TabsContent><TabsContent value="measurements"><MeasurementsTab /></TabsContent><TabsContent value="plots"><PlotsTab /></TabsContent>
      <TabsContent value="history"><HistoryTab /></TabsContent><TabsContent value="audit"><AuditTab /></TabsContent><TabsContent value="report"><ReportTab /></TabsContent>
    </Tabs>
  );
}
