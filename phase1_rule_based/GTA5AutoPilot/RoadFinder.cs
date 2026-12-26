using System;
using GTA;
using GTA.Math;
using GTA.Native;
using Newtonsoft.Json.Linq;

namespace GTA5AutoPilot
{
    /// <summary>
    /// Names a road in parts of the map the car has never been to. The game keeps only the roads around the
    /// player in memory, so every place is requested until its roads have loaded, one place after the other.
    /// </summary>
    internal sealed class RoadFinder
    {
        private const int LoadMs = 1000;    // then go on to the next place
        private const int Tries = 25;       // the closest nodes are often junctions or motorway lanes
        // No good place to stop, or hard to get away from.
        private const VehiclePathNodePropertyFlags Unwanted =
            VehiclePathNodePropertyFlags.OffRoad | VehiclePathNodePropertyFlags.SwitchedOff |
            VehiclePathNodePropertyFlags.TunnelOrInterior | VehiclePathNodePropertyFlags.LeadsToDeadEnd |
            VehiclePathNodePropertyFlags.Highway | VehiclePathNodePropertyFlags.Junction |
            VehiclePathNodePropertyFlags.Boat;

        private Vector2[] _places;          // null = nothing to do
        private int _next;
        private JArray _roads;
        private Action<JArray> _done;
        private long _since;

        /// <summary>A new search takes the place of a running one.</summary>
        internal void Start(Vector2[] places, long now, Action<JArray> done)
        {
            _places = places;
            _next = 0;
            _roads = new JArray();
            _done = done;
            _since = now;
        }

        /// <summary>Call every tick. At most one place is looked up per tick, so the game does not stutter.</summary>
        internal void Update(long now)
        {
            if (_places == null) return;
            Vector2 place = _places[_next], reach = new Vector2(1f, 1f) * Configuration.RoadSearchRadius;
            try
            {
                bool loaded = PathFind.RequestPathNodesInAreaThisFrame(place - reach, place + reach);
                if (!loaded && now - _since < LoadMs) return;
                JObject road = RoadNear(new Vector3(place.X, place.Y, 0f));
                if (road != null || loaded)     // otherwise nobody knows whether there is one
                    _roads.Add(new JObject { ["place"] = new JObject { ["x"] = place.X, ["y"] = place.Y }, ["road"] = road });
            }
            catch (InvalidOperationException) { }   // missing after a game update: no reason to end the drive
            _since = now;
            if (++_next < _places.Length) return;
            _places = null;
            _done(_roads);
        }

        private static JObject RoadNear(Vector3 place)
        {
            for (int nth = 1; nth <= Tries; nth++)
            {
                // Heights are ignored: that of a place on the map is not known.
                if (!PathFind.GetNthClosestVehicleNodePosition(place, nth, out Vector3 node, zMeasureMult: 0f) ||
                    WaypointManager.Distance2D(node, place) > Configuration.RoadSearchRadius) return null;
                if ((Properties(node) & Unwanted) == 0)
                    return new JObject { ["x"] = node.X, ["y"] = node.Y, ["z"] = node.Z };
            }
            return null;
        }

        internal static VehiclePathNodePropertyFlags Properties(Vector3 node)
        {
            using (var density = new OutputArgument())
            using (var flags = new OutputArgument())
            {
                return Function.Call<bool>(Hash.GET_VEHICLE_NODE_PROPERTIES, node.X, node.Y, node.Z, density, flags)
                    ? (VehiclePathNodePropertyFlags)flags.GetResult<int>() : Unwanted;
            }
        }
    }
}
