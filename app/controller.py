from __future__ import annotations

import json
import math
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict

from .models import Pose, StateStore


MAP_NAME = re.compile(r"^[a-zA-Z0-9가-힣_-]{1,48}$")
MAP_SAVE_TIMEOUT_SECONDS = 12.0


class ValidationError(ValueError):
    pass


class SpatialController:
    def __init__(self, store: StateStore, adapter, map_directory: str):
        self.store = store
        self.adapter = adapter
        self.map_directory = Path(map_directory).resolve()
        self.map_directory.mkdir(parents=True, exist_ok=True)
        self.map_catalog_path = self.map_directory / ".docent_maps.json"
        self._map_catalog_lock = threading.RLock()
        self._load_map_catalog()

    def _read_registered_maps(self) -> Dict[str, int]:
        try:
            payload = json.loads(self.map_catalog_path.read_text("utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}

        maps = payload.get("maps", []) if isinstance(payload, dict) else []
        registered = {}
        for item in maps:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", ""))
            if not MAP_NAME.fullmatch(name):
                continue
            try:
                registered[name] = int(item.get("modified_ms", 0))
            except (TypeError, ValueError):
                registered[name] = 0
        return registered

    def _register_map(self, name: str) -> None:
        with self._map_catalog_lock:
            registered = self._read_registered_maps()
            registered[name] = int(time.time() * 1000)
            payload = {
                "version": 1,
                "maps": [
                    {"name": map_name, "modified_ms": modified_ms}
                    for map_name, modified_ms in registered.items()
                ],
            }
            try:
                temporary = self.map_catalog_path.with_suffix(".json.tmp")
                temporary.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                temporary.replace(self.map_catalog_path)
            except OSError as exc:
                self.store.event(
                    "warning",
                    "MAP",
                    f"맵 카탈로그 파일 저장 실패: {exc}",
                )
            self._load_map_catalog()

    def _load_map_catalog(self) -> None:
        with self._map_catalog_lock:
            known = {}
            for path in self.map_directory.glob("*.pcd"):
                if MAP_NAME.fullmatch(path.stem):
                    try:
                        known[path.stem] = int(path.stat().st_mtime * 1000)
                    except OSError:
                        continue

        maps = []
        for name, modified_ms in sorted(
            known.items(), key=lambda item: item[1], reverse=True
        ):
            path = self.map_directory / f"{name}.pcd"
            try:
                size_bytes = path.stat().st_size
                available = True
            except OSError:
                size_bytes = 0
                available = False
            maps.append(
                {
                    "name": name,
                    "path": str(path),
                    "size_bytes": size_bytes,
                    "modified_ms": modified_ms,
                    "available": available,
                }
            )
        self.store.update(lambda state: setattr(state, "saved_maps", maps))

    @staticmethod
    def _is_valid_pcd(path: Path) -> bool:
        try:
            header = path.read_bytes()[:4096].upper()
        except OSError:
            return False
        return (
            b"FIELDS" in header
            and b"POINTS" in header
            and b"DATA" in header
        )

    def _wait_for_saved_pcd(
        self, path: Path, previous_mtime_ns: int = None
    ) -> bool:
        deadline = time.monotonic() + MAP_SAVE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                changed = (
                    previous_mtime_ns is None
                    or path.stat().st_mtime_ns != previous_mtime_ns
                )
            except OSError:
                changed = False
            if changed and self._is_valid_pcd(path):
                return True
            time.sleep(0.2)
        return False

    def dispatch(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        handlers = {
            "mapping/start": self.start_mapping,
            "mapping/save": lambda: self.save_map(payload),
            "relocate": lambda: self.relocate(payload),
            "navigation/goal": lambda: self.navigate(payload),
            "navigation/pause": self.pause,
            "navigation/resume": self.resume,
            "slam/stop": self.stop_slam,
            "teleop": lambda: self.teleop(payload),
            "teleop/stop": self.stop_motion,
            "waypoints": lambda: self.save_waypoint(payload),
        }
        handler = handlers.get(action)
        if handler is None:
            raise ValidationError(f"지원하지 않는 action: {action}")
        return handler()

    def _record_result(self, source: str, label: str, result) -> None:
        code = result.get("code", -1)
        self.store.event(
            "success" if code == 0 else "error",
            source,
            f"{label}: {'성공' if code == 0 else f'실패 (code {code})'}",
        )

    def start_mapping(self) -> Dict[str, Any]:
        result = self.adapter.start_mapping()
        self._record_result("SLAM", "실내 매핑 시작", result)
        return result

    def save_map(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.store.snapshot()["phase"] != "mapping":
            raise ValidationError("매핑을 시작한 후 맵을 저장하세요.")
        name = str(payload.get("name", "")).strip()
        if not MAP_NAME.fullmatch(name):
            raise ValidationError(
                "맵 이름은 1~48자의 한글, 영문, 숫자, _, -만 사용할 수 있습니다."
            )
        path = self.map_directory / f"{name}.pcd"
        try:
            previous_mtime_ns = path.stat().st_mtime_ns
        except OSError:
            previous_mtime_ns = None
        result = self.adapter.save_map(str(path))
        if result.get("code") == 0:
            if self._wait_for_saved_pcd(path, previous_mtime_ns):
                self._register_map(name)
            else:
                result = {
                    "code": 1,
                    "data": {
                        "message": (
                            "Unitree API는 성공을 반환했지만 실제 PCD 파일이 "
                            f"{MAP_SAVE_TIMEOUT_SECONDS:.0f}초 안에 생성되지 "
                            f"않았습니다: {path}"
                        )
                    },
                }
        self._record_result("SLAM", f"맵 저장 ({name})", result)
        return result

    def _map_path(self, name: str) -> Path:
        if not MAP_NAME.fullmatch(name):
            raise ValidationError("유효하지 않은 맵 이름입니다.")
        path = (self.map_directory / f"{name}.pcd").resolve()
        if path.parent != self.map_directory:
            raise ValidationError("맵 경로가 허용된 디렉터리를 벗어났습니다.")
        return path

    @staticmethod
    def _pose(payload: Dict[str, Any]) -> Dict[str, float]:
        try:
            pose = {
                "x": float(payload.get("x", 0.0)),
                "y": float(payload.get("y", 0.0)),
                "yaw": float(payload.get("yaw", 0.0)),
            }
        except (TypeError, ValueError) as exc:
            raise ValidationError("좌표와 방향은 숫자여야 합니다.") from exc
        if not all(math.isfinite(value) for value in pose.values()):
            raise ValidationError("좌표와 방향은 유한한 숫자여야 합니다.")
        return pose

    def relocate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.store.snapshot()["phase"] == "mapping":
            raise ValidationError(
                "현재 매핑 중입니다. 먼저 맵을 저장해 매핑을 종료하세요."
            )
        map_name = str(payload.get("map_name", ""))
        path = self._map_path(map_name)
        if not self._is_valid_pcd(path):
            raise ValidationError(f"맵 파일을 찾을 수 없습니다: {path.name}")
        result = self.adapter.relocate(str(path), self._pose(payload))
        self._record_result("SLAM", f"재위치 추정 ({map_name})", result)
        return result

    def navigate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        snapshot = self.store.snapshot()
        if snapshot["phase"] not in {
            "localized",
            "arrived",
            "paused",
            "failed",
            "navigating",
        }:
            raise ValidationError("먼저 저장된 맵으로 재위치 추정을 완료하세요.")
        result = self.adapter.navigate(self._pose(payload))
        self._record_result("NAV", "좌표 이동 시작", result)
        return result

    def pause(self) -> Dict[str, Any]:
        result = self.adapter.pause_navigation()
        self._record_result("NAV", "이동 일시정지", result)
        return result

    def resume(self) -> Dict[str, Any]:
        result = self.adapter.resume_navigation()
        self._record_result("NAV", "이동 재개", result)
        return result

    def stop_slam(self) -> Dict[str, Any]:
        result = self.adapter.stop_slam()
        self._record_result("SLAM", "SLAM 노드 종료", result)
        return result

    def teleop(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.store.snapshot()["phase"] != "mapping":
            raise ValidationError("웹 수동 이동은 매핑 중에만 허용됩니다.")

        try:
            vx = max(-0.3, min(0.3, float(payload.get("vx", 0.0))))
            vy = max(-0.2, min(0.2, float(payload.get("vy", 0.0))))
            omega = max(-0.5, min(0.5, float(payload.get("omega", 0.0))))
        except (TypeError, ValueError) as exc:
            raise ValidationError("속도 값이 올바르지 않습니다.") from exc
        return self.adapter.teleop(vx, vy, omega, 0.35)

    def stop_motion(self) -> Dict[str, Any]:
        return self.adapter.stop_motion()

    def save_waypoint(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        if not MAP_NAME.fullmatch(name):
            raise ValidationError("Waypoint 이름이 올바르지 않습니다.")
        pose = self._pose(payload)

        def apply(state):
            state.waypoints = [
                waypoint
                for waypoint in state.waypoints
                if waypoint["name"] != name
            ]
            state.waypoints.append({"name": name, **pose})

        self.store.update(apply)
        self.store.event("success", "NAV", f"Waypoint '{name}'을 저장했습니다.")
        return {"code": 0, "data": {"name": name, **pose}}


class RosUdpReceiver:
    def __init__(self, store: StateStore, host: str = "127.0.0.1", port: int = 8766):
        self.store = store
        self.host = host
        self.port = port
        self._running = False
        self._socket = None

    def start(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind((self.host, self.port))
        self._socket.settimeout(1.0)
        self._running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def close(self) -> None:
        self._running = False
        if self._socket:
            self._socket.close()

    def _loop(self) -> None:
        while self._running:
            try:
                data, _ = self._socket.recvfrom(1024 * 1024)
                payload = json.loads(data.decode("utf-8"))
                self._apply(payload)
            except socket.timeout:
                continue
            except (OSError, json.JSONDecodeError) as exc:
                if self._running:
                    self.store.event("error", "ROS", str(exc))

    def _apply(self, payload: Dict[str, Any]) -> None:
        message_type = payload.get("type")

        def apply(state):
            state.metrics["ros_bridge"] = "online"
            if message_type == "points":
                state.map_points = payload.get("points", [])[-12000:]
                state.metrics["points"] = len(state.map_points)
                state.topics["points"]["status"] = "receiving"
                state.topics["points"]["name"] = payload.get(
                    "topic", state.topics["points"]["name"]
                )
            elif message_type == "odom":
                pose = payload.get("pose", {})
                state.robot_pose = Pose(
                    float(pose.get("x", 0.0)),
                    float(pose.get("y", 0.0)),
                    float(pose.get("z", 0.0)),
                    float(pose.get("yaw", 0.0)),
                )
                state.trajectory.append(
                    [state.robot_pose.x, state.robot_pose.y]
                )
                state.topics["odom"]["status"] = "receiving"
                state.topics["odom"]["name"] = payload.get(
                    "topic", state.topics["odom"]["name"]
                )

        self.store.update(apply)
