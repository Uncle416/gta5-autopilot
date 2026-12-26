"""Stops for a drive without a destination, all over the map. Parts the car has not been to come first.

The game names a road for every part of the map (find_roads in docs/PROTOCOL.md). Where it has not been asked,
positions the car has driven through serve as stops. The session logs hold both, so nothing is asked twice.
"""
import json
import math

CELL = 100                  # metres; one driven position per square of this size is enough
AREA = 500                  # the map is explored in squares of this size
NEAR, FAR = 400, 2500       # usual distance from one stop to the next
SIGHT = 1500                # the game loads the roads about 2 km around the car; further away it wrongly says there are none
BATCH = 20                  # places per find_roads request; the plugin takes no more
ISLAND = (-3500, 4000, -3500, 7000)     # x from, x to, y from, y to
# Driving in there brings the police or the army: the airfield (its terminal loop is outside), Fort Zancudo, the prison.
CLOSED = ((-2100, -1105, -3600, -2390), (-1105, -1025, -2475, -2390), (-2850, -1550, 2750, 3500), (1520, 1840, 2380, 2780))


def closed(point):
    return any(west < point[0] < east and south < point[1] < north for west, east, south, north in CLOSED)


def square(point, size):
    return round(point[0] / size), round(point[1] / size)


def xyz(place):
    return tuple(float(place[k]) for k in "xyz")


class RoadMap:
    """Where a random drive can stop, and which parts of the map the car has seen."""

    def __init__(self, driven=()):
        self.driven = {square(p, CELL): p for p in driven}
        self.seen = {square(p, AREA) for p in driven}
        self.here = None            # where the car was last
        self.named = {}             # area -> the game's answer: a road there, or None if there is no good one

    def learn(self, message):
        """Take in a message of the game: a heartbeat on the way, or the answer to find_roads."""
        if message.get("type") == "state" and message.get("pos"):       # no position while the game is loading
            point = self.here = xyz(message["pos"])
            if message["nav"] == "driving" and message["speed_mps"] > 3 and not closed(point):
                self.driven[square(point, CELL)] = point
                self.seen.add(square(point, AREA))
        for answer in message.get("roads") or ():
            place, road = (answer["place"]["x"], answer["place"]["y"]), answer["road"] and xyz(answer["road"])
            if road or self.here and math.dist(self.here[:2], place) <= SIGHT:
                self.named[square(place, AREA)] = road if road and not closed(road) else None

    def done_with(self, place):
        """The car has been to this stop or gave up on it, so there is no need to come back for the area."""
        self.seen.add(square((place["x"], place["y"]), AREA))

    def unknown(self):
        """Centres of the areas around the car the game has not told about, nearest first."""
        if self.here is None:
            return []
        west, east, south, north = (round(edge / AREA) for edge in ISLAND)
        centres = [(x * AREA, y * AREA) for x in range(west, east + 1) for y in range(south, north + 1)
                   if (x, y) not in self.named]
        near = {c: math.dist(self.here[:2], c) for c in centres if not closed(c)}
        return sorted((c for c in near if near[c] <= SIGHT), key=near.get)

    def choose(self, here, places, count, rng):
        """Up to `count` roads or given places, none used twice.

        Each is in the nearest part of the map the car has not seen, however far: picking at random among the new
        ones sent it to and fro. Where everything has been seen, it is a random short drive.
        """
        left = [*filter(None, self.named.values()), *(p for p in places if not closed(p)),
                *(p for p in self.driven.values() if square(p, AREA) not in self.named)]
        seen, chosen = set(self.seen), []
        while len(chosen) < count:
            seen.add(square(here, AREA))
            away = {p: math.dist(here[:2], p[:2]) for p in left}
            left = [p for p in left if away[p] >= CELL]
            options = [p for p in left if away[p] >= NEAR]
            if not options:
                break
            new = [p for p in options if square(p, AREA) not in seen]
            short = [p for p in options if away[p] <= FAR]
            here = min(new or options, key=away.get) if new or not short else rng.choice(short)
            chosen.append(here)
        return chosen


class Laps:
    """Notices that the car drives in circles: the game's driver can pass a turning it never takes, for as long as we let it."""
    PASSES = 4

    def __init__(self):
        self.leg = self.last = None
        self.passed = {}

    def again(self, state):
        """True when the car passes the same spot in the same direction for the fourth time on one leg."""
        if state.get("nav") != "driving" or not state.get("current") or not state.get("pos") or not state.get("autopilot", True):
            return False        # with the autopilot off, somebody else is driving
        here, now = xyz(state["pos"])[:2], state["clock_ms"] / 1000
        leg = state["mission_id"], state["current"]["id"]
        if leg != self.leg:
            self.leg, self.last, self.passed = leg, here, {}
        if math.dist(self.last, here) < 30:
            return False
        way = round(math.atan2(here[1] - self.last[1], here[0] - self.last[0]) / (math.pi / 2)) % 4
        self.last = here
        times = self.passed.setdefault((square(here, 60), way), [])
        if times and now - times[-1] <= 30:
            return False
        times.append(now)
        if len(times) < self.PASSES:
            return False
        self.passed = {spot: [] for spot in self.passed}      # say it again only after four more rounds
        return True


def from_logs(folder):
    """What earlier sessions have learned."""
    roads = RoadMap()
    for path in sorted(folder.glob("agent-*.jsonl")):
        with path.open(encoding="utf-8", errors="replace") as log:
            for line in log:
                if "speed_mps" not in line and "roads" not in line:
                    continue
                try:
                    roads.learn(json.loads(json.loads(line)["line"]))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return roads
