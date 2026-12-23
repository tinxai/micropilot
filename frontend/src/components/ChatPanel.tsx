import { useEffect, useRef, useState } from "react";
import { Send, User, Sparkles } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { SectionTitle } from "@/components/ui/card";
import { ClaimRef, EvidenceChip, ImageChip, RichText } from "@/components/common";
import { cn } from "@/lib/utils";

const QUICK = ["Do not increase illumination.", "Use a lower exposure.", "Investigate the region on the left instead.", "Skip segmentation and acquire another image.", "Stop the experiment and explain the findings so far.", "What did you find?"];

export function ChatPanel() {
  const chat = useStore((s) => s.chat); const status = useStore((s) => s.meta?.status); const notify = useStore((s) => s.notify);
  const [text, setText] = useState(""); const [busy, setBusy] = useState(false); const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: "smooth" }); }, [chat.length]);
  const running = status === "running" || status === "paused";
  const send = async (t = text) => { if (!t.trim()) return; setBusy(true); setText(""); try { await api("/api/chat", { text: t }); } catch (e: any) { notify(e.message, "bad"); } finally { setBusy(false); } };
  return (
    <div className="flex h-full min-h-0 flex-col border-t border-border">
      <SectionTitle>Researcher ↔ agents</SectionTitle>
      <div ref={ref} className="min-h-0 flex-1 space-y-2 overflow-auto px-3 pb-2">
        {chat.length === 0 && <div className="rounded border border-dashed border-border p-2 text-[13px] text-muted">Ask a question or launch an experiment in natural language. While an experiment runs, you can redirect it — the planner re-evaluates the remaining plan.</div>}
        {chat.map((m) => (
          <div key={m.id} className={cn("flex gap-2", m.role === "user" && "flex-row-reverse")}>
            <div className={cn("mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full", m.role === "user" ? "bg-primary/20 text-primary" : "bg-violet/20 text-violet")}>{m.role === "user" ? <User size={11} /> : <Sparkles size={11} />}</div>
            <div className={cn("max-w-[88%] whitespace-pre-wrap rounded-lg px-2.5 py-1.5 text-[14px] leading-snug", m.role === "user" ? "bg-primary/15" : "bg-panel-2")}>
              <RichText text={m.text} />
              {m.refs?.length > 0 && <div className="mt-1.5 flex flex-wrap gap-1">{m.refs.map((r, i) => r.type === "evidence" ? <EvidenceChip key={i} id={r.id} /> : r.type === "claim" ? <ClaimRef key={i} id={r.id} /> : <ImageChip key={i} id={r.id} />)}</div>}
            </div>
          </div>
        ))}
      </div>
      <div className="flex gap-1 overflow-x-auto px-3 pb-1.5">{QUICK.filter((q) => (running ? true : q.startsWith("What"))).map((q) => <button key={q} onClick={() => send(q)} className="shrink-0 cursor-pointer rounded-full border border-border px-2 py-0.5 text-[14px] text-muted hover:border-primary hover:text-primary">{q}</button>)}</div>
      <div className="flex gap-1.5 border-t border-border p-2">
        <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} placeholder={running ? "Intervene: “Use a lower exposure”…" : "Ask or launch an experiment…"} className="h-8 min-w-0 flex-1 rounded-md border border-border bg-black/30 px-2.5 text-[14px] outline-none focus:border-primary" />
        <Button size="icon" className="h-8 w-8" disabled={busy || !text.trim()} onClick={() => send()}><Send size={14} /></Button>
      </div>
    </div>
  );
}
