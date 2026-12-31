namespace GTA5AutoPilot
{
    internal sealed class DriveProfile
    {
        internal readonly string Id, Chinese, English;
        internal readonly float Aggression;
        internal readonly int Kmh, Flags;
        private const int StopCars = 1, StopPeds = 2, Swerve = 4, Avoid = 8 | 16 | 32,
                          Lights = 128, Shortcuts = 262144, ChangeLanes = 524288;
        private DriveProfile(string id, string chinese, string english, float aggression, int kmh, int flags)
        {
            Id = id; Chinese = chinese; English = english; Aggression = aggression; Kmh = kmh; Flags = flags;
        }
        // Swerve makes the driver go round every car that slows down, also in a queue at a red light. Shortcuts also
        // lets them cross the middle of a motorway, where the car got stuck behind the guard rail. Both only for the wild one.
        internal static readonly DriveProfile[] All =
        {
            new DriveProfile("comfort", "舒适", "Comfort", .05f, 50, StopCars | StopPeds | Avoid | Lights),
            new DriveProfile("standard", "标准", "Standard", .20f, 80, StopCars | StopPeds | Avoid | Lights | ChangeLanes),
            new DriveProfile("sport", "运动", "Sport", .40f, 120, StopCars | StopPeds | Avoid | Lights | ChangeLanes),
            new DriveProfile("wild", "狂野", "Wild", .95f, 180, StopPeds | Avoid | ChangeLanes | Shortcuts | Swerve)
        };
        internal static int Find(string id) => System.Array.FindIndex(All, p => p.Id == id);
    }

    internal static class DriveOrder
    {
        /// <summary>
        /// Whether to send the driver off again after a check window. Never because the car gets no closer: that is
        /// normal on a detour, and each new order makes the driver plan afresh. On a motorway it turned round at
        /// exactly these moments, for 35 minutes.
        /// </summary>
        internal static bool SendAgain(bool waiting, bool driverDone, float movedM, long sinceOrderMs)
        {
            if (waiting) return false;
            return driverDone || movedM <= 3f && sinceOrderMs > Configuration.TaskSafetyReissueMs;
        }
    }

    internal struct Spot
    {
        internal readonly float X, Y, Z;
        internal Spot(float x, float y, float z) { X = x; Y = y; Z = z; }
        internal float To(float x, float y) => (float)System.Math.Sqrt((X - x) * (X - x) + (Y - y) * (Y - y));
    }

    /// <summary>
    /// Leads the driver along the purple GPS line, a few hundred metres at a time. Only used once the driver's own way
    /// has failed: it drove in circles, changing its mind at the same places every lap, or something blocked the way.
    /// In the second case the aims are close together at first. From in front of a locked gate, the driver would head
    /// for a distant point through the gate again.
    /// </summary>
    internal sealed class LineFollower
    {
        /// <summary>The point so many metres ahead on the line; false if the line is not that long or not there.</summary>
        internal delegate bool Line(float metres, out Spot spot);

        private Spot _dest;
        private float _x, _y, _driven, _total;
        private bool _placed, _due, _close;
        private long _aimedAt, _missingSince;

        internal bool On { get; private set; }
        internal bool Close => On && _close;
        /// <summary>Where to send the driver: a point on the line, or the stop itself near the end.</summary>
        internal Spot Aim { get; private set; }

        internal void Start(Spot dest, bool close = false)
        {
            On = _due = true;
            _close = close;
            _total = 0;
            Aim = _dest = dest;
            _placed = false;
            _driven = 0;
            _aimedAt = long.MinValue / 2;
            _missingSince = -1;
        }

        internal void Stop() { On = false; }

        /// <summary>The driver gets a new order anyway: aim afresh first.</summary>
        internal void Renew() { _due = true; _aimedAt = long.MinValue / 2; }

        /// <summary>
        /// Call every tick while driving. True: send the driver to Aim. Switches itself off if there is no line.
        /// offNode tells how far a point is from the nearest road node. Between two nodes, a point on a motorway can be
        /// closer to a node of the opposite side, and the driver would set off for that.
        /// </summary>
        internal bool Update(long now, float x, float y, Line line, System.Func<Spot, float> offNode)
        {
            if (!On) return false;
            float step = _placed ? new Spot(_x, _y, 0).To(x, y) : 0;
            _driven += step;
            _total += step;
            _x = x; _y = y; _placed = true;
            bool toStop = Same(Aim, _dest);
            if (_driven >= (_close ? Configuration.CloseRenewM : Configuration.HopRenewM) ||
                !toStop && Aim.To(x, y) < (_close ? Configuration.CloseNearM : Configuration.HopNearM)) _due = true;
            if (!_due || now - _aimedAt < Configuration.HopPauseMs) return false;
            if (_close && _total >= Configuration.CloseForM && Ahead(line, Configuration.HopM, x, y, out _)) _close = false;

            if (!Next(x, y, line, offNode, out Spot aim))
            {
                if (_missingSince < 0) _missingSince = now;
                if (now - _missingSince < Configuration.LineLostMs) return false;
                On = false;
                Aim = _dest;
                return true;
            }
            _missingSince = -1;
            _due = false;
            _driven = 0;
            _aimedAt = now;
            bool changed = !Same(aim, Aim);
            Aim = aim;
            return changed;
        }

        private bool Next(float x, float y, Line line, System.Func<Spot, float> offNode, out Spot aim)
        {
            float hop = _close ? Configuration.CloseHopM : Configuration.HopM;
            float near = hop - (_close ? Configuration.CloseSpreadM : Configuration.HopSpreadM);
            aim = _dest;
            // Blocked close to the stop, the line is the only way that is known to be another one. So wait for it.
            if (!Ahead(line, near, x, y, out Spot before))
                return _close ? Ahead(line, 5f, x, y, out _)
                              : _dest.To(x, y) < hop || Ahead(line, Configuration.HopNearM, x, y, out _);
            // Past the end the game may give no point, or always the last one.
            if (!Ahead(line, hop, x, y, out Spot far) || Same(before, far)) return true;
            float best = float.MaxValue;
            for (float metres = hop; metres >= near && best > 2f; metres -= 10f)
            {
                if (!Ahead(line, metres, x, y, out Spot spot)) continue;
                float off = offNode(spot);
                if (off < best) { best = off; aim = spot; }
            }
            return true;
        }

        private static bool Ahead(Line line, float metres, float x, float y, out Spot spot) =>
            line(metres, out spot) && (spot.X != 0f || spot.Y != 0f) && spot.To(x, y) <= metres + 100f;

        private static bool Same(Spot a, Spot b) => a.To(b.X, b.Y) < 1f;
    }

    internal enum RecoveryStep { None, Replan, CheckReverse, Stuck }

    // Use actual displacement: bumping against a wall can produce noisy speed readings.
    internal sealed class RecoveryWatch
    {
        private long since = -1, idleSince, queuedAt;   // standing, no longer patient, last seen behind a stopped driver
        private float ax, ay;
        private long cagedSince = -1, triedAt;          // the driver rocks to and fro against an obstacle
        private float cx, cy;
        private int stage;
        private bool afterLight;
        internal long StationaryMs { get; private set; }
        internal bool Queuing { get; private set; }
        internal bool Rocking { get; private set; }
        /// <summary>How long the car has not got away, including small moves to and fro.</summary>
        internal long HeldMs { get; private set; }
        /// <summary>Standing for no reason known here. Right after a red light it may still be the light.</summary>
        internal bool Unexplained => !Queuing && HeldMs >= (afterLight ? Configuration.LightGapMs : Configuration.FreeMs);

        internal void Reset() { Restart(); cagedSince = -1; HeldMs = 0; Rocking = false; }

        private void Restart() { since = -1; StationaryMs = 0; stage = 0; Queuing = afterLight = false; }

        // The game reports "stopped at lights" unreliably for cars further back in a queue, so a
        // stopped driver right ahead also holds back recovery and allows more time before "stuck".
        internal RecoveryStep Update(long now, float x, float y, float speed, float distance, bool light,
                                     bool queued = false)
        {
            float dx = x - ax, dy = y - ay;
            bool moved = since >= 0 && dx * dx + dy * dy >= 4f;
            if (light) Reset();
            else if (moved) Restart();
            dx = x - cx; dy = y - cy;
            if (cagedSince < 0 || queued || dx * dx + dy * dy >= Configuration.CagedRadius * Configuration.CagedRadius)
            {
                cagedSince = triedAt = now; cx = x; cy = y; Rocking = false;
            }
            else if (moved) Rocking = true;
            if (light) { afterLight = true; ax = x; ay = y; return RecoveryStep.None; }
            if (since < 0) { since = idleSince = queuedAt = now; ax = x; ay = y; }
            StationaryMs = now - since;
            HeldMs = Rocking ? now - cagedSince : StationaryMs;
            if (queued) queuedAt = now;
            Queuing = queued && StationaryMs < Configuration.QueuePatienceMs;
            if (Queuing) { idleSince = now; stage = 0; }
            if (speed >= 0.5f) return RecoveryStep.None;
            // Counted from the end of the queue: when the line starts to move, we have already stood for long.
            if (queued ? StationaryMs >= Configuration.QueueStuckMs
                       : now - queuedAt >= Configuration.StuckStationaryMs) return RecoveryStep.Stuck;
            if (Rocking && HeldMs >= Configuration.StuckStationaryMs) return RecoveryStep.Stuck;
            if (distance <= Configuration.NearDestinationRadius) return RecoveryStep.None;
            if (Rocking)
            {
                if (now - triedAt < Configuration.CagedMs) return RecoveryStep.None;
                triedAt = now;
                return RecoveryStep.CheckReverse;
            }
            long idle = now - idleSince;
            int first = afterLight ? Configuration.LightGapMs : Configuration.ReplanMs;
            if (stage == 0 && idle >= first) { stage = 1; return RecoveryStep.Replan; }
            if (stage == 1 && idle >= first + Configuration.ReplanMs) { stage = 2; return RecoveryStep.CheckReverse; }
            return RecoveryStep.None;
        }
    }

    /// <summary>Backing away from an obstacle: far enough that the driver can take another line.</summary>
    internal sealed class BackUp
    {
        private long until;
        private float x0, y0, metres;
        internal bool Going { get; private set; }
        internal void Reset() { Going = false; }
        internal void Start(long now, float x, float y, float far = Configuration.BackUpM)
        {
            Going = true; x0 = x; y0 = y; metres = far;
            until = now + (long)(Configuration.BackUpMs * far / Configuration.BackUpM);
        }
        internal float Gone(float x, float y) => new Spot(x0, y0, 0).To(x, y);
        /// <summary>enough: at a red light, or something is behind the car now.</summary>
        internal bool Update(long now, float x, float y, bool enough) =>
            Going = Going && !enough && now < until && Gone(x, y) < metres;
    }

    /// <summary>
    /// How often the car was told to get free at one place. Backing up starts the watch for "stuck" anew, so without
    /// this the car could go to and fro for minutes.
    /// </summary>
    internal sealed class FreeTries
    {
        private int tries;
        private float ax, ay;
        internal void Reset() { tries = 0; }

        /// <summary>False when it has been tried here often enough.</summary>
        internal bool Again(float x, float y)
        {
            if (tries == 0 || new Spot(ax, ay, 0).To(x, y) >= Configuration.PenRadius) { tries = 0; ax = x; ay = y; }
            return ++tries <= Configuration.FreeTries;
        }
    }

    /// <summary>
    /// Stuck although the car keeps moving: it slides along a guard rail and leaves the small circle of
    /// <see cref="RecoveryWatch"/> again and again. A new order to the driver or another driving style does not
    /// restart this one. Time at lights, in a queue or without updates does not count.
    /// </summary>
    internal sealed class PenWatch
    {
        private long lastAt = -1;
        private float ax, ay;
        internal long HeldMs { get; private set; }
        internal void Reset() { lastAt = -1; HeldMs = 0; }

        internal bool Update(long now, float x, float y, bool waiting, bool again)
        {
            float dx = x - ax, dy = y - ay;
            if (lastAt < 0 || dx * dx + dy * dy >= Configuration.PenRadius * Configuration.PenRadius)
            {
                ax = x; ay = y; HeldMs = 0;
            }
            else if (!waiting && now - lastAt < 1000) HeldMs += now - lastAt;
            lastAt = now;
            return HeldMs >= (again ? Configuration.PenAgainMs : Configuration.PenMs);
        }
    }

    /// <summary>What stands in front of the car: nothing, an arm the car may roll through, the same with somebody
    /// in the way, or an arm where the car has no business.</summary>
    internal enum Gate { None, Arm, Busy, Kept }
    internal enum GateStep { None, Go, Stuck }

    /// <summary>
    /// The game's driver waits for ever in front of a barrier arm. The car then rolls through by itself. If that does
    /// not help either, it counts as stuck at once instead of after 90 seconds.
    /// </summary>
    internal sealed class GateWatch
    {
        private long since = -1, waitedAt = long.MinValue / 2, lookedAt, wentAt;
        private float ax, ay, fromX, fromY, metres;
        private int tries;
        /// <summary>The car is rolling through right now.</summary>
        internal bool Going { get; private set; }

        internal void Reset() { since = -1; Going = false; }

        internal GateStep Update(long now, float x, float y, float speed, bool waiting, System.Func<Gate> look)
        {
            if (waiting) waitedAt = now;
            if (since < 0 || speed >= .5f) { since = now; lookedAt = long.MinValue / 2; }
            if (tries > 0 && new Spot(ax, ay, 0).To(x, y) > Configuration.GateLeaveM) tries = 0;
            // The game's flag for a red light drops out for some seconds. Never roll into a junction then.
            if (now - since < Configuration.GateWaitMs || now - waitedAt < Configuration.LightGapMs ||
                now - lookedAt < Configuration.GateLookMs) return GateStep.None;
            lookedAt = now;
            Gate gate = look();
            if (gate == Gate.None || gate == Gate.Busy) return GateStep.None;
            since = -1;
            if (gate == Gate.Kept) return GateStep.Stuck;
            if (tries >= Configuration.GateTries)
            {
                tries--;        // one more try if somebody says "retry"
                return GateStep.Stuck;
            }
            if (tries++ == 0) { ax = x; ay = y; }
            return GateStep.Go;
        }

        internal void Go(long now, float x, float y, float far)
        {
            Going = true; wentAt = now; fromX = x; fromY = y;
            metres = System.Math.Min(far, Configuration.GateFarM);
        }

        internal float Gone(float x, float y) => new Spot(fromX, fromY, 0).To(x, y);

        /// <summary>True as long as the car has to go on rolling.</summary>
        internal bool Rolling(long now, float x, float y, bool free) =>
            Going = Going && free && Gone(x, y) < metres && now - wentAt < Configuration.GateMs;

        /// <summary>
        /// Whether an arm lies across the way. Its corners are given as seen from the car: X to the right, Y ahead,
        /// Z above the ground. A raised arm stands beside the lane, or high above it. far: how far ahead it ends.
        /// </summary>
        internal static bool Across(Spot[] corners, float halfWidth, float front, out float far)
        {
            float left = float.MaxValue, right = float.MinValue, near = float.MaxValue, high = float.MinValue;
            far = float.MinValue;
            foreach (var c in corners)
            {
                left = System.Math.Min(left, c.X); right = System.Math.Max(right, c.X);
                near = System.Math.Min(near, c.Y); far = System.Math.Max(far, c.Y);
                high = System.Math.Max(high, c.Z);
            }
            return left < halfWidth && right > -halfWidth && right - left > 2f && high < Configuration.GateHighM &&
                   far > front - .5f && near < front + Configuration.GateReachM;
        }
    }

    /// <summary>A damaged car creeps along at 15 km/h, even though it cannot be destroyed.</summary>
    internal sealed class SlowWatch
    {
        private long since = -1, repairedAt = long.MinValue / 2;
        internal void Reset() { since = -1; }

        internal bool Update(long now, float speed, bool waiting)
        {
            if (waiting || speed < 1f || speed >= Configuration.SlowMps) { since = -1; return false; }
            if (since < 0) since = now;
            if (now - since < Configuration.SlowMs || now - repairedAt < Configuration.SlowAgainMs) return false;
            repairedAt = now;
            since = -1;
            return true;
        }
    }

    internal sealed class ArrivalWatch
    {
        private long since = -1;
        private float anchorX, anchorY;
        internal long ParkedMs { get; private set; }
        internal void Reset() { since = -1; ParkedMs = 0; }

        // The game's driver sometimes ends the trip a few metres outside the arrival radius. It will not move again,
        // while a car that only stands in traffic may still get closer.
        internal bool Update(long now, float distance, float speed, float x, float y, bool atLight, bool driverDone = false)
        {
            if (atLight || speed >= 0.5f || distance >= Configuration.NearDestinationRadius)
            {
                Reset();
                return false;
            }
            float dx = x - anchorX, dy = y - anchorY;
            if (since < 0 || dx * dx + dy * dy > 1f)
            {
                since = now;
                anchorX = x;
                anchorY = y;
            }
            ParkedMs = now - since;
            return ParkedMs >= (driverDone ? Configuration.NearParkedArriveMs : Configuration.NearStationaryArriveMs);
        }
    }
}
