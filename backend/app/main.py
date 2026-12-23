"""FastAPI app: REST + WebSocket. State lives in the Platform/Experiment objects (survives frontend reconnects)."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config, intents, llm
from .platform import Platform
from .report import build_report, run_metrics
from .runtime import handle_chat, say, start_scenario
from .schemas import ExecutionMode
from .tools import registry as tools

log = logging.getLogger("micropilot")


def create_app(platform: Platform | None = None) -> FastAPI:
    app = FastAPI(title="MicroPilot", version="1.0")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    plat = platform or Platform()
    app.state.platform = plat

    def exp():
        return plat.experiment

    @app.get("/api/health")
    def health():
        return {"ok": True, "llm_enabled": llm.enabled(), "model": config.LLM_MODEL if llm.enabled() else None,
                "mode": "llm-assisted (tools remain deterministic)" if llm.enabled() else "deterministic demo mode (no API key needed)",
                "physical_hardware_enabled": config.ALLOW_PHYSICAL_HARDWARE, "adapter": plat.adapter.name}

    @app.get("/api/state")
    def state():
        return exp().snapshot()

    @app.get("/api/tools")
    def list_tools():
        return tools.listing()

    @app.get("/api/experiments")
    def experiments():
        return sorted(plat.db.experiments(), key=lambda e: -e["created"])

    @app.post("/api/experiments")
    async def create_experiment(body: dict = Body(...)):
        sc = body.get("scenario")
        if sc not in intents.SCENARIO_NAMES:
            raise HTTPException(400, f"unknown scenario; choose one of {list(intents.SCENARIO_NAMES)}")
        obj = body.get("objective") or {"odmr_find": "Find the magnetic resonances in this ODMR measurement and fit the bias field.",
                                        "odmr_power": "How does laser power affect the contrast, linewidth and sensitivity of the ODMR signal?",
                                        "odmr_safe": "Acquire the clearest possible ODMR spectrum without damaging the detector.", "sem_focus": "Why does this SEM image look soft and streaky, and how can we sharpen it?",
                                        "sem_dwell": "How does dwell time affect the noise and quality of this SEM image?",
                                        "sem_safe": "Acquire the clearest possible SEM image of this beam-sensitive sample.", "blur": "Why does this image look blurry, and how can we improve it?",
                                        "investigate": "Scan this sample, identify unusual cellular structures, and investigate suspicious regions.",
                                        "clearest": "Acquire the clearest possible image of this sample.",
                                        "sweep": "How does exposure time affect the quality of this image?"}[sc]
        if exp().status in ("running", "paused"):
            raise HTTPException(409, "an experiment is already running; stop it first")
        mode = ExecutionMode(body["mode"]) if body.get("mode") else None
        try:
            e = start_scenario(plat, sc, obj, mode)
        except RuntimeError as ex:
            raise HTTPException(409, str(ex))
        say(e, f"Researcher: {obj}", role="user")
        say(e, f"Starting **{intents.SCENARIO_NAMES[sc]}** in {e.mode.value.replace('_', ' ')} mode.")
        return {"experiment_id": e.id}

    @app.post("/api/modality")
    def modality(body: dict = Body(...)):
        m = body.get("modality")
        if m not in ("light", "sem", "odmr"):
            raise HTTPException(400, "modality must be 'light', 'sem' or 'odmr'")
        try:
            n = plat.set_modality(m)
        except RuntimeError as ex:
            raise HTTPException(409, str(ex))
        n.publish_instrument()
        return {"modality": m, "experiment_id": n.id}

    @app.post("/api/chat")
    async def chat(body: dict = Body(...)):
        return await handle_chat(plat, body.get("text", ""))

    @app.post("/api/experiment/pause")
    def pause():
        exp().pause(); return {"status": exp().status}

    @app.post("/api/experiment/resume")
    def resume():
        exp().resume(); return {"status": exp().status}

    @app.post("/api/experiment/stop")
    async def stop():
        e = exp()
        e.record_feedback("stop", "Researcher pressed STOP")
        await e.stop("researcher pressed stop")
        return {"status": e.status}

    @app.post("/api/mode")
    def set_mode(body: dict = Body(...)):
        m = ExecutionMode(body["mode"])
        plat.default_mode = m
        exp().set_mode(m)
        exp().audit("mode_change", None, {"mode": m.value})
        return {"mode": m.value}

    @app.post("/api/proposals/{pid}/decide")
    async def decide(pid: str, body: dict = Body(...)):
        e = exp()
        action = body.get("action")
        if action not in ("approve", "reject", "modify", "request_alternative"):
            raise HTTPException(400, "action must be approve|reject|modify|request_alternative")
        p = e.proposals.get(pid)
        if not p:
            raise HTTPException(404, "unknown proposal")
        e.record_feedback(f"proposal_{action}", f"Researcher {action} {pid}", {"proposal_id": pid, "args": body.get("args")})
        r = e.executor.decide(pid, action, body.get("args"))
        if not r.get("ok"):
            raise HTTPException(409, r.get("error"))
        return r

    @app.post("/api/manual/{tool}")
    async def manual(tool: str, body: dict = Body(default={})):
        """Researcher-initiated command. Still passes every hard safety check; no approval needed (human is the actor)."""
        e = exp()
        if tool not in ("move_stage", "set_focus", "set_exposure", "set_illumination", "set_objective", "set_gain", "autofocus",
                        "capture_image", "acquire_z_stack", "acquire_spectrum", "set_laser_power", "set_mw_power", "set_freq_range", "set_n_points", "set_point_dwell", "set_averages", "set_beam_voltage", "set_beam_current", "set_dwell_time", "set_magnification", "set_stigmation"):
            raise HTTPException(400, "unsupported manual tool")
        p = e.executor.make_proposal("human", tool, body, purpose="Manual control by researcher", step_id=None)
        p.title = p.title + " (manual)"
        await e.executor.submit(p, auto_approve=True)
        e.publish_instrument()
        return p.model_dump(mode="json")

    @app.get("/api/images/{image_id}.png")
    def image_png(image_id: str, lo: float = 0, hi: float = 4095, gamma: float = 0.5):
        e = exp()
        if image_id not in e.store.records or e.store.records[image_id].data_type != "image":
            raise HTTPException(404)
        return Response(e.store.png(image_id, lo, hi, gamma), media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/spectra/{sid}")
    def spectrum(sid: str):
        e = exp()
        r = e.store.records.get(sid)
        if r is None or r.data_type != "spectrum":
            raise HTTPException(404)
        a = e.store.get(sid)
        return {"spectrum_id": sid, "freq_ghz": a[0].tolist(), "counts": a[1].tolist(), "sigma": a[2].tolist(), "kind": r.kind, "label": r.label}

    @app.get("/api/images/{image_id}/verify")
    def verify(image_id: str):
        e = exp()
        return {"image_id": image_id, "raw_intact": e.store.verify(image_id), "sha256": e.store.records[image_id].sha256}

    @app.post("/api/process")
    async def process(body: dict = Body(...)):
        e = exp()
        t = body.get("tool")
        if t not in ("denoise_image", "enhance_contrast", "segment_cells", "assess_image_quality", "measure_objects", "detect_objects", "compare_images"):
            raise HTTPException(400, "unsupported processing tool")
        kw = {k: v for k, v in body.items() if k != "tool"}
        try:
            res = await tools.call(e, t, **kw)
        except KeyError as ex:
            raise HTTPException(404, str(ex))
        e.emit("analysis", "tool_result", f"On-demand {t} on {kw.get('image_id') or kw.get('image_id_a')}", "success",
               details={"tool_call": {"tool": t, "parameters": kw}, "tool_result": {k: v for k, v in res.items() if k not in ("objects",)}, "on_demand": True})
        if t == "segment_cells" and kw.get("image_id"):
            from .analysis import ops
            iid = kw["image_id"]
            m = await tools.call(e, "measure_objects", image_id=iid, include_contours=True)
            ev = e.make_evidence(iid, "mask", {"polygons": [{"object_id": o["object_id"], "points": o["contour_px"]} for o in m["objects"]]},
                                 f"Segmentation ({m['n_objects']} structures)", m["n_objects"], "objects", "segment_cells", style="info")
            res["evidence_id"] = ev.evidence_id
        return res

    @app.post("/api/roi")
    def roi(body: dict = Body(...)):
        """Researcher-selected region of interest: measured from the RAW array (never modified) and stored as evidence."""
        import numpy as np
        from .analysis import ops
        e = exp()
        iid = body.get("image_id")
        if iid not in e.store.records:
            raise HTTPException(404, "unknown image")
        a = e.store.get(iid)
        x, y, w, h = [int(round(body[k])) for k in ("x", "y", "w", "h")]
        x, y = max(0, x), max(0, y)
        sub = a[y:y + h, x:x + w].astype(float)
        if sub.size < 16:
            raise HTTPException(400, "region too small")
        noise = ops.estimate_noise(a)["noise_sigma_counts"]
        bg = float(np.percentile(a, 10))
        mean = float(sub.mean())
        snr = (mean - bg) / max(noise, 1e-6)
        ev = e.make_evidence(iid, "roi", {"x": x, "y": y, "w": w, "h": h, "label": "ROI"}, "Researcher ROI", round(mean, 1), "mean counts",
                             f"mean counts in region; local SNR=(mean-p10 background)/noise sigma = {snr:.1f}", kind="region", style="target", agent="human")
        return {"evidence_id": ev.evidence_id, "mean": mean, "std": float(sub.std()), "local_snr": snr,
                "saturated_pct": float((sub >= 4095).mean() * 100), "n_pixels": int(sub.size)}

    @app.get("/api/sample/overview.png")
    def overview():
        p = config.DATA_DIR / ("sem_sample_v1_overview.png" if getattr(plat.adapter, "modality", "light") == "sem" else "sample_v2_overview.png")
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    @app.get("/api/report")
    def report():
        return build_report(exp())

    @app.get("/api/metrics")
    def metrics():
        return run_metrics(exp())

    @app.get("/api/audit")
    def audit():
        return {"rows": plat.db.audit_rows(exp().id), "chain_valid": plat.db.verify_audit_chain()}

    @app.post("/api/new-session")
    async def new_session():
        e = exp()
        if e.status in ("running", "paused"):
            await e.stop("new session requested")
        plat.adapter.reset()
        n = plat.new_experiment("Manual session", "Manual microscope control", "manual", plat.default_mode)
        n.publish_instrument()
        return {"experiment_id": n.id}

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        q = plat.hub.subscribe()
        try:
            snap = exp().snapshot()            # built synchronously after subscribing: no gap, client dedupes by seq
            await sock.send_text(json.dumps({"type": "snapshot", "seq": snap["seq"], "data": snap}, default=str))
            while True:
                msg = await q.get()
                if msg["type"] == "experiment_switched":
                    snap = exp().snapshot()
                    await sock.send_text(json.dumps({"type": "snapshot", "seq": snap["seq"], "data": snap}, default=str))
                    continue
                await sock.send_text(json.dumps(msg, default=str))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            plat.hub.unsubscribe(q)

    dist = config.ROOT / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app

