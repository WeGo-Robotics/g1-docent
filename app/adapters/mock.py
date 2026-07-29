from __future__ import annotations

import math
import random
import threading
import time
from pathlib import Path
from typing import Any, Dict

from .base import SlamAdapter
from ..models import Pose, StateStore


class MockSlamAdapter(SlamAdapter):
    def __init__(self, store: StateStore):
        self.store = store
        self._running = False
        self._thread = None
        self._mapping_started_at = None
        self._velocity = [0.0, 0.0, 0.0]
        self._velocity_until = 0.0
        self._goal = None
        self._paused = False
        self._rng = random.Random(42)

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

        def apply(state):
            state.connection = "online"
            for topic in state.topics.values():
                topic["status"] = "simulated"

        self.store.update(apply)
        self.store.event("info", "SYSTEM", "시뮬레이션 어댑터가 연결되었습니다.")

    def close(self) -> None:
        self._running = False

    def _result(self, action: str) -> Dict[str, Any]:
        return {"code": 0, "data": {"action": action, "mode": "mock"}}

    def start_mapping(self) -> Dict[str, Any]:
        self._mapping_started_at = time.monotonic()
        self._goal = None

        def apply(state):
            state.phase = "mapping"
            state.phase_label = "매핑 중"
            state.map_name = None
            state.map_points.clear()
            state.trajectory.clear()
            state.metrics["mapping_started_ms"] = int(time.time() * 1000)
            state.metrics["mapping_seconds"] = 0
            state.metrics["distance_m"] = 0.0
            state.navigation.update(
                {"status": "idle", "is_arrived": False, "target": None}
            )
            state.topics["points"]["name"] = "/unitree/slam_mapping/points"
            state.topics["odom"]["name"] = "/unitree/slam_mapping/odom"

        self.store.update(apply)
        return self._result("start_mapping")

    def save_map(self, path: str) -> Dict[str, Any]:
        map_path = Path(path)
        map_path.parent.mkdir(parents=True, exist_ok=True)
        map_path.write_text(
            "\n".join(
                (
                    "# .PCD v0.7 - Point Cloud Data file format",
                    "VERSION 0.7",
                    "FIELDS x y z",
                    "SIZE 4 4 4",
                    "TYPE F F F",
                    "COUNT 1 1 1",
                    "WIDTH 0",
                    "HEIGHT 1",
                    "VIEWPOINT 0 0 0 1 0 0 0",
                    "POINTS 0",
                    "DATA ascii",
                    "",
                )
            ),
            encoding="ascii",
        )

        def apply(state):
            state.phase = "map_saved"
            state.phase_label = "맵 저장됨"
            state.map_name = map_path.stem

        self.store.update(apply)
        return self._result("save_map")

    def relocate(self, path: str, pose: Dict[str, float]) -> Dict[str, Any]:
        def apply(state):
            state.phase = "localized"
            state.phase_label = "위치 추정 완료"
            state.map_name = Path(path).stem
            state.robot_pose = Pose(
                pose.get("x", 0.0),
                pose.get("y", 0.0),
                0.0,
                pose.get("yaw", 0.0),
            )
            state.topics["points"]["name"] = (
                "/unitree/slam_relocation/global_map"
            )
            state.topics["odom"]["name"] = "/unitree/slam_relocation/odom"

        self.store.update(apply)
        return self._result("relocate")

    def navigate(self, pose: Dict[str, float]) -> Dict[str, Any]:
        self._goal = {
            "x": float(pose["x"]),
            "y": float(pose["y"]),
            "yaw": float(pose.get("yaw", 0.0)),
        }
        self._paused = False

        def apply(state):
            state.phase = "navigating"
            state.phase_label = "목적지로 이동 중"
            state.goal = dict(self._goal)
            state.navigation.update(
                {
                    "status": "moving",
                    "is_arrived": False,
                    "target": dict(self._goal),
                }
            )

        self.store.update(apply)
        return self._result("navigate")

    def pause_navigation(self) -> Dict[str, Any]:
        self._paused = True

        def apply(state):
            state.phase = "paused"
            state.phase_label = "이동 일시정지"
            state.navigation["status"] = "paused"

        self.store.update(apply)
        return self._result("pause")

    def resume_navigation(self) -> Dict[str, Any]:
        self._paused = False

        def apply(state):
            state.phase = "navigating"
            state.phase_label = "목적지로 이동 중"
            state.navigation["status"] = "moving"

        self.store.update(apply)
        return self._result("resume")

    def stop_slam(self) -> Dict[str, Any]:
        self._goal = None
        self._velocity = [0.0, 0.0, 0.0]

        def apply(state):
            state.phase = "idle"
            state.phase_label = "SLAM 종료"
            state.navigation["status"] = "idle"

        self.store.update(apply)
        return self._result("stop_slam")

    def teleop(
        self, vx: float, vy: float, omega: float, duration: float
    ) -> Dict[str, Any]:
        self._velocity = [vx, vy, omega]
        self._velocity_until = time.monotonic() + duration
        return self._result("teleop")

    def stop_motion(self) -> Dict[str, Any]:
        self._velocity = [0.0, 0.0, 0.0]
        self._velocity_until = 0.0
        return self._result("stop_motion")

    def _loop(self) -> None:
        previous = time.monotonic()
        while self._running:
            current = time.monotonic()
            dt = min(current - previous, 0.1)
            previous = current
            snapshot = self.store.snapshot()
            pose = snapshot["robot_pose"]

            vx, vy, omega = self._velocity
            if current > self._velocity_until:
                vx = vy = omega = 0.0

            if self._goal and not self._paused:
                dx = self._goal["x"] - pose["x"]
                dy = self._goal["y"] - pose["y"]
                distance = math.hypot(dx, dy)
                if distance < 0.08:
                    self._goal = None

                    def arrived(state):
                        state.robot_pose.yaw = state.goal.get("yaw", 0.0)
                        state.phase = "arrived"
                        state.phase_label = "목적지 도착"
                        state.navigation.update(
                            {"status": "arrived", "is_arrived": True}
                        )

                    self.store.update(arrived)
                    self.store.event(
                        "success", "NAV", "시뮬레이션 목적지에 도착했습니다."
                    )
                else:
                    vx = min(0.45, distance) * dx / distance
                    vy = min(0.45, distance) * dy / distance
                    pose["yaw"] = math.atan2(dy, dx)

            cos_yaw = math.cos(pose["yaw"])
            sin_yaw = math.sin(pose["yaw"])
            next_x = pose["x"] + (vx * cos_yaw - vy * sin_yaw) * dt
            next_y = pose["y"] + (vx * sin_yaw + vy * cos_yaw) * dt
            next_yaw = pose["yaw"] + omega * dt

            def update_state(state):
                old_x, old_y = state.robot_pose.x, state.robot_pose.y
                state.robot_pose = Pose(next_x, next_y, 0.0, next_yaw)
                moved = math.hypot(next_x - old_x, next_y - old_y)
                if moved > 0.001:
                    state.metrics["distance_m"] += moved
                    state.trajectory.append(
                        [round(next_x, 3), round(next_y, 3)]
                    )
                if state.phase == "mapping":
                    self._add_mock_scan(state)
                    if self._mapping_started_at:
                        state.metrics["mapping_seconds"] = int(
                            current - self._mapping_started_at
                        )

            self.store.update(update_state)
            time.sleep(0.05)

    def _add_mock_scan(self, state) -> None:
        if len(state.map_points) >= 4500:
            return
        x, y = state.robot_pose.x, state.robot_pose.y
        points = []
        for _ in range(10):
            angle = self._rng.random() * math.tau
            radius = 1.4 + self._rng.random() * 3.8
            wall_x = round(x + math.cos(angle) * radius, 2)
            wall_y = round(y + math.sin(angle) * radius, 2)
            height = round(0.05 + self._rng.random() * 2.35, 2)
            points.append([wall_x, wall_y, height])
        state.map_points.extend(points)
        state.metrics["points"] = len(state.map_points)
