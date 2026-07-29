import struct
import unittest

from app.adapters.unitree import UnitreeSlamAdapter


class Field:
    def __init__(self, name, offset, datatype=7):
        self.name = name
        self.offset = offset
        self.datatype = datatype


class Message:
    width = 2
    height = 1
    point_step = 12
    row_step = 24
    is_bigendian = False
    fields = [
        Field("x", 0),
        Field("y", 4),
        Field("z", 8),
    ]
    data = struct.pack("<ffffff", 1.25, -2.5, 0.75, 3.0, 4.5, 2.25)


class UnitreePointCloudTest(unittest.TestCase):
    def test_xyz_is_preserved(self):
        points = list(UnitreeSlamAdapter._point_xyz(Message()))
        self.assertEqual(points, [(1.25, -2.5, 0.75), (3.0, 4.5, 2.25)])


if __name__ == "__main__":
    unittest.main()
