from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict


class VoiceModule(ABC):
    """LiveKit + LLM 모듈이 구현해야 하는 최소 계약."""

    @abstractmethod
    def connect(self) -> None:
        pass

    @abstractmethod
    def disconnect(self) -> None:
        pass

    @abstractmethod
    def status(self) -> Dict[str, Any]:
        pass


class DisabledVoiceModule(VoiceModule):
    def connect(self) -> None:
        raise RuntimeError("음성 모듈이 아직 구성되지 않았습니다.")

    def disconnect(self) -> None:
        return None

    def status(self) -> Dict[str, Any]:
        return {
            "status": "not_configured",
            "transport": "LiveKit",
            "agent": "LLM",
        }
