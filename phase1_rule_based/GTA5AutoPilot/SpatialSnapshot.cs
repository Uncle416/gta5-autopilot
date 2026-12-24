using System.Linq;
using GTA;
using GTA.Math;
using GTA.Native;
using Newtonsoft.Json.Linq;

namespace GTA5AutoPilot
{
    // Diagnostic snapshot only. No changes to tasks, GPS, route or player state.
    internal static class SpatialSnapshot
    {
        private static JObject Point(Vector3 p) => new JObject
        {
            ["x"] = p.X, ["y"] = p.Y, ["z"] = p.Z
        };

        private static JObject Screen(Vector3 p)
        {
            using (var x = new OutputArgument())
            using (var y = new OutputArgument())
            {
                if (!Function.Call<bool>(Hash.GET_SCREEN_COORD_FROM_WORLD_COORD,
                                         p.X, p.Y, p.Z, x, y)) return null;
                return new JObject { ["u"] = x.GetResult<float>(), ["v"] = y.GetResult<float>() };
            }
        }

        private static JObject Road(Vector3 query)
        {
            float heading;
            var node = World.GetNextPositionOnStreetWithHeading(query, out heading, false);
            if (node == Vector3.Zero || (node - query).Length() > 50f) return null;
            return new JObject { ["pos"] = Point(node), ["heading_deg"] = heading,
                                 ["screen"] = Screen(node) };
        }

        private static JArray Nearby(Entity[] entities, Entity ego, Ped player, Vector3 origin)
        {
            var result = new JArray();
            foreach (var obj in entities.Where(e => e != null && e.Exists() &&
                         e.Handle != ego.Handle && e.Handle != player.Handle)
                     .Select(e => new { entity = e, pos = e.Position })
                     .OrderBy(e => (e.pos - origin).Length()).Take(10))
            {
                result.Add(new JObject {
                    ["handle"] = obj.entity.Handle, ["model"] = obj.entity.Model.Hash,
                    ["pos"] = Point(obj.pos), ["velocity"] = Point(obj.entity.Velocity),
                    ["screen"] = Screen(obj.pos), ["distance_m"] = (obj.pos - origin).Length()
                });
            }
            return result;
        }

        internal static JObject Read(long clock)
        {
            Ped player = Game.Player.Character;
            if (player == null || !player.Exists()) return null;
            Vehicle car = player.CurrentVehicle;
            Entity ego = car != null && car.Exists() ? (Entity)car : player;
            Vector3 pos = ego.Position;
            var roads = new JArray();
            foreach (int offset in new[] { 0, 20, 50, 100 })
            {
                var sample = pos + ego.ForwardVector * offset;
                roads.Add(new JObject { ["ahead_m"] = offset, ["node"] = Road(sample) });
            }
            return new JObject {
                ["clock_ms"] = clock,
                ["ego"] = new JObject {
                    ["in_vehicle"] = ego is Vehicle, ["pos"] = Point(pos),
                    ["heading_deg"] = ego.Heading, ["forward"] = Point(ego.ForwardVector),
                    ["right"] = Point(ego.RightVector), ["velocity"] = Point(ego.Velocity),
                    ["speed_mps"] = ego.Speed
                },
                ["camera"] = new JObject {
                    ["pos"] = Point(Function.Call<Vector3>(Hash.GET_FINAL_RENDERED_CAM_COORD)),
                    ["rotation_deg"] = Point(Function.Call<Vector3>(Hash.GET_FINAL_RENDERED_CAM_ROT, 2)),
                    ["fov_deg"] = Function.Call<float>(Hash.GET_FINAL_RENDERED_CAM_FOV),
                    ["aspect"] = Function.Call<float>(Hash.GET_ASPECT_RATIO, false)
                },
                ["roads"] = roads,
                ["vehicles"] = Nearby(World.GetNearbyVehicles(pos, 100f), ego, player, pos),
                ["peds"] = Nearby(World.GetNearbyPeds(pos, 50f)
                    .Where(p => p != null && p.Exists() && !p.IsInVehicle()).ToArray(), ego, player, pos),
                ["props"] = Nearby(World.GetNearbyProps(pos, 70f), ego, player, pos)
            };
        }
    }
}
