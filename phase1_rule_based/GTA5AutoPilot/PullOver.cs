using System;

namespace GTA5AutoPilot
{
    /// <summary>One of the points that make up the game's road network.</summary>
    internal struct RoadNode
    {
        internal readonly Spot At;
        internal readonly float Heading;    // on a two-way road this can be either direction
        internal readonly int Lanes;        // of both directions together
        internal readonly bool Unfit;       // a junction or a tunnel
        internal RoadNode(Spot at, float heading, int lanes, bool unfit)
        {
            At = at; Heading = heading; Lanes = lanes; Unfit = unfit;
        }
    }

    internal struct RoadSpot
    {
        internal readonly Spot Lane, Side;  // where our lane passes, and where to stand
        internal readonly float Heading;
        internal RoadSpot(Spot lane, Spot side, float heading) { Lane = lane; Side = side; Heading = heading; }
        internal Spot Entry => Roadside.Move(Side, Heading, -Configuration.PullStraightM, 0);
        internal Spot Beyond => Roadside.Move(Side, Heading, 10, 0);
    }

    /// <summary>Finds a place at the side of the road the car is on, following its bends.</summary>
    internal static class Roadside
    {
        internal const float LaneWidth = 5.4f;
        /// <summary>The road nodes around a point, in any order.</summary>
        internal delegate RoadNode[] Nodes(Spot about);
        /// <summary>
        /// Where to stand to the right of a point in our lane; false if there is no room. By the number of lanes, the
        /// road should end edgeM metres to the right.
        /// </summary>
        internal delegate bool Side(Spot lane, float heading, float edgeM, out Spot side);

        /// <summary>
        /// Looks from..to metres ahead. Never beyond a junction: the driver may turn off there. While the car waits
        /// at one there is no place, so ask again later.
        /// </summary>
        internal static bool Find(Spot car, float heading, float from, float to, Nodes nodes, Side side, out RoadSpot found)
        {
            const float step = 10f, clear = 15f, blind = 40f;
            found = default;
            Spot at = car;
            float offset = 0, unseen = 0;
            bool onRoad = false, any = false;
            int lanes = 1;
            for (float gone = 0; gone <= to + step; gone += step)
            {
                RoadNode best = default;
                float least = float.MaxValue;
                foreach (RoadNode node in nodes(at))
                {
                    float way = Along(node.Heading, heading), aside = Right(node.At, at, way), away = Math.Abs(Ahead(node.At, at, way));
                    // Parallel and crossing roads have nodes here too.
                    if (Turn(way, heading) > 40f || Math.Abs(node.At.Z - at.Z) > 5f ||
                        Math.Abs(aside - offset) > (onRoad ? 3f : 4 * LaneWidth)) continue;
                    if (node.Unfit && away < clear) return false;
                    if (!onRoad) away += 2 * Math.Abs(aside);       // rather our side of a motorway than the other
                    if (away < least) { least = away; best = node; }
                }
                if (least == float.MaxValue)
                {
                    unseen += step;
                    if (!onRoad || unseen > blind) return false;
                }
                else
                {
                    // Back beside the node, as far from the middle as our lane is.
                    unseen = 0;
                    heading = Along(best.Heading, heading);
                    if (!onRoad) offset = Right(best.At, at, heading);
                    onRoad = true;
                    lanes = best.Lanes;
                    at = Move(best.At, heading, Ahead(best.At, at, heading), offset);
                }
                if (any) return true;       // the place is clear of the next junction as well
                if (gone >= from && gone <= to && side(at, heading, lanes * LaneWidth / 2 - offset, out Spot stand))
                {
                    found = new RoadSpot(at, stand, heading);
                    any = true;
                }
                at = Move(at, heading, step, 0);
            }
            return false;
        }

        /// <summary>The ground at a point. Refuse says why no car should stand there, or is null.</summary>
        internal delegate bool Ground(Spot at, out float height, out string refuse);
        /// <summary>Whether something stands between two points on the ground.</summary>
        internal delegate bool Blocked(Spot from, Spot to);

        /// <summary>
        /// Whether a car can stand with its middle at this point beyond the edge of the road, and get there along it.
        /// Returns null if so, otherwise the reason.
        /// </summary>
        internal static string Shoulder(Spot stand, float heading, float halfWidth, Ground ground, Blocked blocked)
        {
            const float back = Configuration.PullStraightM, front = 4f, along = 3f, step = 0.3f, climb = 0.6f, margin = 0.2f;
            float[] across = { -halfWidth - margin - 0.5f, -halfWidth, -halfWidth / 2, 0, halfWidth / 2, halfWidth + margin };  // the first is still road
            var before = new float[across.Length];
            var from = new Spot[across.Length];
            for (float at = -back; at <= front; at += along)
            {
                float beside = 0;
                for (int i = 0; i < across.Length; i++)
                {
                    Spot point = Move(stand, heading, at, across[i]);
                    if (!ground(point, out float height, out string refuse)) return "no ground";
                    if (i > 0 && refuse != null) return refuse;
                    // A kerb or a ditch; a hill along the road is fine.
                    if (i > 0 && Math.Abs(height - beside) > step || at > -back && Math.Abs(height - before[i]) > climb) return "uneven";
                    before[i] = beside = height;
                    var here = new Spot(point.X, point.Y, height);
                    if (at == -back) from[i] = here;
                    else if (at + along > front && i > 0 && blocked(from[i], here)) return "blocked";
                }
            }
            return null;
        }

        // In the game 0 is north and 90 is west.
        internal static Spot Move(Spot from, float heading, float ahead, float right)
        {
            double a = heading * Math.PI / 180;
            return new Spot((float)(from.X - Math.Sin(a) * ahead + Math.Cos(a) * right),
                            (float)(from.Y + Math.Cos(a) * ahead + Math.Sin(a) * right), from.Z);
        }

        internal static float Ahead(Spot from, Spot to, float heading)
        {
            double a = heading * Math.PI / 180;
            return (float)(-Math.Sin(a) * (to.X - from.X) + Math.Cos(a) * (to.Y - from.Y));
        }

        internal static float Right(Spot from, Spot to, float heading) => Ahead(from, to, heading - 90f);

        private static float Turn(float a, float b)
        {
            float d = Math.Abs(a - b) % 360f;
            return d > 180f ? 360f - d : d;
        }

        private static float Along(float road, float heading) => Turn(road, heading) <= 90f ? road : road + 180f;
    }

    internal enum PullStep
    {
        Search,     // nothing special yet: drive on as usual, only slower
        Approach,   // send the driver to Place.Lane
        Park,       // leave the lane: straight to Place.Entry, slowly
        Along,      // now straight along the edge, towards Place.Beyond
        Busy,       // leave the driver alone
        Again,      // that did not work out: drive on as usual and look for another place
        Brake,      // keep braking
        Stopped,    // standing; AtSide tells whether at the roadside
        GaveUp,     // no place on a long way
    }

    /// <summary>
    /// "Stop up ahead": finds a place, parks there and leaves the trip as it is. The game's own way to pull over ended
    /// 14 m short of the place, still in the lane, so the car is led to the edge and stopped by these rules.
    /// </summary>
    internal sealed class PullOver
    {
        /// <summary>A place between so many metres ahead.</summary>
        internal delegate bool Search(float from, float to, out RoadSpot place);
        private enum Phase { Off, Search, Approach, Park, Along, Brake }

        private Phase _phase;
        private long _startedAt, _phaseAt, _searchAt, _movedAt;
        private float _x, _y, _driven;
        private bool _placed;

        internal bool On => _phase != Phase.Off;
        internal RoadSpot Place { get; private set; }
        internal bool AtSide { get; private set; }
        internal float AsideM { get; private set; }     // how far to the right of the place it stands; negative: to the left

        internal void Start(long now)
        {
            _phase = Phase.Search;
            _startedAt = _searchAt = now;
            _driven = 0;
            _placed = AtSide = false;
        }

        internal void Stop() { _phase = Phase.Off; }

        /// <summary>Stand further to the side at the same place.</summary>
        internal void MoveTo(Spot side) { Place = new RoadSpot(Place.Lane, side, Place.Heading); }

        /// <summary>Something else changed the driver's orders: look for a place afresh.</summary>
        internal void Again() { if (On) _phase = Phase.Search; }

        /// <summary>Call every tick while driving.</summary>
        internal PullStep Update(long now, float x, float y, float speed, Search search)
        {
            if (_placed) _driven += new Spot(_x, _y, 0).To(x, y);
            _x = x; _y = y; _placed = true;
            float braking = speed * speed / (2 * Configuration.PullBrakeMps2), left = Place.Side.To(x, y);
            float along = Roadside.Ahead(new Spot(x, y, 0), Place.Side, Place.Heading);     // metres to go, seen along the road
            bool passed = along < -Configuration.PullPassedM;
            switch (_phase)
            {
                case Phase.Search:
                    if (_driven > Configuration.PullGiveUpM || now - _startedAt > Configuration.PullGiveUpMs)
                    {
                        Stop();
                        return PullStep.GaveUp;
                    }
                    if (now < _searchAt) return PullStep.Search;
                    _searchAt = now + Configuration.PullSearchMs;
                    float from = braking + Configuration.PullMinM;
                    if (!search(from, from + Configuration.PullRangeM, out RoadSpot place)) return PullStep.Search;
                    Place = place;
                    return Enter(Phase.Approach, now, PullStep.Approach);

                case Phase.Approach:
                    if (passed || now - _phaseAt > Configuration.PullApproachMs) return Enter(Phase.Search, now, PullStep.Again);
                    return left <= braking + Configuration.PullParkM ? Enter(Phase.Park, now, PullStep.Park) : PullStep.Busy;

                case Phase.Park:
                case Phase.Along:
                    if (passed) return Enter(Phase.Search, now, PullStep.Again);
                    if (speed >= 0.3f) _movedAt = now;
                    if (now - _movedAt >= Configuration.PullHeldUpMs) return Enter(Phase.Search, now, PullStep.Again);
                    if (now - _phaseAt > Configuration.PullParkMs) return Enter(Phase.Brake, now, PullStep.Brake);
                    // A little before the entry, or the driver stops there.
                    if (_phase == Phase.Park)
                        return along <= Configuration.PullStraightM + 4f ? Enter(Phase.Along, now, PullStep.Along) : PullStep.Busy;
                    return along <= braking ? Enter(Phase.Brake, now, PullStep.Brake) : PullStep.Busy;

                case Phase.Brake:
                    AsideM = Roadside.Right(Place.Side, new Spot(x, y, 0), Place.Heading);
                    return speed < 0.5f ? Stopped(Math.Abs(along) <= Configuration.PullNearM &&
                                                  Math.Abs(AsideM) <= Configuration.PullAsideM) : PullStep.Brake;

                default:
                    return PullStep.Search;
            }
        }

        private PullStep Enter(Phase phase, long now, PullStep step)
        {
            _phase = phase;
            _phaseAt = _movedAt = now;
            return step;
        }

        private PullStep Stopped(bool atSide)
        {
            Stop();
            AtSide = atSide;
            return PullStep.Stopped;
        }
    }
}
