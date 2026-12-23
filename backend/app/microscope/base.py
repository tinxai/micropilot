"""Abstract microscope adapter. Real instruments implement this; physical control is disabled by default."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import numpy as np


class UnsupportedCapability(Exception):
    pass


class AcquisitionAborted(Exception):
    pass


@dataclass
class CaptureResult:
    image: np.ndarray                 # uint16 raw detector counts
    metadata: dict[str, Any] = field(default_factory=dict)


class MicroscopeAdapter(ABC):
    """All mutating methods MUST only be invoked by the CommandExecutor after safety validation."""
    name: str = "abstract"
    is_physical: bool = False

    @abstractmethod
    def get_instrument_state(self) -> dict[str, Any]: ...
    @abstractmethod
    def get_capabilities(self) -> dict[str, Any]: ...
    @abstractmethod
    async def move_stage(self, x: float, y: float) -> dict[str, Any]: ...
    @abstractmethod
    async def set_focus(self, z: float) -> dict[str, Any]: ...
    @abstractmethod
    async def autofocus(self) -> dict[str, Any]: ...
    @abstractmethod
    async def set_exposure(self, milliseconds: float) -> dict[str, Any]: ...
    @abstractmethod
    async def set_illumination(self, power: float) -> dict[str, Any]: ...
    @abstractmethod
    async def set_objective(self, magnification: int) -> dict[str, Any]: ...
    @abstractmethod
    async def capture_image(self) -> CaptureResult: ...
    @abstractmethod
    async def acquire_z_stack(self, z_start: float, z_end: float, n_slices: int) -> list[CaptureResult]: ...
    @abstractmethod
    async def acquire_spectrum(self) -> dict[str, Any]: ...
    @abstractmethod
    async def stop_acquisition(self) -> dict[str, Any]: ...
