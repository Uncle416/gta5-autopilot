"""Photographs places whose coordinates nobody has checked, so that they can be verified from the pictures later.

At every such stop the camera turns to the place and then once around, because the place may be on the other side of the
road, or the coordinates wrong. Next to each picture stands what the game knows: street, area and the shop markers nearby.
Nothing is uploaded: everything goes to tools/scenes/<session>/places/, which git ignores.
"""
import json
import math
from pathlib import Path
import time

from .core import GameConnectionError, NoAck     # the same classes the agent's client raises
from .spatial import snapshot

TURNS = (0, 90, 180, 270)       # degrees to the left of the place


class Survey:
    def __init__(self, vision, folder, pause=1.2, spare=.75):
        self.vision, self.folder, self.pause, self.spare = vision, Path(folder), pause, spare
        self.done = {}          # places photographed in this session or an earlier one, and where they were thought to be
        for path in self.folder.parent.parent.glob("*/places/places.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    shot = json.loads(line)
                    self.done[shot["place"]] = shot["target"]["x"], shot["target"]["y"]
                except (ValueError, KeyError, TypeError):
                    continue

    def has(self, place):
        """Whether there are pictures of it. After its coordinates were corrected it needs new ones."""
        return math.dist(self.done.get(place["id"], (math.inf, 0)), (place["x"], place["y"])) < 5

    @property
    def seconds(self):
        """How long the car has to stand for all the pictures."""
        return len(TURNS) * (self.pause + self.spare)

    def photograph(self, client, place):
        """Returns how many pictures were saved. Never raises."""
        saved = 0
        for turn in TURNS:
            try:
                ack = client.request("look_at", timeout=2.0, turn=turn, **{k: place[k] for k in "xyz"})
                if turn and not ack.get("ok"):
                    break                   # an older plugin cannot turn the camera: one picture is enough
                time.sleep(self.pause)      # the camera needs a moment, and so does the picture
                frame = self.vision.nearest(time.monotonic())
                if frame is None:
                    continue
                self._save(frame[1], place, turn if ack.get("ok") else None, ack, self._measured(client))
                saved += 1
            except (GameConnectionError, NoAck, OSError):
                break
        if saved:
            self.done[place["id"]] = place["x"], place["y"]
        return saved

    @staticmethod
    def _measured(client):
        try:
            return snapshot(client, timeout=1.0)
        except (GameConnectionError, NoAck, ValueError):
            return {}

    def _save(self, jpg, place, turn, ack, measured):
        self.folder.mkdir(parents=True, exist_ok=True)
        name = f"{place['id']}-{'ahead' if turn is None else turn}.jpg"
        (self.folder / name).write_bytes(jpg)
        with (self.folder / "places.jsonl").open("a", encoding="utf-8") as f:
            print(json.dumps({"place": place["id"], "name": place["name"], "image": name, "turn": turn,
                              "target": {k: place[k] for k in "xyz"}, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                              **{k: ack.get(k) for k in ("street", "zone", "markers")},
                              "ego": measured.get("ego"), "camera": measured.get("camera")}, ensure_ascii=False), file=f)
