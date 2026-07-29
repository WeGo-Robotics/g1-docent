from __future__ import annotations

import argparse
import json
import math
import os
import socket
import struct
import time


def parse_target(value: str):
    host, port = value.rsplit(":", 1)
    return host, int(port)


def main() -> None:
    parser = argparse.ArgumentParser(description="ROS2 map to web UDP bridge")
    parser.add_argument("--target", default="127.0.0.1:8766")
    parser.add_argument("--max-points", type=int, default=10000)
    parser.add_argument("--point-interval", type=float, default=0.35)
    parser.add_argument("--interface", default="eth0")
    args = parser.parse_args()

    os.environ.setdefault("RMW_IMPLEMENTATION", "rmw_cyclonedds_cpp")
    os.environ.setdefault(
        "CYCLONEDDS_URI",
        (
            "<CycloneDDS><Domain><General>"
            f"<NetworkInterfaceAddress>{args.interface}</NetworkInterfaceAddress>"
            "</General></Domain></CycloneDDS>"
        ),
    )

    try:
        import rclpy
        from nav_msgs.msg import Odometry
        from sensor_msgs.msg import PointCloud2
    except ImportError as exc:
        raise SystemExit(
            "ROS2 Foxy 환경을 source한 뒤 실행하세요: "
            "source /opt/ros/foxy/setup.bash"
        ) from exc

    target = parse_target(args.target)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rclpy.init()
    node = rclpy.create_node("docent_web_map_bridge")
    last_points = {}

    point_topics = (
        "/unitree/slam_mapping/points",
        "/unitree/slam_relocation/points",
        "/unitree/slam_relocation/global_map",
    )

    def read_xyz(message):
        fields = {field.name: field for field in message.fields}
        if "x" not in fields or "y" not in fields:
            return
        formats = {
            7: "f",  # sensor_msgs/PointField.FLOAT32
            8: "d",  # sensor_msgs/PointField.FLOAT64
        }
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
    odom_topics = (
        "/unitree/slam_mapping/odom",
        "/unitree/slam_relocation/odom",
    )

    def send(payload):
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(encoded) <= 950_000:
            udp.sendto(encoded, target)

    def point_handler(topic):
        def handle(message):
            now = time.monotonic()
            if now - last_points.get(topic, 0.0) < args.point_interval:
                return
            last_points[topic] = now
            points = []
            step = max(1, int(message.width * message.height / args.max_points))
            for index, point in enumerate(read_xyz(message)):
                if index % step == 0:
                    points.append(
                        [
                            round(float(point[0]), 3),
                            round(float(point[1]), 3),
                            round(float(point[2]), 3),
                        ]
                    )
                if len(points) >= args.max_points:
                    break
            send({"type": "points", "topic": topic, "points": points})

        return handle

    def odom_handler(topic):
        def handle(message):
            position = message.pose.pose.position
            orientation = message.pose.pose.orientation
            siny = 2.0 * (
                orientation.w * orientation.z
                + orientation.x * orientation.y
            )
            cosy = 1.0 - 2.0 * (
                orientation.y * orientation.y
                + orientation.z * orientation.z
            )
            send(
                {
                    "type": "odom",
                    "topic": topic,
                    "pose": {
                        "x": position.x,
                        "y": position.y,
                        "z": position.z,
                        "yaw": math.atan2(siny, cosy),
                    },
                }
            )

        return handle

    subscriptions = []
    for topic in point_topics:
        subscriptions.append(
            node.create_subscription(
                PointCloud2, topic, point_handler(topic), 5
            )
        )
    for topic in odom_topics:
        subscriptions.append(
            node.create_subscription(Odometry, topic, odom_handler(topic), 5)
        )

    print(f"ROS2 web bridge -> {args.target}")
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
