import { useState } from "react";
import { Navigation } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { STYLE_COLOR } from "@/components/Overlays";
import { fmt } from "@/lib/utils";

/** Sample overview: current FOV, scanned fields, trajectories, proposed movement, candidate markers. Coordinates in stage µm. */
export function Minimap() {
  const { instrument: ins, images, evidence, proposals, selectedImage, selectedEvidence, highlightEvidence } = useStore();
  const S = useStore();
  const [target, setTarget] = useState<[number, number] | null>(null);
  const [open, setOpen] = useState(true);
  if (!ins) return null;
  const E = ins.sample_extent_um; const u = E / 1024;
  const raws = Object.values(images).filter((i) => i.kind === "raw" && i.series !== "focus-scan");
  const stageEv = Object.values(evidence).filter((e) => e.coordinate_system === "stage_um");
  const cands = Object.values(evidence).filter((e) => e.label.startsWith("CAND-") && e.geometry_type === "bbox" && images[e.data_id]);
  const pend = Object.values(proposals).filter((p) => p.tool_name === "move_stage" && ["WAITING_FOR_APPROVAL", "BLOCKED", "PROPOSED", "VALIDATING", "EXECUTING"].includes(p.status));
  const sel = selectedImage ? images[selectedImage] : null;
  const go = async () => { if (!target) return; const r = await api("/api/manual/move_stage", { x: target[0], y: target[1] }); S.notify(r.status === "COMPLETED" ? `Stage moved to (${fmt(target[0], 0)}, ${fmt(target[1], 0)}) µm` : `${r.status}: ${r.block_reason ?? r.error ?? ""}`, r.status === "COMPLETED" ? "ok" : "bad"); setTarget(null); };
  return (
    <div className="absolute bottom-10 right-2 w-[220px] overflow-hidden rounded-lg border border-border bg-panel/95 shadow-xl backdrop-blur">
      <div className="flex items-center justify-between px-2 py-1 text-[14px] font-bold uppercase tracking-widest text-muted">
        <span>Sample map</span><button className="cursor-pointer hover:text-foreground" onClick={() => setOpen(!open)}>{open ? "–" : "+"}</button>
      </div>
      {open && (
        <>
          <svg viewBox={`0 0 ${E} ${E}`} className="block w-full cursor-crosshair bg-black"
            onClick={(e) => { const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect(); setTarget([((e.clientX - r.left) / r.width) * E, ((e.clientY - r.top) / r.height) * E]); }}>
            <image href="/api/sample/overview.png" width={E} height={E} opacity={0.9} />
            {raws.map((i) => <rect key={i.image_id} x={i.stage_um[0] - i.fov_um[0] / 2} y={i.stage_um[1] - i.fov_um[1] / 2} width={i.fov_um[0]} height={i.fov_um[1]} fill="#22d3ee" fillOpacity={0.06} stroke={i.image_id === sel?.image_id ? "#fff" : "#22d3ee"} strokeOpacity={i.image_id === sel?.image_id ? 1 : 0.35} strokeWidth={(i.image_id === sel?.image_id ? 4 : 2) * u} />)}
            {stageEv.filter((e) => e.geometry_type === "trajectory").map((e) => <polyline key={e.evidence_id} points={e.coordinates.points.map((p: number[]) => p.join(",")).join(" ")} fill="none" stroke={STYLE_COLOR.info} strokeWidth={3 * u} strokeDasharray={`${10 * u} ${8 * u}`} opacity={0.8} />)}
            {stageEv.filter((e) => e.geometry_type === "arrow").map((e) => { const k = e.coordinates; const on = highlightEvidence.includes(e.evidence_id) || selectedEvidence === e.evidence_id; return <g key={e.evidence_id} onClick={(ev) => { ev.stopPropagation(); S.selectEvidence(e.evidence_id); }} style={{ cursor: "pointer" }}><line x1={k.x1} y1={k.y1} x2={k.x2} y2={k.y2} stroke="#22d3ee" strokeWidth={(on ? 6 : 3) * u} strokeDasharray={`${14 * u} ${8 * u}`} className="march" /><circle cx={k.x2} cy={k.y2} r={(on ? 14 : 9) * u} fill="#22d3ee" fillOpacity={0.4} stroke="#22d3ee" strokeWidth={3 * u} /></g>; })}
            {cands.map((e) => { const r = images[e.data_id]; const k = e.coordinates; const x = r.stage_um[0] + (k.x + k.w / 2 - r.shape[1] / 2) * r.pixel_size_um; const y = r.stage_um[1] + (k.y + k.h / 2 - r.shape[0] / 2) * r.pixel_size_um; const on = highlightEvidence.includes(e.evidence_id); return <g key={e.evidence_id} onClick={(ev) => { ev.stopPropagation(); S.selectEvidence(e.evidence_id); }} style={{ cursor: "pointer" }}><circle cx={x} cy={y} r={(on ? 20 : 13) * u} fill="none" stroke="#fbbf24" strokeWidth={(on ? 5 : 3) * u} /><text x={x + 16} y={y - 12} fontSize={34 * u} fill="#fbbf24" fontWeight={700} style={{ paintOrder: "stroke", stroke: "#000", strokeWidth: 6 * u }}>{k.label}</text></g>; })}
            {pend.map((p) => <g key={p.proposal_id}><line x1={ins.stage_x_um} y1={ins.stage_y_um} x2={p.arguments.x} y2={p.arguments.y} stroke={p.status === "BLOCKED" ? "#f87171" : "#fbbf24"} strokeWidth={5 * u} strokeDasharray={`${12 * u} ${8 * u}`} className="march" /><rect x={p.arguments.x - ins.fov_um / 2} y={p.arguments.y - ins.fov_um / 2} width={ins.fov_um} height={ins.fov_um} fill="none" stroke="#fbbf24" strokeWidth={4 * u} strokeDasharray={`${8 * u} ${6 * u}`} /></g>)}
            <rect x={ins.stage_x_um - ins.fov_um / 2} y={ins.stage_y_um - ins.fov_um / 2} width={ins.fov_um} height={ins.fov_um} fill="#f43f5e" fillOpacity={0.12} stroke="#f43f5e" strokeWidth={5 * u} />
            <circle cx={ins.stage_x_um} cy={ins.stage_y_um} r={9 * u} fill="#f43f5e" />
            {target && <g><circle cx={target[0]} cy={target[1]} r={12 * u} fill="none" stroke="#fff" strokeWidth={4 * u} /></g>}
          </svg>
          <div className="flex items-center justify-between gap-1 px-2 py-1 text-[14px] text-muted">
            <span className="mono">({fmt(ins.stage_x_um, E < 100 ? 1 : 0)}, {fmt(ins.stage_y_um, E < 100 ? 1 : 0)}) µm</span>
            {target ? <Button size="xs" variant="secondary" onClick={go}><Navigation size={10} />Move here</Button> : <span>click to target</span>}
          </div>
          <div className="flex flex-wrap gap-x-2 px-2 pb-1.5 text-[11px] text-muted"><span><i className="mr-1 inline-block h-1.5 w-1.5 bg-rose-500" />FOV</span><span><i className="mr-1 inline-block h-1.5 w-1.5 bg-cyan-400" />scanned</span><span><i className="mr-1 inline-block h-1.5 w-1.5 bg-amber-400" />proposed/cand.</span></div>
        </>
      )}
    </div>
  );
}
