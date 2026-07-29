from __future__ import annotations

import copy
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Pose:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    yaw: float = 0.0

    def to_dict(self) -> Dict[str, float]:
        return {
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "z": round(self.z, 4),
            "yaw": round(self.yaw, 4),
        }


@dataclass
class SpatialState:
    runtime_mode: str = "mock"
    connection: str = "connecting"
    phase: str = "idle"
    phase_label: str = "대기"
    map_name: Optional[str] = None
    map_points: List[List[float]] = field(default_factory=list)
    robot_pose: Pose = field(default_factory=Pose)
    trajectory: Deque[List[float]] = field(
        default_factory=lambda: deque(maxlen=1200)
    )
    goal: Optional[Dict[str, float]] = None
    waypoints: List[Dict[str, Any]] = field(default_factory=list)
    saved_maps: List[Dict[str, Any]] = field(default_factory=list)
    navigation: Dict[str, Any] = field(
        default_factory=lambda: {
            "status": "idle",
            "is_arrived": False,
            "target": None,
        }
    )
    metrics: Dict[str, Any] = field(
        default_factory=lambda: {
            "points": 0,
            "distance_m": 0.0,
            "mapping_seconds": 0,
            "mapping_started_ms": None,
            "last_update_ms": now_ms(),
            "ros_bridge": "offline",
            "slam_service_version": None,
        }
    )
    topics: Dict[str, Dict[str, Any]] = field(
        default_factory=lambda: {
            "slam_info": {"name": "rt/slam_info", "status": "waiting"},
            "slam_key_info": {"name": "rt/slam_key_info", "status": "waiting"},
            "points": {
                "name": "/unitree/slam_mapping/points",
                "status": "waiting",
            },
            "odom": {
                "name": "/unitree/slam_mapping/odom",
                "status": "waiting",
            },
        }
    )
    voice: Dict[str, Any] = field(
        default_factory=lambda: {
            "status": "not_configured",
            "transport": "LiveKit",
            "agent": "LLM",
            "message": "SLAM & Navigation 안정화 후 연결",
        }
    )
    events: Deque[Dict[str, Any]] = field(
        default_factory=lambda: deque(maxlen=100)
    )


class StateStore:
    def __init__(self, runtime_mode: str):
        self._state = SpatialState(runtime_mode=runtime_mode)
        self._lock = threading.RLock()

    def update(self, fn) -> None:
        with self._lock:
            fn(self._state)
            self._state.metrics["last_update_ms"] = now_ms()

    def event(self, level: str, source: str, message: str) -> None:
        def apply(state: SpatialState) -> None:
            state.events.appendleft(
                {
                    "id": f"{now_ms()}-{len(state.events)}",
                    "time_ms": now_ms(),
                    "level": level,
                    "source": source,
                    "message": message,
                }
            )

        self.update(apply)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            state = self._state
            metrics = copy.deepcopy(state.metrics)
            if state.phase == "mapping" and metrics.get("mapping_started_ms"):
                metrics["mapping_seconds"] = max(
                    0, (now_ms() - metrics["mapping_started_ms"]) // 1000
                )
            return {
                "runtime_mode": state.runtime_mode,
                "connection": state.connection,
                "phase": state.phase,
                "phase_label": state.phase_label,
                "map_name": state.map_name,
                "map_points": copy.deepcopy(state.map_points),
                "robot_pose": state.robot_pose.to_dict(),
                "trajectory": list(state.trajectory),
                "goal": copy.deepcopy(state.goal),
                "waypoints": copy.deepcopy(state.waypoints),
                "saved_maps": copy.deepcopy(state.saved_maps),
                "navigation": copy.deepcopy(state.navigation),
                "metrics": metrics,
                "topics": copy.deepcopy(state.topics),
                "voice": copy.deepcopy(state.voice),
                "events": list(state.events),
                "server_time_ms": now_ms(),
            }
