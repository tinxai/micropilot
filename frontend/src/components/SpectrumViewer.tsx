import { useEffect, useMemo, useRef, useState } from "react";
// @ts-ignore
import Plotly from "plotly.js-dist-min";
import { useStore } from "@/store";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { fmt, timeStr } from "@/lib/utils";
import { SplitSquareHorizontal, Waves, Crosshair, TrendingDown } from "lucide-react";

type Spec = { freq_ghz: number[]; counts: number[]; sigma: number[]; label: string; kind: string };
const cache: Record<string, Spec> = {};
async function loadSpec(id: string): Promise<Spec> {
  if (cache[id]) return cache[id];
  const r = await fetch(`/api/spectra/${id}`); const j = await r.json(); cache[id] = j; return j;
}
const STYLE: Record<string, string> = { warn: "#fbbf24", ok: "#34d399", target: "#22d3ee", info: "#60a5fa", default: "#a78bfa" };

/** ODMR spectrum viewer: data with Poisson error bars, fit curve, resonance markers and bands — all clickable evidence. */
export function SpectrumViewer() {
  const S = useStore();
  const { images, imageOrder, selectedImage, compareImage, compareMode, evidence, highlightEvidence, selectedEvidence } = S;
  const specs = imageOrder.map((i) => images[i]).filter((r) => r?.data_type === "spectrum");
  const rec = selectedImage ? images[selectedImage] : null;
  const cmp = compareMode === "slider" && compareImage ? images[compareImage] : null;
  const [data, setData] = useState<Spec | null>(null); const [cdata, setCdata] = useState<Spec | null>(null);
  const [showFit, setShowFit] = useState(true); const [showPk, setShowPk] = useState(true); const [norm, setNorm] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { let live = true; if (rec?.data_type === "spectrum") loadSpec(rec.image_id).then((d) => live && setData(d)); else setData(null); return () => { live = false; }; }, [rec?.image_id]);
  useEffect(() => { if (cmp?.data_type === "spectrum") loadSpec(cmp.image_id).then(setCdata); else setCdata(null); }, [cmp?.image_id]);
  const evs = useMemo(() => Object.values(evidence).filter((e) => e.data_id === rec?.image_id && e.coordinate_system === "freq_ghz"), [evidence, rec?.image_id]);
  const on = (id: string) => highlightEvidence.includes(id) || selectedEvidence === id;
  const dim = highlightEvidence.length > 0;

  useEffect(() => {
    if (!box.current) return;
    if (!data || !rec) { Plotly.purge(box.current); return; }
    const med = (a: number[]) => [...a].sort((x, y) => x - y)[Math.floor(a.length / 2)];
    const sc = (d: Spec) => (norm ? 1 / med(d.counts) : 1);
    const traces: any[] = [];
    if (cdata) traces.push({ x: cdata.freq_ghz, y: cdata.counts.map((v) => v * sc(cdata)), mode: "markers", name: `${compareImage} (left)`, marker: { color: "#fbbf24", size: 4 }, opacity: 0.7, hoverinfo: "skip" });
    traces.push({ x: data.freq_ghz, y: data.counts.map((v) => v * sc(data)), mode: "markers", name: rec.image_id, marker: { color: "#22d3ee", size: 5 },
      error_y: { type: "data", array: data.sigma.map((v) => v * sc(data)), color: "rgba(34,211,238,.3)", thickness: 1, width: 0 } });
    const shapes: any[] = []; const ann: any[] = []; const clickable: any = { x: [], y: [], ids: [], text: [] };
    const y0 = Math.min(...data.counts.map((v) => v * sc(data))), y1 = Math.max(...data.counts.map((v) => v * sc(data)));
    for (const e of evs) {
      const k = e.coordinates; const hot = on(e.evidence_id); const c = STYLE[e.style] ?? STYLE.default; const op = dim && !hot ? 0.25 : 1;
      if (e.geometry_type === "line" && showFit && k.x) traces.push({ x: k.x, y: k.y.map((v: number) => v * sc(data)), mode: "lines", name: "Lorentzian fit", line: { color: hot ? "#fff" : "#34d399", width: hot ? 3.5 : 2 }, opacity: op, hoverinfo: "skip" });
      if (e.geometry_type === "band" && showPk) {
        shapes.push({ type: "rect", xref: "x", yref: "paper", x0: k.x0, x1: k.x1, y0: 0, y1: 1, fillcolor: c, opacity: hot ? 0.35 : 0.14 * (dim && !hot ? 0.5 : 1), line: { width: 0 } });
        clickable.x.push(k.center); clickable.y.push(y1); clickable.ids.push(e.evidence_id); clickable.text.push(e.label);
        ann.push({ x: k.center, y: 1, yref: "paper", text: k.label, showarrow: false, font: { color: c, size: 13 }, yanchor: "bottom", opacity: op });
      }
      if (e.geometry_type === "peak" && showPk) {
        shapes.push({ type: "line", xref: "x", yref: "paper", x0: k.x, x1: k.x, y0: 0, y1: 1, line: { color: c, width: hot ? 3 : 1.5, dash: "dot" }, opacity: op });
        clickable.x.push(k.x); clickable.y.push(y1); clickable.ids.push(e.evidence_id); clickable.text.push(`${e.label}: ${fmt(e.measurement as number, 4)} GHz`);
        ann.push({ x: k.x, y: 1, yref: "paper", text: k.label, showarrow: false, font: { color: c, size: 13 }, yanchor: "bottom", opacity: op });
      }
    }
    if (clickable.x.length) traces.push({ x: clickable.x, y: clickable.y.map(() => y1), mode: "markers", marker: { size: 14, color: "rgba(0,0,0,0)", line: { color: "#fff", width: 0 } }, customdata: clickable.ids, text: clickable.text, hoverinfo: "text", showlegend: false });
    Plotly.react(box.current, traces, {
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,.25)", font: { color: "#8b98a8", size: 13 }, margin: { l: 80, r: 24, t: 36, b: 56 },
      xaxis: { title: { text: "microwave frequency (GHz)" }, gridcolor: "#1c2530", zeroline: false }, yaxis: { title: { text: norm ? "counts (normalised to median)" : "photon counts per point (summed over averages)" }, gridcolor: "#1c2530", zeroline: false, exponentformat: "none" },
      legend: { orientation: "h", y: -0.2, font: { size: 12 } }, shapes, annotations: ann, hovermode: "closest",
    }, { displaylogo: false, responsive: true, displayModeBar: false });
    const el: any = box.current; el.removeAllListeners?.("plotly_click");
    el.on?.("plotly_click", (d: any) => { const id = d.points[0]?.customdata; if (id) S.selectEvidence(id); });
  }, [data, cdata, evs, showFit, showPk, norm, highlightEvidence, selectedEvidence]);
  useEffect(() => () => { if (box.current) Plotly.purge(box.current); }, []);

  const T = ({ onc, title, children, active }: any) => <Button size="icon" variant={active ? "secondary" : "ghost"} title={title} onClick={onc} className={active ? "text-primary border-primary/40" : ""}>{children}</Button>;
  const toggleCmp = () => {
    if (compareMode === "slider") return S.ui({ compareMode: "off" });
    const idx = specs.findIndex((r) => r.image_id === selectedImage);
    const other = rec?.parent_image_id ?? specs.slice(0, Math.max(0, idx)).reverse()[0]?.image_id ?? specs.find((r) => r.image_id !== selectedImage)?.image_id ?? null;
    S.ui({ compareMode: "slider", compareImage: compareImage ?? other });
  };
  const p = rec?.instrument_parameters ?? {};
  return (
    <div className="flex h-full min-h-0 flex-col bg-black/30">
      <div className="flex flex-wrap items-center gap-1 border-b border-border bg-panel px-2 py-1">
        <select className="h-9 max-w-56 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value={selectedImage ?? ""} onChange={(e) => S.ui({ selectedImage: e.target.value, followLatest: false })}>
          {specs.length === 0 && <option>no spectra</option>}{specs.map((r) => <option key={r.image_id} value={r.image_id}>{r.image_id} · {r.kind === "processed" ? r.algorithm : r.label || "raw"}</option>)}
        </select>
        <T active={S.followLatest} onc={() => S.ui({ followLatest: !S.followLatest })} title="Follow newest spectrum"><Crosshair size={15} /></T>
        <span className="mx-1 h-4 w-px bg-border" />
        <T active={showFit} onc={() => setShowFit(!showFit)} title="Fit curve"><TrendingDown size={15} /></T>
        <T active={showPk} onc={() => setShowPk(!showPk)} title="Resonance markers and fit bands"><Waves size={15} /></T>
        <T active={compareMode === "slider"} onc={toggleCmp} title="Overlay a second spectrum (before / after, raw / corrected)"><SplitSquareHorizontal size={15} /></T>
        {compareMode === "slider" && <select className="h-9 max-w-40 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value={compareImage ?? ""} onChange={(e) => S.ui({ compareImage: e.target.value })}>{specs.map((r) => <option key={r.image_id} value={r.image_id}>{r.image_id}</option>)}</select>}
        <label className="ml-2 flex cursor-pointer items-center gap-1 text-[13px] text-muted"><input type="checkbox" checked={norm} onChange={(e) => setNorm(e.target.checked)} />normalise</label>
        {rec && <div className="ml-auto flex items-center gap-2 text-[13px]"><Badge variant="primary" className="mono">{rec.image_id}</Badge><Badge variant={rec.kind === "raw" ? "default" : "violet"}>{rec.kind === "raw" ? "raw" : `processed · ${rec.algorithm}`}</Badge></div>}
      </div>
      <div className="relative min-h-0 flex-1">
        {!data && <div className="absolute inset-0 grid place-items-center text-muted"><div className="text-center"><Waves className="mx-auto mb-2 opacity-50" size={36} /><div>No spectrum yet.</div><div className="text-[13px]">Run an ODMR scenario or acquire a spectrum from the Instrument tab.</div></div></div>}
        <div ref={box} className="absolute inset-0" />
        {rec && data && <div className="mono pointer-events-none absolute left-24 top-1 rounded bg-black/60 px-2 py-0.5 text-[12px] text-muted">{p.laser_mw} mW laser · {p.mw_dbm} dBm · {p.f_start_ghz}–{p.f_stop_ghz} GHz · {p.n_points} pts × {p.dwell_ms} ms × {p.n_avg} avg · {timeStr(rec.timestamp)}</div>}
      </div>
    </div>
  );
}
