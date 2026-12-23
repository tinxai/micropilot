import { create } from "zustand";
import type { AgentEvent, AuditRow, Budget, ChatMsg, Chart, Claim, Evidence, ImageRec, Instrument, Meta, Plan, Proposal } from "@/lib/types";

export interface Snapshot {
  meta: Meta; seq: number; plan: Plan; instrument: Instrument; capabilities: any; budget: Budget; images: ImageRec[]; evidence: Evidence[]; claims: Claim[];
  proposals: Proposal[]; events: AgentEvent[]; feedback: any[]; chat: ChatMsg[]; charts: Chart[]; agents: Record<string, { state: string; activity: string }>;
  audit: AuditRow[]; report: any; observations: string[];
}
const byId = <T,>(arr: T[], key: keyof T) => Object.fromEntries(arr.map((x) => [x[key] as string, x])) as Record<string, T>;

interface UI {
  selectedImage: string | null; compareImage: string | null; compareMode: "off" | "slider"; selectedEvidence: string | null; highlightEvidence: string[];
  selectedProposal: string | null; rightTab: string; bottomTab: string; overlays: Record<string, boolean>; gamma: number; autoContrast: boolean; followLatest: boolean;
  tool: "pan" | "roi"; guide: boolean; roi: { x: number; y: number; w: number; h: number } | null; toast: { text: string; kind: "ok" | "bad" | "info" } | null;
}
interface S extends UI {
  connected: boolean; hasSnapshot: boolean; seq: number;
  meta: Meta | null; plan: Plan | null; instrument: Instrument | null; capabilities: any; budget: Budget | null;
  images: Record<string, ImageRec>; imageOrder: string[]; evidence: Record<string, Evidence>; claims: Record<string, Claim>; proposals: Record<string, Proposal>;
  events: AgentEvent[]; feedback: any[]; chat: ChatMsg[]; charts: Record<string, Chart>; agents: Record<string, { state: string; activity: string }>; audit: AuditRow[]; report: any;
  planFlash: number;
  setConnected: (b: boolean) => void; apply: (msg: any) => void; ui: (p: Partial<UI>) => void; selectEvidence: (id: string | null) => void; selectClaim: (id: string) => void;
  notify: (text: string, kind?: "ok" | "bad" | "info") => void;
}

export const useStore = create<S>((set, get) => ({
  connected: false, hasSnapshot: false, seq: 0, meta: null, plan: null, instrument: null, capabilities: null, budget: null, images: {}, imageOrder: [], evidence: {}, claims: {}, proposals: {},
  events: [], feedback: [], chat: [], charts: {}, agents: {}, audit: [], report: null, planFlash: 0,
  selectedImage: null, compareImage: null, compareMode: "off", selectedEvidence: null, highlightEvidence: [], selectedProposal: null, rightTab: "decision", bottomTab: "instrument",
  overlays: { evidence: true, segmentation: true, heatmap: true, labels: true }, gamma: 0.6, autoContrast: true, followLatest: true, tool: "pan", guide: localStorage.getItem("mp-guide-seen") !== "1", roi: null, toast: null,
  setConnected: (b) => set({ connected: b }),
  ui: (p) => set(p as any),
  notify: (text, kind = "info") => { set({ toast: { text, kind } }); setTimeout(() => get().toast?.text === text && set({ toast: null }), 6000); },
  selectEvidence: (id) => {
    const ev = id ? get().evidence[id] : null;
    const upd: Partial<UI> = { selectedEvidence: id, highlightEvidence: id ? [id] : [] };
    if (ev && get().images[ev.data_id] && (ev.coordinate_system === "image_px" || ev.coordinate_system === "freq_ghz")) { upd.selectedImage = ev.data_id; upd.followLatest = false; }
    set(upd as any);
  },
  selectClaim: (id) => {
    const c = get().claims[id]; if (!c) return;
    const first = c.evidence_ids.map((e) => get().evidence[e]).find((e) => e && get().images[e.data_id] && (e.coordinate_system === "image_px" || e.coordinate_system === "freq_ghz"));
    const upd: Partial<UI> = { highlightEvidence: c.evidence_ids, selectedEvidence: c.evidence_ids[0] ?? null, rightTab: "claims" };
    if (first) { upd.selectedImage = first.data_id; upd.followLatest = false; }
    // before/after comparisons: open the slider automatically
    const cmp = c.evidence_ids.map((e) => get().evidence[e]).find((e) => e?.coordinates?.before_image_id);
    if (cmp) { upd.compareImage = cmp.coordinates.before_image_id; upd.selectedImage = cmp.coordinates.after_image_id; upd.compareMode = "slider"; }
    set(upd as any);
  },
  apply: (m) => {
    const s = get();
    switch (m.type) {
      case "snapshot": {
        const d = m.data as Snapshot;
        const imgs = byId(d.images, "image_id");
        const order = d.images.map((i) => i.image_id);
        const newExp = s.meta?.experiment_id !== d.meta.experiment_id;
        const latestRaw = [...d.images].reverse().find((i) => i.kind === "raw");
        set({
          hasSnapshot: true, seq: m.seq, meta: d.meta, plan: d.plan, instrument: d.instrument, capabilities: d.capabilities, budget: d.budget, images: imgs, imageOrder: order,
          evidence: byId(d.evidence, "evidence_id"), claims: byId(d.claims, "claim_id"), proposals: byId(d.proposals, "proposal_id"), events: d.events, feedback: d.feedback, chat: d.chat,
          charts: byId(d.charts ?? [], "chart_id"), agents: d.agents, audit: d.audit, report: d.report,
          ...(newExp ? { selectedImage: latestRaw?.image_id ?? null, compareImage: null, compareMode: "off", selectedEvidence: null, highlightEvidence: [], selectedProposal: null, followLatest: true } : {}),
          ...(!newExp && !get().selectedImage ? { selectedImage: latestRaw?.image_id ?? null } : {}),
        } as any);
        return;
      }
      case "event": set({ events: [...s.events.filter((e) => e.event_id !== m.data.event_id), m.data] }); break;
      case "proposal": {
        const p = m.data as Proposal;
        const upd: any = { proposals: { ...s.proposals, [p.proposal_id]: p } };
        if (["WAITING_FOR_APPROVAL", "BLOCKED"].includes(p.status) && s.selectedProposal !== p.proposal_id) { upd.selectedProposal = p.proposal_id; upd.rightTab = "decision"; if (p.target_roi_evidence_id) { upd.highlightEvidence = [p.target_roi_evidence_id, ...p.evidence_ids]; } }
        set(upd); break;
      }
      case "plan": {
        const changed = s.plan && m.data.version !== s.plan.version;
        set({ plan: m.data, planFlash: changed ? Date.now() : s.planFlash }); break;
      }
      case "instrument": set({ instrument: m.data.state, budget: m.data.budget }); break;
      case "image": {
        const r = m.data as ImageRec;
        const isNew = !s.images[r.image_id];
        const upd: any = { images: { ...s.images, [r.image_id]: r }, imageOrder: isNew ? [...s.imageOrder, r.image_id] : s.imageOrder };
        if (isNew && s.followLatest && r.kind === "raw" && r.series !== "focus-scan") upd.selectedImage = r.image_id;
        set(upd); break;
      }
      case "evidence": set({ evidence: { ...s.evidence, [m.data.evidence_id]: m.data } }); break;
      case "claim": set({ claims: { ...s.claims, [m.data.claim_id]: m.data } }); break;
      case "experiment": set({ meta: m.data }); break;
      case "agent_status": set({ agents: { ...s.agents, [m.data.agent]: { state: m.data.state, activity: m.data.activity } } }); break;
      case "chart": set({ charts: { ...s.charts, [m.data.chart_id]: m.data }, bottomTab: s.bottomTab === "instrument" ? "plots" : s.bottomTab }); break;
      case "chat": set({ chat: [...s.chat.filter((c) => c.id !== m.data.id), m.data] }); break;
      case "feedback": set({ feedback: [...s.feedback, m.data] }); break;
      case "audit": set({ audit: [...s.audit, m.data] }); break;
      case "report": set({ report: m.data }); break;
      case "focus_compare": set({ compareImage: m.data.before, selectedImage: m.data.after, compareMode: "slider", followLatest: false }); break;
      default: break;
    }
    set({ seq: Math.max(get().seq, m.seq ?? 0) });
  },
}));
