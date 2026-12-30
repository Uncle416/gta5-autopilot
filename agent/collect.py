"""Saves game frames together with what the game measured at that moment, to test vision models later.

Runs beside normal play. Nothing is uploaded: frames and measurements go to tools/scenes/, which git ignores.
"""
import json
import math
from pathlib import Path
import threading
import time

from .core import GameConnectionError, NoAck     # the same classes the agent's client raises
from .language import preferred, speaker
from .spatial import snapshot

FOLDER = Path(__file__).resolve().parents[1] / "tools" / "scenes"
INTERVAL_S = 20
LIMIT = 1000                # per session, roughly 120 MB; enough for five and a half hours
STATE_FIELDS = ("nav", "autopilot", "drive_style", "speed_mps", "queuing")


def wanted():
    question = speaker(preferred())("顺便存图？行驶中每 {seconds} 秒最多存一张画面和游戏实测数据，只存本地，用于以后测试看图。"
                                    "回车 存图 / N 不存 > ", seconds=INTERVAL_S)
    return input(question).strip().lower() != "n"


class Album:
    """The pictures of one session, numbered as they come, and samples.jsonl with what was measured with each."""
    def __init__(self, folder):
        self.folder, self.count = Path(folder), 0
        self._lock = threading.Lock()

    def add(self, jpg, entry):
        """Returns the name of the picture."""
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"{self.count + 1:04d}.jpg"
            (self.folder / name).write_bytes(jpg)       # first, so every listed picture exists
            with (self.folder / "samples.jsonl").open("a", encoding="utf-8") as f:
                print(json.dumps({"image": name, **entry}, ensure_ascii=False), file=f)
            self.count += 1
            return name


class NoPicture(Exception):
    """In a word: why there is none."""


def photograph(vision, client, state):
    """(jpg, what the game measured at that moment)"""
    asked = time.monotonic()
    try:
        measured = snapshot(client, timeout=1.0)
    except (GameConnectionError, NoAck, ValueError):
        raise NoPicture("no_measurement") from None
    frame = vision.nearest((asked + time.monotonic()) / 2)
    if frame is None:
        raise NoPicture("no_frame")
    offset, jpg = frame
    return jpg, {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "frame_offset_s": round(offset, 3),     # how much later than the measurement the frame was taken
        # The plugin checks traffic lights only while it drives.
        "at_light": state.get("at_light") if state.get("autopilot") and state.get("nav") == "driving" else None,
        **{k: state.get(k) for k in STATE_FIELDS},
        "spatial": measured}


class SceneCollector:
    def __init__(self, vision, client, album, interval=INTERVAL_S, limit=LIMIT):
        self.vision, self.album = vision, album
        self.client = client        # returns the current GameClient or None; it changes after a reconnect
        self.interval, self.limit = interval, limit
        self.saved = 0
        self._last = None           # (time, x, y) of the last saved frame
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="scene-collector", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(self.interval) and self.saved < self.limit:
            client = self.client()
            try:
                problem = self.collect(client)
            except OSError as exc:
                print(speaker(preferred())("存图失败，本次不再存图：{error}", error=exc), flush=True)
                return
            except Exception as exc:        # never disturb the drive for a test picture
                problem = type(exc).__name__
            if client:
                client.note(type="scene", **({"skipped": problem} if problem else {"saved": self.saved}))

    def collect(self, client):
        """Saves one frame. Returns None, or why there was nothing worth saving."""
        if not client or not client.connected:
            return "not_connected"
        state = client.last_state or {}
        if client.last_state_at is None or time.monotonic() - client.last_state_at > 3:
            return "game_paused"            # a request would wait in the queue until the game goes on
        if not state.get("in_vehicle"):
            return "on_foot"
        x, y = state["pos"]["x"], state["pos"]["y"]
        if self._last and time.monotonic() - self._last[0] < 60 and math.dist(self._last[1:], (x, y)) < 15:
            return "same_place"             # a minute at a red light would give the same picture again
        try:
            self.album.add(*photograph(self.vision, client, state))
        except NoPicture as exc:
            return str(exc)
        self.saved += 1
        self._last = (time.monotonic(), x, y)
        return None
