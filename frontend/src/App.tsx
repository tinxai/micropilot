import { useEffect } from "react";
import { startWS } from "@/lib/api";
import { useStore } from "@/store";
import { TopBar } from "@/components/TopBar";
import { PlanPanel } from "@/components/PlanPanel";
import { ChatPanel } from "@/components/ChatPanel";
import { Viewer } from "@/components/Viewer";
import { SpectrumViewer } from "@/components/SpectrumViewer";
import { RightPanel } from "@/components/RightPanel";
import { BottomPanel } from "@/components/BottomPanel";
import { cn } from "@/lib/utils";
import { Guide } from "@/components/Guide";

export default function App() {
  useEffect(() => startWS(), []);
  const toast = useStore((s) => s.toast); const modality = useStore((s) => s.instrument?.modality); const has = useStore((s) => s.hasSnapshot);
  return (
    <div className="grid h-full" style={{ gridTemplateRows: "56px minmax(0,1fr) clamp(210px,31vh,320px)", gridTemplateColumns: "370px minmax(0,1fr) 480px" }}>
      <div className="col-span-3"><TopBar /></div>
      <aside className="flex min-h-0 flex-col border-r border-border bg-panel"><div className="min-h-0 flex-[3]"><PlanPanel /></div><div className="min-h-0 flex-[2]"><ChatPanel /></div></aside>
      <main className="min-h-0 min-w-0">{modality === "odmr" ? <SpectrumViewer /> : <Viewer />}</main>
      <aside className="min-h-0 border-l border-border"><RightPanel /></aside>
      <div className="col-span-3 min-h-0"><BottomPanel /></div>
      {!has && <div className="fixed inset-0 z-50 grid place-items-center bg-background/90 text-muted"><div className="text-center"><div className="mx-auto mb-3 h-8 w-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />Connecting to MicroPilot backend…<div className="mt-1 text-[13px]">start it with ./start.sh</div></div></div>}
      <Guide />
      {toast && <div className={cn("fixed bottom-6 left-1/2 z-50 max-w-xl -translate-x-1/2 rounded-md border px-3 py-2 text-[14px] shadow-xl", toast.kind === "bad" ? "border-bad/60 bg-[#2a1215] text-bad" : toast.kind === "ok" ? "border-ok/50 bg-[#0f2a1f] text-ok" : "border-border bg-panel-2")}>{toast.text}</div>}
    </div>
  );
}
