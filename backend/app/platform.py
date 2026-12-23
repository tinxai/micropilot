"""Application context: one virtual microscope, one event hub, one database, and the current experiment."""
from __future__ import annotations

import asyncio

from .agents.safety_agent import SafetyAgent
from .config import DB_PATH
from .experiment import Experiment
from .hub import Hub
from .microscope.virtual import VirtualMicroscopeAdapter
from .schemas import ExecutionMode
from .store import Database


class Platform:
    def __init__(self, db_path=None, adapter=None, mode: ExecutionMode = ExecutionMode.SUPERVISED):
        self.db = Database(db_path or DB_PATH)
        self.hub = Hub()
        self.adapter = adapter or VirtualMicroscopeAdapter()
        self.adapter_lock = asyncio.Lock()
        self.safety_agent = SafetyAgent()
        self.default_mode = mode
        self.modality = getattr(self.adapter, 'modality', 'light')
        self.experiment = self.new_experiment("Manual session", "Manual microscope control", "manual", mode)
        self.orchestrators: dict[str, object] = {}

    def set_modality(self, modality: str):
        if self.experiment.status in ("running", "paused"):
            raise RuntimeError("an experiment is running; stop it first")
        if modality == "odmr":
            from .microscope.virtual_odmr import VirtualODMRAdapter
            self.adapter = VirtualODMRAdapter()
        elif modality == "sem":
            from .microscope.virtual_sem import VirtualSEMAdapter
            self.adapter = VirtualSEMAdapter()
        else:
            from .microscope.virtual import VirtualMicroscopeAdapter
            self.adapter = VirtualMicroscopeAdapter()
        self.modality = modality
        return self.new_experiment("Manual session", "Manual microscope control", "manual", self.default_mode)

    def new_experiment(self, name: str, objective: str, scenario: str, mode: ExecutionMode | None = None) -> Experiment:
        prev = getattr(self, "experiment", None)
        if prev is not None and prev.status in ("running", "paused"):
            raise RuntimeError("an experiment is already running; stop it first")
        exp = Experiment(self, name, objective, scenario, mode or self.default_mode)
        self.experiment = exp
        exp.db.put("experiment", exp.id, exp.id, exp.meta())
        exp.pub("experiment_switched", {"experiment_id": exp.id})
        return exp
