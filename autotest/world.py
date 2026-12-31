"""Simulated game for the test agent: the mock plugin plus scenes, driving profiles and Num6.

A scene is what the plugin would measure (traffic, red light) together with what a camera would show.
There are no pixels here: "view" stands in for the vision model's answer.
"""
import queue
import re

from agent.gazetteer import Gazetteer
from agent.vision import SEEN
from tools.mock_game import MockGame

PROFILES = {"comfort": (50, .05), "standard": (80, .20), "sport": (120, .40), "wild": (180, .95)}
HEADINGS = {"same": (0, 1), "opposite": (0, -1), "cross": (1, 0)}
OPEN_ROAD = {"speed_mps": 14, "at_light": False, "vehicles": [], "peds": [], "view": "道路畅通，前方没有车。",
             "view_en": "The road is clear, no car ahead."}


VERIFIED = ("lsia", "del_perro_pier")
SHOPS = ("加油站", "便利店", "服装店", "理发店", "武器店")


def fixed_places():
    """The real places, but always the same few verified: offline tests must not change with every place that gets checked."""
    gaz = Gazetteer()
    for pid, p in gaz.places.items():
        done = pid in VERIFIED
        gaz.places[pid] = dict(p, verified=done, approximate=not done and p["category"] in SHOPS)
    return gaz


class SimGame(MockGame):
    def __init__(self, **options):
        super().__init__(**dict({"port": 0, "speedup": 1.0, "heartbeat_s": 0.1}, **options))
        self.scene = OPEN_ROAD
        self.profile = "standard"
        self.num6 = None
        self.replies = queue.Queue()        # (phase, text) shown in the Num6 window
        self.lang = None                    # of the window's own labels

    def type_num6(self, text):
        self._send(self.num6, {"type": "event", "event": "user_input", "text": text})

    def _handle_line(self, cid, line):
        import json
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            return super()._handle_line(cid, line)
        kind, rid, style = obj.get("type"), obj.get("id"), obj.get("drive_style")
        if kind in ("register_agent", "agent_reply"):
            self.lang = obj.get("lang", "zh")
        if kind == "register_agent":
            self.num6 = cid
            return self._ack(cid, rid)
        if kind == "agent_reply":
            if obj.get("text"):     # without one, only the language changed
                self.replies.put((obj.get("phase"), obj["text"]))
            return None
        if kind == "get_spatial":
            return self._ack(cid, rid, spatial=self.spatial())
        if kind in ("set_style", "set_route") and (kind == "set_style" or style is not None):
            if style not in PROFILES:
                return self._nack(cid, rid, "invalid_style", "unknown drive_style")
            if kind == "set_style":
                self.profile = style
                return self._ack(cid, rid, drive_style=style)
        super()._handle_line(cid, line)
        # The plugin applies the profile only if it accepted the route.
        if kind == "set_route" and style and self.mission_id == obj.get("mission_id"):
            self.profile = style
        return None

    def _state(self):
        state = super()._state()
        kmh, aggression = PROFILES[self.profile]
        state.update(drive_style=self.profile, target_kmh=kmh, style=aggression,
                     at_light=self.scene["at_light"], queuing=False,
                     speed_mps=self.scene["speed_mps"] if state["nav"] == "driving" and not self.standing else 0)
        return state

    def spatial(self):
        """Our car faces north, so ahead is +y and right is +x."""
        scene = self.scene

        def item(entry):
            dx, dy = HEADINGS[entry.get("heading", "same")]
            speed = entry.get("kmh", 0) / 3.6
            return {"pos": {"x": self.pos[0] + entry["right"], "y": self.pos[1] + entry["ahead"], "z": self.pos[2]},
                    "velocity": {"x": dx * speed, "y": dy * speed, "z": 0},
                    "screen": {"u": .5, "v": .5} if entry.get("seen", entry["ahead"] > 0) else None}

        return {"clock_ms": self.clock_ms, "camera": {"aspect": 16 / 9},
                "ego": {"pos": dict(zip("xyz", self.pos)), "forward": {"x": 0, "y": 1, "z": 0},
                        "right": {"x": 1, "y": 0, "z": 0}, "speed_mps": scene["speed_mps"]},
                "vehicles": [item(v) for v in scene["vehicles"]], "peds": [item(p) for p in scene["peds"]]}


class SceneCamera:
    """Stands in for agent.vision: returns the scene's written view. Given the measured surroundings, it also states
    how many cars are ahead. Whether the real model does so is a matter for autotest/speed.py."""
    def __init__(self, game):
        self.game, self.facts = game, ""

    def answer(self, question, lang="zh", facts=None):
        view = self.game.scene["view" if lang == "zh" else "view_en"]
        self.facts = facts or ""
        if facts:
            cars = re.search(r"“前面”：(\d+) 辆车", facts).group(1)
            view = (f"前面有 {cars} 辆车。" if lang == "zh" else f"{cars} cars ahead. ") + view
        return SEEN + view
