import type { Evidence } from "@/lib/types";

export const STYLE_COLOR: Record<string, string> = { warn: "#fbbf24", ok: "#34d399", target: "#22d3ee", info: "#60a5fa", default: "#a78bfa" };
const col = (e: Evidence) => STYLE_COLOR[e.style] ?? STYLE_COLOR.default;

function heat(v: number) {  // 0.3 (bad) .. 1.0 (good)
  const t = Math.max(0, Math.min(1, (v - 0.3) / 0.7));
  const r = Math.round(255 * (t < 0.5 ? 1 : 1 - (t - 0.5) * 2)); const g = Math.round(255 * (t < 0.5 ? t * 2 : 1));
  return `rgb(${r},${g},80)`;
}

/** SVG overlay layer in IMAGE-PIXEL coordinates. Every shape belongs to one evidence object (click => select). */
export function OverlayLayer({ items, scale, selected, highlight, onSelect, labels }: {
  items: Evidence[]; scale: number; selected: string | null; highlight: string[]; onSelect: (id: string) => void; labels: boolean;
}) {
  const dim = highlight.length > 0;
  const fs = 11 / scale;
  return (
    <>
      {items.map((e) => {
        const on = highlight.includes(e.evidence_id) || selected === e.evidence_id;
        const c = col(e);
        const op = dim && !on ? 0.28 : 1;
        const sw = (on ? 3 : 1.6) / scale;
        const common = { stroke: c, strokeWidth: sw, fill: "none", opacity: op, style: { cursor: "pointer", filter: on ? `drop-shadow(0 0 ${4 / scale}px ${c})` : undefined } as any, onClick: (ev: any) => { ev.stopPropagation(); onSelect(e.evidence_id); } };
        const k = e.coordinates;
        if (e.geometry_type === "bbox" || e.geometry_type === "roi") {
          return (
            <g key={e.evidence_id} {...({} as any)}>
              <rect x={k.x} y={k.y} width={k.w} height={k.h} {...common} strokeDasharray={e.geometry_type === "roi" ? `${6 / scale} ${4 / scale}` : undefined} />
              <rect x={k.x} y={k.y} width={k.w} height={k.h} fill={c} opacity={on ? 0.14 : 0.04} onClick={common.onClick} style={{ cursor: "pointer" }} />
              {labels && <text x={k.x} y={k.y - 4 / scale} fill={c} fontSize={fs} fontWeight={700} opacity={op} style={{ paintOrder: "stroke", stroke: "#000", strokeWidth: 3 / scale }}>{k.label ?? e.label.split(":")[0]}</text>}
            </g>
          );
        }
        if (e.geometry_type === "mask" || e.geometry_type === "contour") {
          const polys: { points: number[][] }[] = k.polygons ?? [{ points: k.points ?? [] }];
          const many = polys.length > 12;
          return (
            <g key={e.evidence_id}>
              {polys.map((p, i) => p.points.length > 2 && (
                <polygon key={i} points={p.points.map((q) => q.join(",")).join(" ")} {...common} strokeWidth={many ? (on ? 2 : 1) / scale : sw} fill={c} fillOpacity={many ? (on ? 0.18 : 0.08) : on ? 0.3 : 0.18} />
              ))}
            </g>
          );
        }
        if (e.geometry_type === "point") return <g key={e.evidence_id}><circle cx={k.x} cy={k.y} r={6 / scale} {...common} /><circle cx={k.x} cy={k.y} r={1.5 / scale} fill={c} /></g>;
        if (e.geometry_type === "line") return <line key={e.evidence_id} x1={k.x1} y1={k.y1} x2={k.x2} y2={k.y2} {...common} />;
        if (e.geometry_type === "arrow") return (
          <g key={e.evidence_id}>
            <defs><marker id={`ah-${e.evidence_id}`} markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill={c} /></marker></defs>
            <line x1={k.x1} y1={k.y1} x2={k.x2} y2={k.y2} {...common} markerEnd={`url(#ah-${e.evidence_id})`} />
          </g>
        );
        if (e.geometry_type === "heatmap") {
          const vals: number[][] = k.values;
          return (
            <g key={e.evidence_id} opacity={dim && !on ? 0.4 : 1}>
              {vals.map((row, r) => row.map((v, cidx) => (
                <g key={`${r}-${cidx}`} onClick={common.onClick} style={{ cursor: "pointer" }}>
                  <rect x={cidx * k.tile_w} y={r * k.tile_h} width={k.tile_w} height={k.tile_h} fill={heat(v)} fillOpacity={v >= 0.9 ? (on ? 0.12 : 0) : on ? 0.55 : 0.38} stroke="#fff" strokeOpacity={0.15} strokeWidth={0.5 / scale} />
                  {labels && scale > 0.7 && <text x={cidx * k.tile_w + k.tile_w / 2} y={r * k.tile_h + k.tile_h / 2 + 4 / scale} textAnchor="middle" fontSize={fs} fill="#fff" fontWeight={700} style={{ paintOrder: "stroke", stroke: "#000", strokeWidth: 3 / scale }}>{v.toFixed(2)}</text>}
                </g>
              )))}
            </g>
          );
        }
        return null;
      })}
    </>
  );
}
