import { useStore } from "@/store";

export async function api<T = any>(path: string, body?: any, method = "POST"): Promise<T> {
  const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail ?? r.statusText);
  return j;
}

export function startWS() {
  let ws: WebSocket | null = null; let retry = 0; let stopped = false;
  const open = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { retry = 0; useStore.getState().setConnected(true); };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      // after a snapshot, ignore replayed messages older than it (the server subscribes before snapshotting, so none are lost)
      if (m.type !== "snapshot" && m.seq && m.seq <= useStore.getState().seq) return;
      useStore.getState().apply(m);
    };
    ws.onclose = () => { useStore.getState().setConnected(false); if (!stopped) setTimeout(open, Math.min(4000, 400 * 2 ** retry++)); };
    ws.onerror = () => ws?.close();
  };
  open();
  return () => { stopped = true; ws?.close(); };
}

export const imgUrl = (id: string, gamma = 0.5, hi = 4095) => `/api/images/${id}.png?gamma=${gamma}&hi=${hi}`;
