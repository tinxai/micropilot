import { X } from "lucide-react";
import { useStore } from "@/store";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";

const STEPS = [
  ["1", "Pick a scenario", "Click one on the left (or type a goal in the chat). Start with C: it shows the safety system."],
  ["2", "Watch the agents work", "The plan on the left updates live. The viewer in the middle highlights exactly what they are looking at."],
  ["3", "You decide", "When an action needs approval it appears on the right. Approve, Reject or Modify. Blocked actions can never be forced."],
  ["4", "Check the proof", "Claims tab: every finding links to its evidence. Timeline: expand any event. Report tab: export."],
];
export function Guide() {
  const open = useStore((s) => (s as any).guide); const ui = useStore((s) => s.ui); const notify = useStore((s) => s.notify);
  if (!open) return null;
  const close = () => { localStorage.setItem("mp-guide-seen", "1"); ui({ guide: false } as any); };
  const go = async () => { close(); try { await api("/api/experiments", { scenario: "clearest" }); } catch (e: any) { notify(e.message, "bad"); } };
  return (
    <div className="fixed inset-0 z-40 grid place-items-center bg-black/70 backdrop-blur-sm" onClick={close}>
      <div className="w-[760px] max-w-[92vw] rounded-2xl border border-border bg-panel p-8 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between"><div><div className="text-[30px] font-bold tracking-tight">Welcome to Micro<span className="text-primary">Pilot</span></div><div className="mt-1 text-[16px] text-muted">AI agents run a (simulated) microscope. You see everything and stay in control.</div></div><button onClick={close} className="cursor-pointer text-muted hover:text-foreground"><X size={22} /></button></div>
        <div className="mt-6 space-y-3">{STEPS.map(([n, t, d]) => <div key={n} className="flex gap-4 rounded-xl border border-border bg-panel-2/60 p-4"><div className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-primary/15 text-[17px] font-bold text-primary">{n}</div><div><div className="text-[17px] font-semibold">{t}</div><div className="text-[15px] text-muted">{d}</div></div></div>)}</div>
        <div className="mt-6 flex items-center justify-end gap-3"><span className="mr-auto text-[13px] text-muted">Reopen anytime with the “?” button. Everything runs locally on simulated data.</span><Button variant="secondary" onClick={close}>Explore myself</Button><Button onClick={go}>▶ Run the safety demo</Button></div>
      </div>
    </div>
  );
}
