"""Artifact store (raw data is immutable) + SQLite persistence for experiment history and audit log."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import DB_PATH, RUNS_DIR
from .schemas import ImageRecord


def sha256_array(a: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()


class Database:
    """Tiny JSON-document persistence layer. Audit rows are hash-chained (tamper-evident, append-only)."""

    def __init__(self, path: Path | str = DB_PATH):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS docs(kind TEXT, id TEXT, experiment_id TEXT, json TEXT, PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, experiment_id TEXT, ts REAL,
                kind TEXT, proposal_id TEXT, json TEXT, prev_hash TEXT, hash TEXT);
            CREATE TABLE IF NOT EXISTS messages(seq INTEGER, experiment_id TEXT, json TEXT);
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
            """)

    def put(self, kind: str, id_: str, experiment_id: str, obj: Any):
        data = obj.model_dump_json() if hasattr(obj, "model_dump_json") else json.dumps(obj, default=str)
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (kind, id_, experiment_id, data))
            self.conn.commit()

    def list(self, kind: str, experiment_id: str | None = None) -> list[dict]:
        q, a = "SELECT json FROM docs WHERE kind=?", [kind]
        if experiment_id:
            q += " AND experiment_id=?"
            a.append(experiment_id)
        with self.lock:
            return [json.loads(r[0]) for r in self.conn.execute(q, a).fetchall()]

    def audit(self, experiment_id: str, kind: str, proposal_id: str | None, payload: dict, ts: float) -> dict:
        body = json.dumps(payload, sort_keys=True, default=str)
        with self.lock:
            row = self.conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = row[0] if row else "GENESIS"
            h = hashlib.sha256((prev + experiment_id + kind + str(proposal_id) + body).encode()).hexdigest()
            cur = self.conn.execute(
                "INSERT INTO audit(experiment_id,ts,kind,proposal_id,json,prev_hash,hash) VALUES(?,?,?,?,?,?,?)",
                (experiment_id, ts, kind, proposal_id, body, prev, h))
            self.conn.commit()
            return {"seq": cur.lastrowid, "kind": kind, "proposal_id": proposal_id, "ts": ts, "hash": h[:16],
                    "payload": payload}

    def audit_rows(self, experiment_id: str) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT seq,ts,kind,proposal_id,json,prev_hash,hash FROM audit WHERE experiment_id=? ORDER BY seq",
                                     (experiment_id,)).fetchall()
        return [{"seq": r[0], "ts": r[1], "kind": r[2], "proposal_id": r[3], "payload": json.loads(r[4]),
                 "prev_hash": r[5], "hash": r[6]} for r in rows]

    def verify_audit_chain(self) -> bool:
        with self.lock:
            rows = self.conn.execute("SELECT experiment_id,kind,proposal_id,json,prev_hash,hash FROM audit ORDER BY seq").fetchall()
        prev = "GENESIS"
        for e, k, p, j, ph, h in rows:
            if ph != prev or hashlib.sha256((prev + e + k + str(p) + j).encode()).hexdigest() != h:
                return False
            prev = h
        return True

    def experiments(self) -> list[dict]:
        return self.list("experiment")


class ArtifactStore:
    """Per-experiment artifact directory. Raw arrays are write-once, hashed, and served read-only."""

    def __init__(self, experiment_id: str, root: Path | None = None):
        self.dir = (root or RUNS_DIR) / experiment_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self._arrays: dict[str, np.ndarray] = {}
        self.records: dict[str, ImageRecord] = {}
        self._counter = 0

    def next_spectrum_id(self) -> str:
        self._scounter = getattr(self, "_scounter", 0) + 1
        return f"SPEC-{self._scounter:03d}"

    def next_image_id(self) -> str:
        self._counter += 1
        return f"IMG-{self._counter:03d}"

    def save_image(self, rec: ImageRecord, array: np.ndarray) -> ImageRecord:
        if rec.image_id in self._arrays:
            raise ValueError(f"image {rec.image_id} already exists (raw data is immutable)")
        arr = np.array(array, copy=True)
        rec.sha256 = sha256_array(arr)
        rec.shape = list(arr.shape)
        rec.artifact_id = f"ART-{rec.image_id}"
        rec.shape = list(arr.shape)
        np.save(self.dir / f"{rec.image_id}.npy", arr)
        arr.setflags(write=False)
        self._arrays[rec.image_id] = arr
        self.records[rec.image_id] = rec
        return rec

    def get(self, image_id: str) -> np.ndarray:
        return self._arrays[image_id]

    def verify(self, image_id: str) -> bool:
        return sha256_array(self._arrays[image_id]) == self.records[image_id].sha256

    def save_aux(self, name: str, array: np.ndarray) -> str:
        np.save(self.dir / f"{name}.npy", array)
        return f"ART-{name}"

    def png(self, image_id: str, lo: float = 0, hi: float = 4095, gamma: float = 1.0) -> bytes:
        a = self._arrays[image_id].astype(np.float32)
        n = np.clip((a - lo) / max(hi - lo, 1), 0, 1) ** gamma
        ok, buf = cv2.imencode(".png", (n * 255).astype(np.uint8))
        return buf.tobytes()
