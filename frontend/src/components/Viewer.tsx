import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BoxSelect, Eye, EyeOff, Hand, Layers, Maximize, Radio, SplitSquareHorizontal, Wand2, ZoomIn, ZoomOut, ScanSearch, Sparkles, Waves } from "lucide-react";
import { useStore } from "@/store";
import { api, imgUrl } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { OverlayLayer } from "@/components/Overlays";
import { Minimap } from "@/components/Minimap";
import { cn, fmt, timeStr } from "@/lib/utils";

const NICE = [0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500];
const unitStr = (um: number) => (um < 1 ? `${Math.round(um * 1000)} nm` : `${um} µm`);

export function Viewer() {
  const S = useStore();
  const { images, selectedImage, compareImage, compareMode, evidence, highlightEvidence, selectedEvidence, overlays, gamma, tool, roi } = S;
  const img = selectedImage ? images[selectedImage] : null;
  const cmp = compareMode === "slider" && compareImage ? images[compareImage] : null;
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 600, h: 400 });
  const [view, setView] = useState({ k: 1, x: 0, y: 0 });
  const [slider, setSlider] = useState(0.5);
  const drag = useRef<any>(null);
  const [draft, setDraft] = useState<{ x: number; y: number; w: number; h: number } | null>(null);
  const W = img?.shape?.[1] ?? 512, H = img?.shape?.[0] ?? 512;

  useEffect(() => {
    const ro = new ResizeObserver(() => box.current && setSize({ w: box.current.clientWidth, h: box.current.clientHeight }));
    if (box.current) ro.observe(box.current);
    return () => ro.disconnect();
  }, []);
  const fit = useCallback(() => {
    const k = Math.min(size.w / W, size.h / H) * 0.94;
    setView({ k, x: (size.w - W * k) / 2, y: (size.h - H * k) / 2 });
  }, [size, W, H]);
  const touched = useRef(false);
  useEffect(() => { if (!touched.current && size.w > 50) fit(); }, [size, fit, selectedImage]);

  const zoomAt = (f: number, cx = size.w / 2, cy = size.h / 2) => setView((v) => {
    const k = Math.max(0.2, Math.min(24, v.k * f)); const r = k / v.k;
    return { k, x: cx - (cx - v.x) * r, y: cy - (cy - v.y) * r };
  });
  const onWheel = (e: React.WheelEvent) => { touched.current = true; const r = box.current!.getBoundingClientRect(); zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top); };
  const toImg = (e: React.MouseEvent) => { const r = box.current!.getBoundingClientRect(); return { x: (e.clientX - r.left - view.x) / view.k, y: (e.clientY - r.top - view.y) / view.k }; };
  const onDown = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement).dataset.handle) return;
    if (tool === "roi") { const p = toImg(e); drag.current = { roi: true, sx: p.x, sy: p.y }; setDraft({ x: p.x, y: p.y, w: 0, h: 0 }); }
    else { touched.current = true; drag.current = { sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y }; }
  };
  const onMove = (e: React.MouseEvent) => {
    const d = drag.current; if (!d) return;
    if (d.roi) { const p = toImg(e); setDraft({ x: Math.min(d.sx, p.x), y: Math.min(d.sy, p.y), w: Math.abs(p.x - d.sx), h: Math.abs(p.y - d.sy) }); }
    else if (d.slider) { const r = box.current!.getBoundingClientRect(); setSlider(Math.max(0, Math.min(1, ((e.clientX - r.left - view.x) / view.k) / W))); }
    else setView((v) => ({ ...v, x: d.vx + e.clientX - d.sx, y: d.vy + e.clientY - d.sy }));
  };
  const onUp = async () => {
    const d = drag.current; drag.current = null;
    if (d?.roi && draft && draft.w > 4 && draft.h > 4 && img) {
      S.ui({ roi: draft });
      try { const r = await api("/api/roi", { image_id: img.image_id, ...draft }); S.selectEvidence(r.evidence_id); S.notify(`ROI measured: mean ${fmt(r.mean, 0)} counts, SNR ${fmt(r.local_snr, 1)}`, "ok"); } catch (err: any) { S.notify(String(err.message), "bad"); }
    }
    setDraft(null);
  };

  const visible = useMemo(() => {
    if (!img) return [];
    return Object.values(evidence).filter((e) => {
      if (e.data_id !== img.image_id || e.coordinate_system !== "image_px" || e.geometry_type === "none" || e.geometry_type === "trajectory") return false;
      if (e.geometry_type === "heatmap") return overlays.heatmap;
      if (e.geometry_type === "mask" && (e.coordinates.polygons?.length ?? 0) > 12) return overlays.segmentation;
      return overlays.evidence;
    });
  }, [evidence, img, overlays]);

  const imgStyle = { width: W, height: H, imageRendering: view.k > 3 ? ("pixelated" as const) : ("auto" as const) };
  const umPerPx = (img?.pixel_size_um ?? 1) / view.k;
  const barUm = NICE.filter((n) => n / umPerPx <= 170).pop() ?? 1;
  const barPx = barUm / umPerPx;
  const children = Object.values(images).filter((i) => img && (i.parent_image_id === img.image_id || (img.parent_image_id && i.parent_image_id === img.parent_image_id && i.image_id !== img.image_id)));
  const hiScale = S.autoContrast && img?.metrics?.p99_counts ? Math.max(300, Math.round(img.metrics.p99_counts * 1.4)) : 4095;
  const raws = S.imageOrder.map((i) => images[i]).filter(Boolean);

  const process = async (tool: string, extra: any = {}) => {
    if (!img) return;
    try {
      const r = await api("/api/process", { tool, image_id: img.image_id, ...extra });
      if (r.output_image_id) { S.ui({ selectedImage: r.output_image_id, followLatest: false, compareImage: img.image_id, compareMode: "slider" }); S.notify(`${r.algorithm} → ${r.output_image_id} (raw ${img.image_id} untouched)`, "ok"); }
      else if (r.evidence_id) { S.selectEvidence(r.evidence_id); S.notify(`${r.n_objects} structures segmented`, "ok"); }
    } catch (e: any) { S.notify(e.message, "bad"); }
  };
  const toggleCompare = () => {
    if (compareMode === "slider") return S.ui({ compareMode: "off" });
    const idx = raws.findIndex((i) => i.image_id === selectedImage);
    const other = img?.parent_image_id ?? raws.slice(0, Math.max(0, idx)).reverse().find((i) => i.kind === "raw")?.image_id ?? raws.find((i) => i.image_id !== selectedImage)?.image_id ?? null;
    S.ui({ compareMode: "slider", compareImage: compareImage ?? other });
  };
  const T = ({ on, onClick, title, children }: any) => <Button size="icon" variant={on ? "secondary" : "ghost"} title={title} onClick={onClick} className={cn(on && "text-primary border-primary/40")}>{children}</Button>;

  return (
    <div className="flex h-full min-h-0 flex-col bg-black/30">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-1 border-b border-border bg-panel px-2 py-1">
        <select className="h-7 max-w-44 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value={selectedImage ?? ""} onChange={(e) => S.ui({ selectedImage: e.target.value, followLatest: false })} title="Acquisition history">
          {raws.length === 0 && <option>no images</option>}
          {raws.map((i) => <option key={i.image_id} value={i.image_id}>{i.image_id} · {i.kind === "processed" ? i.algorithm : i.label || "raw"}</option>)}
        </select>
        <T on={S.followLatest} onClick={() => S.ui({ followLatest: !S.followLatest })} title="Follow newest acquisition"><Radio size={14} /></T>
        <span className="mx-1 h-4 w-px bg-border" />
        <T onClick={() => zoomAt(1.3)} title="Zoom in"><ZoomIn size={14} /></T><T onClick={() => zoomAt(1 / 1.3)} title="Zoom out"><ZoomOut size={14} /></T><T onClick={() => { touched.current = false; fit(); }} title="Fit"><Maximize size={14} /></T>
        <T on={tool === "pan"} onClick={() => S.ui({ tool: "pan" })} title="Pan"><Hand size={14} /></T>
        <T on={tool === "roi"} onClick={() => S.ui({ tool: "roi" })} title="Select region of interest (measures it)"><BoxSelect size={14} /></T>
        <span className="mx-1 h-4 w-px bg-border" />
        <T on={overlays.evidence} onClick={() => S.ui({ overlays: { ...overlays, evidence: !overlays.evidence } })} title="Evidence overlays (boxes, outlines, ROIs)">{overlays.evidence ? <Eye size={14} /> : <EyeOff size={14} />}</T>
        <T on={overlays.segmentation} onClick={() => S.ui({ overlays: { ...overlays, segmentation: !overlays.segmentation } })} title="Segmentation masks"><Layers size={14} /></T>
        <T on={overlays.heatmap} onClick={() => S.ui({ overlays: { ...overlays, heatmap: !overlays.heatmap } })} title="Local sharpness heatmap"><Waves size={14} /></T>
        <T on={overlays.labels} onClick={() => S.ui({ overlays: { ...overlays, labels: !overlays.labels } })} title="Labels"><ScanSearch size={14} /></T>
        <span className="mx-1 h-4 w-px bg-border" />
        <T on={compareMode === "slider"} onClick={toggleCompare} title="Before / after slider (raw vs processed or any two images)"><SplitSquareHorizontal size={14} /></T>
        {compareMode === "slider" && (
          <select className="h-7 max-w-36 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value={compareImage ?? ""} onChange={(e) => S.ui({ compareImage: e.target.value })} title="Left side of slider">
            {raws.map((i) => <option key={i.image_id} value={i.image_id}>{i.image_id} {i.kind === "processed" ? "(proc)" : ""}</option>)}
          </select>
        )}
        {children.length > 0 && (
          <select className="h-7 rounded border border-border bg-panel-2 px-1.5 text-[13px]" value="" onChange={(e) => e.target.value && S.ui({ selectedImage: e.target.value, followLatest: false })} title="Related raw/processed images">
            <option value="">raw ↔ processed…</option>{children.map((c) => <option key={c.image_id} value={c.image_id}>{c.image_id} {c.algorithm}</option>)}
          </select>
        )}
        <span className="mx-1 h-4 w-px bg-border" />
        <Button size="xs" variant="ghost" onClick={() => process("denoise_image", { method: "tv" })} title="Denoise (TV) → new processed image"><Wand2 size={12} />Denoise</Button>
        <Button size="xs" variant="ghost" onClick={() => process("enhance_contrast", { method: "clahe" })} title="CLAHE contrast → new processed image"><Sparkles size={12} />CLAHE</Button>
        <Button size="xs" variant="ghost" onClick={() => process("segment_cells")} title="Segment cells → mask overlay"><Layers size={12} />Segment</Button>
        <div className="ml-auto flex items-center gap-2 text-[13px] text-muted">
          <label className="flex items-center gap-1" title="Display gamma (display only — raw counts unchanged)">γ<input type="range" min={0.3} max={1} step={0.05} value={gamma} onChange={(e) => S.ui({ gamma: +e.target.value })} className="w-16 accent-cyan-400" /></label>
          <label className="flex items-center gap-1 cursor-pointer"><input type="checkbox" checked={S.autoContrast} onChange={(e) => S.ui({ autoContrast: e.target.checked })} />auto</label>
        </div>
      </div>

      {/* canvas */}
      <div ref={box} className="relative min-h-0 flex-1 select-none overflow-hidden bg-[#05070a]" onWheel={onWheel} onMouseDown={onDown} onMouseMove={onMove} onMouseUp={onUp} onMouseLeave={onUp} style={{ cursor: tool === "roi" ? "crosshair" : drag.current ? "grabbing" : "grab" }}>
        {!img && <div className="absolute inset-0 grid place-items-center text-muted"><div className="text-center"><ScanSearch className="mx-auto mb-2 opacity-50" size={36} /><div>No image yet.</div><div className="text-[13px]">Run a demo scenario or acquire an image from the Instrument tab.</div></div></div>}
        {img && (
          <div className="absolute left-0 top-0 origin-top-left" style={{ transform: `translate(${view.x}px,${view.y}px) scale(${view.k})`, width: W, height: H }}>
            <img src={imgUrl(img.image_id, gamma, hiScale)} draggable={false} style={imgStyle} alt={img.image_id} className="absolute left-0 top-0 max-w-none" />
            {cmp && <img src={imgUrl(cmp.image_id, gamma, hiScale)} draggable={false} style={{ ...imgStyle, clipPath: `inset(0 ${(1 - slider) * 100}% 0 0)` }} alt={cmp.image_id} className="absolute left-0 top-0 max-w-none" />}
            <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="absolute left-0 top-0 overflow-visible">
              <OverlayLayer items={visible} scale={view.k} selected={selectedEvidence} highlight={highlightEvidence} labels={overlays.labels} onSelect={(id) => S.selectEvidence(id)} />
              {(draft || roi) && <rect {...(draft ?? roi!)} fill="#22d3ee22" stroke="#22d3ee" strokeWidth={1.5 / view.k} strokeDasharray={`${5 / view.k}`} />}
              {cmp && <g data-handle="1"><line x1={slider * W} x2={slider * W} y1={0} y2={H} stroke="#fff" strokeWidth={1.5 / view.k} /><circle data-handle="1" cx={slider * W} cy={H / 2} r={11 / view.k} fill="#0a0d12" stroke="#fff" strokeWidth={1.5 / view.k} style={{ cursor: "ew-resize" }} onMouseDown={(e) => { e.stopPropagation(); drag.current = { slider: true }; }} /><text x={slider * W} y={H / 2 + 4 / view.k} textAnchor="middle" fontSize={11 / view.k} fill="#fff" pointerEvents="none">⇄</text></g>}
            </svg>
          </div>
        )}
        {img && (
          <>
            <div className="pointer-events-none absolute left-2 top-2 flex max-w-[70%] flex-wrap items-center gap-1.5 text-[13px]">
              <Badge variant="primary" className="mono">{img.image_id}</Badge>
              <Badge variant={img.kind === "raw" ? "default" : "violet"}>{img.kind === "raw" ? "raw" : `processed · ${img.algorithm}`}</Badge>
              <Badge>{img.channel}</Badge>
              <span className="mono rounded bg-black/60 px-1.5 py-0.5 text-muted">{img.instrument_parameters.beam_kv != null ? `${fmt(img.instrument_parameters.magnification, 0)}× · ${img.instrument_parameters.beam_kv} kV · ${img.instrument_parameters.beam_current_pa} pA · ${img.instrument_parameters.dwell_us} µs/px · z ${fmt(img.instrument_parameters.focus_um, 1)} · stig (${fmt(img.instrument_parameters.stig_x, 2)}, ${fmt(img.instrument_parameters.stig_y, 2)})` : `${img.instrument_parameters.objective}× · ${img.instrument_parameters.exposure_ms} ms · ${img.instrument_parameters.illumination_pct}% · z ${fmt(img.instrument_parameters.focus_um, 1)} µm`} · stage ({fmt(img.stage_um[0], 1)}, {fmt(img.stage_um[1], 1)}) µm · {timeStr(img.timestamp)}</span>
            </div>
            {cmp && <><div className="pointer-events-none absolute left-2 bottom-12 rounded bg-black/70 px-2 py-0.5 text-[13px] font-bold text-warn">◀ {cmp.image_id}{cmp.kind === "processed" ? " (processed)" : ""}</div><div className="pointer-events-none absolute right-2 bottom-12 rounded bg-black/70 px-2 py-0.5 text-[13px] font-bold text-primary">{img.image_id} ▶</div></>}
            <div className="pointer-events-none absolute bottom-3 left-1/2 flex -translate-x-1/2 flex-col items-center text-[14px] text-white" style={{ textShadow: "0 0 3px #000" }}>
              <div style={{ width: barPx }} className="h-1 border-x-2 border-b-2 border-white" /><span className="mono">{unitStr(barUm)}</span>
            </div>
            <div className="pointer-events-none absolute bottom-3 left-2 rounded bg-black/60 px-1.5 py-0.5 text-[14px] text-muted">FOV {fmt(img.fov_um[0], img.fov_um[0] < 10 ? 1 : 0)} µm · {fmt(img.pixel_size_um * 1000, img.pixel_size_um < 0.1 ? 1 : 0)} nm/px · {fmt(view.k, 2)}×</div>
          </>
        )}
        <Minimap />
      </div>
    </div>
  );
}
