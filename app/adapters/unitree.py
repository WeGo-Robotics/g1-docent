from __future__ import annotations

import json
import math
import struct
import time
from pathlib import Path
from typing import Any, Dict

from .base import SlamAdapter
from ..models import Pose, StateStore


class UnitreeUnavailable(RuntimeError):
    pass


class UnitreeSlamAdapter(SlamAdapter):
    SERVICE = "slam_operate"
    VERSION = "1.0.0.1"

    STOP_SLAM = 1901
    START_MAPPING = 1801
    SAVE_MAP = 1802
    RELOCATE = 1804
    NAVIGATE = 1102
    PAUSE = 1201
    RESUME = 1202

    def __init__(self, store: StateStore, interface: str):
        self.store = store
        self.interface = interface
        self._client = None
        self._loco = None
        self._subscriptions = []
        self._last_point_update = {}

    def start(self) -> None:
        try:
            from unitree_sdk2py.core.channel import (
                ChannelFactoryInitialize,
                ChannelSubscriber,
            )
            from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
            from unitree_sdk2py.idl.std_msgs.msg.dds_ import String_
            from unitree_sdk2py.idl.nav_msgs.msg.dds_ import Odometry_
            from unitree_sdk2py.idl.sensor_msgs.msg.dds_ import PointCloud2_
            from unitree_sdk2py.rpc.client import Client
        except ImportError as exc:
            raise UnitreeUnavailable(
                "unitree_sdk2py가 설치되지 않았습니다. Python 3.8 환경에 "
                "공식 unitree_sdk2_python을 설치하세요."
            ) from exc

        ChannelFactoryInitialize(0, self.interface)

        adapter = self

        class SlamRpcClient(Client):
            def __init__(self):
                super().__init__(adapter.SERVICE, False)

            def Init(self):
                self._SetApiVerson(adapter.VERSION)
                for api_id in (
                    adapter.STOP_SLAM,
                    adapter.START_MAPPING,
                    adapter.SAVE_MAP,
                    adapter.RELOCATE,
                    adapter.NAVIGATE,
                    adapter.PAUSE,
                    adapter.RESUME,
                ):
                    self._RegistApi(api_id, 0)

            def call(self, api_id: int, payload: Dict[str, Any]):
                return self._Call(api_id, json.dumps(payload))

        self._client = SlamRpcClient()
        self._client.Init()
        self._client.SetTimeout(10.0)

        self._loco = LocoClient()
        self._loco.Init()
        self._loco.SetTimeout(2.0)

        slam_info = ChannelSubscriber("rt/slam_info", String_)
        slam_info.Init(self._on_slam_info, 10)
        slam_key_info = ChannelSubscriber("rt/slam_key_info", String_)
        slam_key_info.Init(self._on_slam_key_info, 10)
        self._subscriptions = [slam_info, slam_key_info]

        point_topics = (
            ("rt/unitree/slam_mapping/points", "/unitree/slam_mapping/points"),
            (
                "rt/unitree/slam_relocation/points",
                "/unitree/slam_relocation/points",
            ),
            (
                "rt/unitree/slam_relocation/global_map",
                "/unitree/slam_relocation/global_map",
            ),
        )
        odom_topics = (
            ("rt/unitree/slam_mapping/odom", "/unitree/slam_mapping/odom"),
            (
                "rt/unitree/slam_relocation/odom",
                "/unitree/slam_relocation/odom",
            ),
        )
        for dds_topic, display_topic in point_topics:
            subscriber = ChannelSubscriber(dds_topic, PointCloud2_)
            subscriber.Init(
                lambda message, name=display_topic: self._on_points(
                    name, message
                ),
                2,
            )
            self._subscriptions.append(subscriber)
        for dds_topic, display_topic in odom_topics:
            subscriber = ChannelSubscriber(dds_topic, Odometry_)
            subscriber.Init(
                lambda message, name=display_topic: self._on_odom(
                    name, message
                ),
                5,
            )
            self._subscriptions.append(subscriber)

        def connected(state):
            state.connection = "online"
            state.metrics["slam_service_version"] = self.VERSION
            state.topics["slam_info"]["status"] = "subscribed"
            state.topics["slam_key_info"]["status"] = "subscribed"

        self.store.update(connected)
        self.store.event(
            "success",
            "DDS",
            (
                f"Unitree SDK2가 {self.interface}에 연결되었습니다. "
                f"slam_operate client {self.VERSION}"
            ),
        )

    @staticmethod
    def _point_xyz(message):
        fields = {field.name: field for field in message.fields}
        if "x" not in fields or "y" not in fields:
            return
        formats = {7: "f", 8: "d"}
        coordinate_fields = [fields["x"], fields["y"]]
        z_field = fields.get("z")
        if z_field is not None:
            coordinate_fields.append(z_field)
        if any(field.datatype not in formats for field in coordinate_fields):
            return
        endian = ">" if message.is_bigendian else "<"
        unpackers = [
            struct.Struct(endian + formats[field.datatype])
            for field in coordinate_fields
        ]
        data = bytes(message.data)
        for row in range(message.height):
            row_offset = row * message.row_step
            for column in range(message.width):
                offset = row_offset + column * message.point_step
                values = [
                    unpacker.unpack_from(data, offset + field.offset)[0]
                    for unpacker, field in zip(unpackers, coordinate_fields)
                ]
                if all(math.isfinite(value) for value in values):
                    yield values[0], values[1], (
                        values[2] if z_field is not None else 0.0
                    )

    def _on_points(self, topic: str, message) -> None:
        current = time.monotonic()
        if current - self._last_point_update.get(topic, 0.0) < 0.35:
            return
        self._last_point_update[topic] = current

        snapshot = self.store.snapshot()
        if snapshot["phase"] == "mapping" and "slam_mapping" not in topic:
            return
        if snapshot["phase"] != "mapping" and "slam_mapping" in topic:
            return

        total = max(1, int(message.width) * int(message.height))
        step = max(1, total // 10000)
        points = []
        try:
            for index, point in enumerate(self._point_xyz(message)):
                if index % step == 0:
                    points.append(
                        [
                            round(float(point[0]), 3),
                            round(float(point[1]), 3),
                            round(float(point[2]), 3),
                        ]
                    )
                if len(points) >= 10000:
                    break
        except (struct.error, ValueError) as exc:
            self.store.event(
                "error", "MAP", f"PointCloud2 파싱 실패: {exc}"
            )
            return

        def apply(state):
            state.map_points = points
            state.metrics["points"] = len(points)
            state.metrics["ros_bridge"] = "direct_dds"
            state.topics["points"]["name"] = topic
            state.topics["points"]["status"] = "receiving"

        self.store.update(apply)

    def _on_odom(self, topic: str, message) -> None:
        snapshot = self.store.snapshot()
        if snapshot["phase"] == "mapping" and "slam_mapping" not in topic:
            return
        if snapshot["phase"] != "mapping" and "slam_mapping" in topic:
            return
        pose = message.pose.pose
        orientation = pose.orientation
        siny = 2.0 * (
            orientation.w * orientation.z
            + orientation.x * orientation.y
        )
        cosy = 1.0 - 2.0 * (
            orientation.y * orientation.y
            + orientation.z * orientation.z
        )
        yaw = math.atan2(siny, cosy)

        def apply(state):
            previous = state.robot_pose
            state.robot_pose = Pose(
                float(pose.position.x),
                float(pose.position.y),
                float(pose.position.z),
                yaw,
            )
            moved = math.hypot(
                state.robot_pose.x - previous.x,
                state.robot_pose.y - previous.y,
            )
            if moved > 0.015:
                state.metrics["distance_m"] += moved
                state.trajectory.append(
                    [state.robot_pose.x, state.robot_pose.y]
                )
            state.metrics["ros_bridge"] = "direct_dds"
            state.topics["odom"]["name"] = topic
            state.topics["odom"]["status"] = "receiving"

        self.store.update(apply)

    def close(self) -> None:
        for subscription in self._subscriptions:
            subscription.Close()

    def _call(self, api_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        code, data = self._client.call(api_id, payload)
        self.store.update(
            lambda state: setattr(
                state, "connection", "online" if code == 0 else "degraded"
            )
        )
        parsed = data
        if isinstance(data, str):
            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                pass
        return {"code": code, "data": parsed}

    def start_mapping(self) -> Dict[str, Any]:
        result = self._call(
            self.START_MAPPING, {"data": {"slam_type": "indoor"}}
        )
        if result["code"] == 0:
            def apply(state):
                state.phase = "mapping"
                state.phase_label = "매핑 중"
                state.map_points.clear()
                state.trajectory.clear()
                state.metrics["mapping_started_ms"] = int(time.time() * 1000)
                state.metrics["mapping_seconds"] = 0
                state.metrics["distance_m"] = 0.0
                state.topics["points"]["name"] = (
                    "/unitree/slam_mapping/points"
                )
                state.topics["odom"]["name"] = "/unitree/slam_mapping/odom"

            self.store.update(apply)
        return result

    def save_map(self, path: str) -> Dict[str, Any]:
        result = self._call(self.SAVE_MAP, {"data": {"address": path}})
        if result["code"] == 0:
            self.store.update(
                lambda state: (
                    setattr(state, "phase", "map_saved"),
                    setattr(state, "phase_label", "맵 저장됨"),
                    setattr(state, "map_name", Path(path).stem),
                )
            )
        return result

    def relocate(self, path: str, pose: Dict[str, float]) -> Dict[str, Any]:
        qz = math.sin(float(pose.get("yaw", 0.0)) / 2.0)
        qw = math.cos(float(pose.get("yaw", 0.0)) / 2.0)
        result = self._call(
            self.RELOCATE,
            {
                "data": {
                    "x": float(pose.get("x", 0.0)),
                    "y": float(pose.get("y", 0.0)),
                    "z": 0.0,
                    "q_x": 0.0,
                    "q_y": 0.0,
                    "q_z": qz,
                    "q_w": qw,
                    "address": path,
                }
            },
        )
        if result["code"] == 0:
            def apply(state):
                state.phase = "relocating"
                state.phase_label = "재위치 추정 중"
                state.map_name = Path(path).stem
                state.topics["points"]["name"] = (
                    "/unitree/slam_relocation/global_map"
                )
                state.topics["odom"]["name"] = (
                    "/unitree/slam_relocation/odom"
                )

            self.store.update(apply)
        return result

    def navigate(self, pose: Dict[str, float]) -> Dict[str, Any]:
        yaw = float(pose.get("yaw", 0.0))
        target = {
            "x": float(pose["x"]),
            "y": float(pose["y"]),
            "z": 0.0,
            "q_x": 0.0,
            "q_y": 0.0,
            "q_z": math.sin(yaw / 2.0),
            "q_w": math.cos(yaw / 2.0),
        }
        result = self._call(
            self.NAVIGATE, {"data": {"targetPose": target, "mode": 1}}
        )
        if result["code"] == 0:
            def apply(state):
                state.phase = "navigating"
                state.phase_label = "목적지로 이동 중"
                state.goal = {
                    "x": target["x"],
                    "y": target["y"],
                    "yaw": yaw,
                }
                state.navigation.update(
                    {
                        "status": "moving",
                        "is_arrived": False,
                        "target": dict(state.goal),
                    }
                )

            self.store.update(apply)
        return result

    def pause_navigation(self) -> Dict[str, Any]:
        result = self._call(self.PAUSE, {"data": {}})
        if result["code"] == 0:
            self.store.update(
                lambda state: (
                    setattr(state, "phase", "paused"),
                    setattr(state, "phase_label", "이동 일시정지"),
                    state.navigation.update({"status": "paused"}),
                )
            )
        return result

    def resume_navigation(self) -> Dict[str, Any]:
        result = self._call(self.RESUME, {"data": {}})
        if result["code"] == 0:
            self.store.update(
                lambda state: (
                    setattr(state, "phase", "navigating"),
                    setattr(state, "phase_label", "목적지로 이동 중"),
                    state.navigation.update({"status": "moving"}),
                )
            )
        return result

    def stop_slam(self) -> Dict[str, Any]:
        result = self._call(self.STOP_SLAM, {"data": {}})
        if result["code"] == 0:
            self.store.update(
                lambda state: (
                    setattr(state, "phase", "idle"),
                    setattr(state, "phase_label", "SLAM 종료"),
                    state.navigation.update({"status": "idle"}),
                )
            )
        return result

    def teleop(
        self, vx: float, vy: float, omega: float, duration: float
    ) -> Dict[str, Any]:
        code = self._loco.SetVelocity(vx, vy, omega, duration)
        return {"code": code, "data": {"action": "teleop"}}

    def stop_motion(self) -> Dict[str, Any]:
        code = self._loco.SetVelocity(0.0, 0.0, 0.0, 0.2)
        return {"code": code, "data": {"action": "stop_motion"}}

    def _on_slam_info(self, message) -> None:
        try:
            payload = json.loads(message.data)
        except (json.JSONDecodeError, AttributeError):
            self.store.event("error", "SLAM", "slam_info JSON 파싱 실패")
            return

        if payload.get("errorCode", 0) != 0:
            self.store.event(
                "error", "SLAM", payload.get("info", "알 수 없는 SLAM 오류")
            )
            return

        if payload.get("type") == "pos_info":
            current = payload.get("data", {}).get("currentPose", {})
            qz = float(current.get("q_z", 0.0))
            qw = float(current.get("q_w", 1.0))
            yaw = 2.0 * math.atan2(qz, qw)

            def apply(state):
                previous = state.robot_pose
                state.robot_pose = Pose(
                    float(current.get("x", 0.0)),
                    float(current.get("y", 0.0)),
                    float(current.get("z", 0.0)),
                    yaw,
                )
                moved = math.hypot(
                    state.robot_pose.x - previous.x,
                    state.robot_pose.y - previous.y,
                )
                if moved > 0.015:
                    state.metrics["distance_m"] += moved
                    state.trajectory.append(
                        [state.robot_pose.x, state.robot_pose.y]
                    )
                state.topics["slam_info"]["status"] = "receiving"

            self.store.update(apply)

    def _on_slam_key_info(self, message) -> None:
        try:
            payload = json.loads(message.data)
        except (json.JSONDecodeError, AttributeError):
            self.store.event("error", "SLAM", "slam_key_info JSON 파싱 실패")
            return

        if payload.get("errorCode", 0) != 0:
            self.store.event(
                "error", "NAV", payload.get("info", "알 수 없는 이동 오류")
            )
            return

        if payload.get("type") == "task_result":
            data = payload.get("data", {})
            arrived = bool(data.get("is_arrived"))

            def apply(state):
                state.navigation["is_arrived"] = arrived
                state.navigation["status"] = (
                    "arrived" if arrived else "failed"
                )
                state.phase = "arrived" if arrived else "failed"
                state.phase_label = (
                    "목적지 도착" if arrived else "이동 실패"
                )
                state.topics["slam_key_info"]["status"] = "receiving"

            self.store.update(apply)
            self.store.event(
                "success" if arrived else "error",
                "NAV",
                (
                    "목적지에 도착했습니다."
                    if arrived
                    else "목적지에 도착하지 못했습니다."
                ),
            )
