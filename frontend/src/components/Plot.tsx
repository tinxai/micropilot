import { useEffect, useRef } from "react";
// @ts-ignore - plotly dist bundle has no per-module types
import Plotly from "plotly.js-dist-min";

const COLORS = ["#22d3ee", "#fbbf24", "#34d399", "#a78bfa", "#f87171"];
export function Plot({ title, traces, xTitle, yTitle, y2Title, onPoint }: { title: string; traces: any[]; xTitle?: string; yTitle?: string; y2Title?: string; onPoint?: (i: number) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const data = traces.map((t, i) => ({ ...t, type: t.type ?? "scatter", marker: { color: COLORS[i % 5], size: t.marker_size ?? 7 }, line: { color: COLORS[i % 5], width: 2 } }));
    const hasY2 = traces.some((t) => t.yaxis === "y2");
    Plotly.react(ref.current, data, {
      title: { text: title, font: { size: 12, color: "#e6edf3" }, x: 0.02 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0.25)", font: { color: "#8b98a8", size: 10 },
      margin: { l: 46, r: hasY2 ? 46 : 12, t: 30, b: 38 }, xaxis: { title: { text: xTitle }, gridcolor: "#1c2530", zerolinecolor: "#1c2530", type: traces[0]?.logx ? "log" : undefined },
      yaxis: { title: { text: yTitle }, gridcolor: "#1c2530", zerolinecolor: "#1c2530" }, ...(hasY2 ? { yaxis2: { title: { text: y2Title ?? "SNR" }, overlaying: "y", side: "right", gridcolor: "transparent" } } : {}),
      legend: { orientation: "h", y: -0.28, font: { size: 9 } }, hovermode: "closest",
    }, { displaylogo: false, responsive: true, displayModeBar: false });
    const el: any = ref.current;
    el.removeAllListeners?.("plotly_click");
    if (onPoint) el.on?.("plotly_click", (d: any) => onPoint(d.points[0].pointIndex));
  }, [title, traces, xTitle, yTitle, y2Title, onPoint]);
  useEffect(() => () => { if (ref.current) Plotly.purge(ref.current); }, []);
  return <div ref={ref} className="h-full min-h-[190px] w-full" />;
}
