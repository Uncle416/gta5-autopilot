import unittest
from unittest.mock import Mock
from agent.spatial import compare, describe, snapshot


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

    @staticmethod
    def scene():
        def item(x, y, vx=0, vy=0, visible=True):
            return {"pos":{"x":x,"y":y,"z":0}, "velocity":{"x":vx,"y":vy,"z":0},
                    "screen":{"u":.5,"v":.5} if visible else None}
        # Facing north. Lead car, oncoming car on the left, stopped car behind, one walker, one driver.
        return {"ego":{"pos":{"x":0,"y":0,"z":0}, "forward":{"x":0,"y":1}, "right":{"x":1,"y":0},
                       "speed_mps":10},
                "vehicles":[item(0,20,0,5), item(-4,30,0,-10), item(3,-12,visible=False)],
                "peds":[item(0,20,0,5), item(8,10)]}

    def test_describe_traffic(self):
        text = describe(self.scene())
        for part in ("本车 36 km/h", "镜头范围内 2 辆车", "正前方约 20 米同向 18 km/h",
                     "左前方约 30 米对向 36 km/h", "镜头范围外 1 辆车：右后方约 12 米静止",
                     "车外行人 1 名"):
            self.assertIn(part, text)
        self.assertNotIn("可能还有更多", text)

    def test_describe_marks_capped_lists(self):
        data = self.scene()
        data["vehicles"] *= 4
        data["peds"] = [data["peds"][1]] * 10
        text = describe(data)
        self.assertIn("可能还有更多", text)
        self.assertIn("行人至少 10 名", text)

    def test_describe_empty_road(self):
        text = describe(dict(self.scene(), vehicles=[], peds=[]))
        self.assertIn("镜头范围内 0 辆车。", text)

    def test_describe_counts_what_is_in_front(self):
        data = self.scene()
        data["vehicles"][1]["pos"]["y"] = 1       # alongside, in view
        self.assertIn("“前面”：1 辆车，1 名行人。", describe(data))
