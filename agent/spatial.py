"""Local spatial ground truth for manual comparison only. Not imported by the planner."""
import argparse
import json
import math

from .gazetteer import Gazetteer
from tools.gta_client import GameClient, GameConnectionError, NoAck


def compare(snapshot, places, radius=300):
    ego = snapshot["ego"]
    result = []
    for p in places:
        dx, dy = (p[k] - ego["pos"][k] for k in ("x", "y"))
        distance = math.hypot(dx, dy)
        if distance > radius:
            continue
        ahead = dx * ego["forward"]["x"] + dy * ego["forward"]["y"]
        right = dx * ego["right"]["x"] + dy * ego["right"]["y"]
        result.append({"id": p["id"], "name": p["name"], "verified": bool(p.get("verified")),
                       "distance_m": round(distance, 1), "forward_m": round(ahead, 1),
                       "right_m": round(right, 1)})
    return sorted(result, key=lambda item: item["distance_m"])


def snapshot(client):
    ack = client.request("get_spatial", timeout=4)
    if not ack.get("ok") or not isinstance(ack.get("spatial"), dict):
        raise ValueError("空间接口未就绪：" + str(ack.get("error", "missing snapshot")))
    return ack["spatial"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--places", action="store_true", help="compare nearby gazetteer entries locally")
    args = parser.parse_args()
    try:
        with GameClient("127.0.0.1", 21556) as client:
            data = snapshot(client)
        if args.places:
            data["nearby_places"] = compare(data, Gazetteer().places.values())
        print(json.dumps(data, ensure_ascii=False, indent=2))
    except (GameConnectionError, NoAck, ValueError, OSError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
