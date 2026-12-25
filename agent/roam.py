"""Stops for a drive without a destination: roads the car has already driven, and the shops in between.

Driven positions come from the local session logs, so they are certainly on a road. Every trip adds new ones.
"""
import json
import math

CELL = 100                  # metres; one point per square is enough
NEAR, FAR = 400, 2500       # distance from one stop to the next
# Behind the airport barriers: driving in there brings the police. (x from, x to, y from, y to); the terminal loop is outside.
CLOSED = ((-2100, -1105, -3600, -2390), (-1105, -1025, -2475, -2390))


def closed(point):
    return any(west < point[0] < east and south < point[1] < north for west, east, south, north in CLOSED)


def road_points(folder):
    """[(x, y, z)] from past drives, without closed areas."""
    cells = {}
    for path in sorted(folder.glob("agent-*.jsonl")):
        with path.open(encoding="utf-8", errors="replace") as log:
            for line in log:
                if "speed_mps" not in line:
                    continue
                try:
                    state = json.loads(json.loads(line)["line"])
                    if state["type"] == "state" and state["nav"] == "driving" and state["speed_mps"] > 3:
                        point = tuple(float(state["pos"][k]) for k in "xyz")
                        if not closed(point):
                            cells[round(point[0] / CELL), round(point[1] / CELL)] = point
                except (ValueError, KeyError, TypeError):
                    continue
    return list(cells.values())


def choose(here, points, count, rng):
    """Up to `count` points, each a short drive from the one before. No point is used twice."""
    left, chosen = list(points), []
    while left and len(chosen) < count:
        reachable = [p for p in left if NEAR <= math.dist(here[:2], p[:2]) <= FAR]
        if not reachable:
            break
        here = rng.choice(reachable)
        chosen.append(here)
        left = [p for p in left if math.dist(here[:2], p[:2]) >= CELL]
    return chosen
