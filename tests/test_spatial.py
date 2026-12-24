import unittest
from unittest.mock import Mock
from agent.spatial import compare, snapshot


class SpatialTest(unittest.TestCase):
    def test_read_only(self):
        c = Mock()
        c.request.return_value = {"ok":True, "spatial":{"clock_ms":125}}
        self.assertEqual(snapshot(c)["clock_ms"],125)
        c.request.assert_called_once_with("get_spatial",timeout=4)
        c.request.return_value = {"ok":False,"error":"rate_limit"}
        with self.assertRaisesRegex(ValueError,"rate_limit"):
            snapshot(c)

    def test_relative_position(self):
        data = {"ego":{"pos":{"x":20,"y":30}, "forward":{"x":1,"y":0}, "right":{"x":0,"y":-1}}}
        places = [{"id":"a","name":"A","x":23,"y":26},
                  {"id":"b","name":"B","x":-400,"y":22}]
        self.assertEqual(compare(data,places),[{"id":"a","name":"A","verified":False,
                         "distance_m":5,"forward_m":3,"right_m":4}])
