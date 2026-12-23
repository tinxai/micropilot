"""API + WebSocket: experiment state survives frontend reconnection; REST controls work."""
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.platform import Platform
from app.schemas import ExecutionMode


@pytest.fixture
def client():
    plat = Platform(db_path=":memory:", mode=ExecutionMode.SIMULATION)
    with TestClient(create_app(plat)) as c:
        yield c, plat


def wait_done(c, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/state").json()
        if s["meta"]["status"] in ("completed", "failed", "stopped"):
            return s
        time.sleep(0.1)
    raise AssertionError("experiment did not finish")


def test_health_reports_demo_mode(client):
    c, _ = client
    h = c.get("/api/health").json()
    assert h["llm_enabled"] is False and h["physical_hardware_enabled"] is False and "deterministic" in h["mode"]


def test_state_survives_reconnection(client):
    c, plat = client
    with c.websocket_connect("/ws") as ws:
        snap0 = ws.receive_json()
        assert snap0["type"] == "snapshot"
        r = c.post("/api/experiments", json={"scenario": "blur", "mode": "simulation_autonomy"})
        assert r.status_code == 200
        first = ws.receive_json()                                       # switched -> fresh snapshot for the new experiment
        assert first["type"] == "snapshot"
    # ----- "frontend closes" while the experiment keeps running on the server
    final = wait_done(c)
    with c.websocket_connect("/ws") as ws2:
        snap = ws2.receive_json()["data"]
    assert snap["meta"]["experiment_id"] == final["meta"]["experiment_id"]
    assert snap["meta"]["status"] == "completed"
    assert len(snap["plan"]["steps"]) == len(final["plan"]["steps"]) > 0
    assert len(snap["images"]) == len(final["images"]) >= 2
    assert len(snap["events"]) == len(final["events"]) > 5
    assert len(snap["claims"]) == len(final["claims"]) > 0
    assert snap["report"] is not None
    assert {a["proposal_id"] for a in snap["proposals"]} == {a["proposal_id"] for a in final["proposals"]}


def test_progressive_event_streaming(client):
    c, _ = client
    seen = []
    with c.websocket_connect("/ws") as ws:
        ws.receive_json()
        c.post("/api/experiments", json={"scenario": "blur", "mode": "simulation_autonomy"})
        for _ in range(400):
            m = ws.receive_json()
            seen.append(m["type"])
            if m["type"] == "event" and m["data"]["event_type"] == "experiment_finished":
                break
    assert {"event", "proposal", "plan", "image", "evidence", "claim"} <= set(seen)


def test_image_endpoint_and_manual_control_and_blocking(client):
    c, plat = client
    r = c.post("/api/manual/capture_image", json={})
    assert r.json()["status"] == "COMPLETED"
    iid = r.json()["result"]["image_ids"][0]
    png = c.get(f"/api/images/{iid}.png")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert c.get(f"/api/images/{iid}/verify").json()["raw_intact"] is True
    bad = c.post("/api/manual/move_stage", json={"x": 5000, "y": 5})
    assert bad.json()["status"] == "BLOCKED"
    ok = c.post("/api/manual/set_exposure", json={"milliseconds": 80})
    assert ok.json()["status"] == "COMPLETED" and plat.adapter.exposure_ms == 80
    assert c.post("/api/manual/rm_rf", json={}).status_code == 400


def test_chat_launches_scenarios_and_answers(client):
    c, _ = client
    r = c.post("/api/chat", json={"text": "Why does this image look blurry, and how can we improve it?"}).json()
    assert r["kind"] == "launch" and r["scenario"] == "blur"
    s = wait_done(c)
    assert any(m["role"] == "assistant" for m in s["chat"])
    a = c.post("/api/chat", json={"text": "what did you find?"}).json()
    assert a["kind"] == "answer"
    s = c.get("/api/state").json()
    last = s["chat"][-1]
    assert last["refs"] and last["refs"][0]["type"] in ("claim", "evidence")


def test_tools_metrics_report_endpoints(client):
    c, _ = client
    c.post("/api/experiments", json={"scenario": "blur", "mode": "simulation_autonomy"})
    wait_done(c)
    m = c.get("/api/metrics").json()
    assert m["completed"] is True and m["unsafe_actions_executed"] == 0 and m["evidence_coverage"]["fraction"] == 1.0
    assert "markdown" in c.get("/api/report").json()
    assert c.get("/api/audit").json()["chain_valid"] is True
    assert any(not t["available"] for t in c.get("/api/tools").json())
