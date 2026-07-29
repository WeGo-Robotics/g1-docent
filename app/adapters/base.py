from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict


class SlamAdapter(ABC):
    @abstractmethod
    def start(self) -> None:
        pass

    @abstractmethod
    def close(self) -> None:
        pass

    @abstractmethod
    def start_mapping(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    def save_map(self, path: str) -> Dict[str, Any]:
        pass

    @abstractmethod
    def relocate(self, path: str, pose: Dict[str, float]) -> Dict[str, Any]:
        pass

    @abstractmethod
    def navigate(self, pose: Dict[str, float]) -> Dict[str, Any]:
        pass

    @abstractmethod
    def pause_navigation(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    def resume_navigation(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    def stop_slam(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    def teleop(
        self, vx: float, vy: float, omega: float, duration: float
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    def stop_motion(self) -> Dict[str, Any]:
        pass
