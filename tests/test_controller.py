import tempfile
import time
import unittest

from app.adapters.mock import MockSlamAdapter
from app.controller import SpatialController, ValidationError
from app.models import StateStore


class ServiceSideMapAdapter:
    """Simulates a robot service that writes the requested PCD file."""

    def __init__(self):
        self.relocated_path = None

    def save_map(self, path):
        with open(path, "w", encoding="ascii") as map_file:
            map_file.write(
                "VERSION 0.7\n"
                "FIELDS x y z\n"
                "SIZE 4 4 4\n"
                "TYPE F F F\n"
                "COUNT 1 1 1\n"
                "WIDTH 0\n"
                "HEIGHT 1\n"
                "POINTS 0\n"
                "DATA ascii\n"
            )
        return {"code": 0, "data": {}}

    def relocate(self, path, _pose):
        self.relocated_path = path
        return {"code": 0, "data": {}}


class SpatialScenarioTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = StateStore("mock")
        self.adapter = MockSlamAdapter(self.store)
        self.adapter.start()
        self.controller = SpatialController(
            self.store, self.adapter, self.temp.name
        )

    def tearDown(self):
        self.adapter.close()
        self.temp.cleanup()

    def test_mapping_save_relocate_navigate(self):
        self.assertEqual(self.controller.start_mapping()["code"], 0)
        self.assertEqual(self.store.snapshot()["phase"], "mapping")

        self.controller.teleop({"vx": 0.25, "vy": 0, "omega": 0})
        time.sleep(0.12)
        mapping_state = self.store.snapshot()
        self.assertGreater(len(mapping_state["map_points"]), 0)

        self.assertEqual(
            self.controller.save_map({"name": "floor_a"})["code"], 0
        )
        self.assertEqual(self.store.snapshot()["map_name"], "floor_a")

        self.assertEqual(
            self.controller.relocate(
                {"map_name": "floor_a", "x": 0, "y": 0, "yaw": 0}
            )["code"],
            0,
        )
        self.assertEqual(self.store.snapshot()["phase"], "localized")

        self.assertEqual(
            self.controller.navigate({"x": 0.2, "y": 0.0, "yaw": 0})[
                "code"
            ],
            0,
        )
        deadline = time.monotonic() + 2.0
        while (
            self.store.snapshot()["phase"] != "arrived"
            and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        self.assertEqual(self.store.snapshot()["phase"], "arrived")

    def test_navigation_requires_localization(self):
        with self.assertRaises(ValidationError):
            self.controller.navigate({"x": 1, "y": 1, "yaw": 0})

    def test_relocation_is_blocked_while_mapping(self):
        self.controller.start_mapping()
        with self.assertRaises(ValidationError):
            self.controller.relocate(
                {"map_name": "floor_a", "x": 0, "y": 0, "yaw": 0}
            )

    def test_teleop_requires_mapping(self):
        with self.assertRaises(ValidationError):
            self.controller.teleop({"vx": 0.2, "vy": 0, "omega": 0})

    def test_map_name_is_restricted(self):
        self.controller.start_mapping()
        with self.assertRaises(ValidationError):
            self.controller.save_map({"name": "../outside"})

    def test_saved_pcd_is_registered_and_restored(self):
        store = StateStore("unitree")
        adapter = ServiceSideMapAdapter()
        controller = SpatialController(store, adapter, self.temp.name)
        store.update(lambda state: setattr(state, "phase", "mapping"))

        self.assertEqual(controller.save_map({"name": "lobby"})["code"], 0)
        saved = store.snapshot()["saved_maps"]
        self.assertEqual([item["name"] for item in saved], ["lobby"])
        self.assertTrue(saved[0]["available"])

        restored_store = StateStore("unitree")
        restored = SpatialController(
            restored_store, adapter, self.temp.name
        )
        self.assertEqual(
            [item["name"] for item in restored_store.snapshot()["saved_maps"]],
            ["lobby"],
        )
        self.assertEqual(
            restored.relocate(
                {"map_name": "lobby", "x": 0, "y": 0, "yaw": 0}
            )["code"],
            0,
        )
        self.assertTrue(adapter.relocated_path.endswith("/lobby.pcd"))


if __name__ == "__main__":
    unittest.main()
