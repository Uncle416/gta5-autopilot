"""Spatial ground truth from the game: a short summary for scene answers, and a manual viewer."""
import argparse
import json
import math
import time


def _model(name):
    """The game's number for a model name (Jenkins hash, signed as the plugin sends it)."""
    h = 0
    for byte in name.encode():
        h = (h + byte) * 1025 & 0xffffffff
        h ^= h >> 6
    h = h * 9 & 0xffffffff
    h = (h ^ h >> 11) * 32769 & 0xffffffff
    return h - (1 << 32) if h >> 31 else h


ANIMALS = {_model("a_c_" + name) for name in (
    "boar boar_02 cat_01 chickenhawk chimp chimp_02 chop chop_02 cormorant cow coyote coyote_02 crow deer deer_02 "
    "dolphin fish hen humpback husky killerwhale mtlion mtlion_02 panther pig pigeon poodle pug pug_02 rabbit_01 "
    "rabbit_02 rat retriever rhesus rottweiler seagull sharkhammer sharktiger shepherd stingray westy").split()}


def people(data):
    """Pedestrians only. The game also lists animals; older plugins list drivers, at their vehicle's position."""
    return [p for p in data["peds"] if p.get("model") not in ANIMALS
            and all(p["pos"] != v["pos"] for v in data["vehicles"])]


def compare(snapshot, places, radius=300):
    ego = snapshot["ego"]
    result = []
    for p in places:
        ahead, right, distance = _relative(ego, {"pos": p})
        if distance > radius:
            continue
        result.append({"id": p["id"], "name": p["name"], "verified": bool(p.get("verified")),
                       "distance_m": round(distance, 1), "forward_m": round(ahead, 1),
                       "right_m": round(right, 1)})
    return sorted(result, key=lambda item: item["distance_m"])


def _relative(ego, item):
    """(metres ahead, metres to the right, distance) in the plane of our own car."""
    dx, dy = (item["pos"][k] - ego["pos"][k] for k in "xy")
    return (dx * ego["forward"]["x"] + dy * ego["forward"]["y"],
            dx * ego["right"]["x"] + dy * ego["right"]["y"], math.hypot(dx, dy))


def _same_level(ego, item):
    """False on a bridge above or in a garage below. Allows for a road that climbs."""
    return abs(item["pos"]["z"] - ego["pos"]["z"]) <= 3 + .05 * _relative(ego, item)[2]


def _place(ahead, right):
    side = "" if abs(right) < 2 else "右" if right > 0 else "左"
    if abs(ahead) < 4:
        return side + "侧" if side else "紧邻"
    if not side:
        return "正前方" if ahead > 0 else "正后方"
    return side + ("前方" if ahead > 0 else "后方")


def _motion(ego, item):
    v = item["velocity"]
    speed = math.hypot(v["x"], v["y"])
    if speed < .5:
        return "静止"
    along = (v["x"] * ego["forward"]["x"] + v["y"] * ego["forward"]["y"]) / speed
    heading = "同向" if along > .7 else "对向" if along < -.7 else "横向"
    return f"{heading} {speed * 3.6:.0f} km/h"


def describe(data):
    """Chinese summary of nearby traffic, relative to our own car. Occlusion is unknown."""
    ego = data["ego"]
    vehicles = [v for v in data["vehicles"] if _same_level(ego, v)]
    walkers = [p for p in people(data) if _same_level(ego, p)]
    def in_front(items):
        return sum(bool(i["screen"]) and _relative(ego, i)[0] >= 4 for i in items)

    seen, unseen = [], []
    for v in vehicles:
        ahead, right, distance = _relative(ego, v)
        (seen if v["screen"] else unseen).append(f"{_place(ahead, right)}约 {distance:.0f} 米{_motion(ego, v)}")
    lines = [f"游戏实测（提问时，不含本车；方位以本车车头为准）：本车 {ego['speed_mps'] * 3.6:.0f} km/h。",
             f"镜头范围内 {len(seen)} 辆车" + ("：" + "；".join(seen) if seen else "") + "。",
             f"镜头范围外 {len(unseen)} 辆车" + ("：" + "；".join(unseen) if unseen else "") + "。",
             f"50 米内车外行人{'至少' if len(data['peds']) >= 10 else ''} {len(walkers)} 名，其中镜头范围内 {sum(bool(p['screen']) for p in walkers)} 名。"]
    lines.append(f"“前面”：{in_front(vehicles)} 辆车，{in_front(walkers)} 名行人。")
    if len(vehicles) < len(data["vehicles"]):
        lines.append(f"另有 {len(data['vehicles']) - len(vehicles)} 辆在桥上或地下，没有计入。")
    if len(data["vehicles"]) >= 10:
        lines.append("只列出 100 米内最近的 10 辆，可能还有更多。")
    return "\n".join(lines)


def close_ahead(data):
    """In a few words: what the game lists right in front of our car and beside it."""
    ego, near = data["ego"], []
    for what, items in (("车", data["vehicles"]), ("人", people(data))):
        for item in items:
            ahead, right, _ = _relative(ego, item)
            if not _same_level(ego, item):
                continue
            if 2 < ahead <= 12 and abs(right) <= 2:
                near.append((ahead, f"正前方 {ahead:.0f} 米有{what}"))
            elif what == "车" and abs(ahead) <= 5 and abs(right) <= 3.5:
                near.append((abs(right) + 100, f"{'右' if right > 0 else '左'}侧 {abs(right):.0f} 米有车"))
    words = list(dict.fromkeys(text for _, text in sorted(near)[:3]))
    return "，".join(words) or "正前方 12 米内没有车和人"


def snapshot(client, timeout=4):
    ack = client.request("get_spatial", timeout=timeout)
    if ack.get("error") == "rate_limit":        # someone else just asked; the plugin allows one per 500 ms
        time.sleep(.55)
        ack = client.request("get_spatial", timeout=timeout)
    if not ack.get("ok") or not isinstance(ack.get("spatial"), dict):
        raise ValueError("空间接口未就绪：" + str(ack.get("error", "missing snapshot")))
    return ack["spatial"]


def main():
    from .gazetteer import Gazetteer
    from tools.gta_client import GameClient, GameConnectionError, NoAck
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--places", action="store_true", help="compare nearby gazetteer entries locally")
    args = parser.parse_args()
    try:
        with GameClient("127.0.0.1", 21556) as client:
            data = snapshot(client)
        summary = describe(data)
        if args.places:
            data["nearby_places"] = compare(data, Gazetteer().places.values())
        print(json.dumps(data, ensure_ascii=False, indent=2))
        print(summary)
    except (GameConnectionError, NoAck, ValueError, OSError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
