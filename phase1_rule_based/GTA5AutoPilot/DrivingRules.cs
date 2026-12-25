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
        internal static readonly DriveProfile[] All =
        {
            new DriveProfile("comfort", "舒适", "Comfort", .05f, 50, StopCars | StopPeds | Avoid | Lights),
            new DriveProfile("standard", "标准", "Standard", .20f, 80, StopCars | StopPeds | Avoid | Lights | ChangeLanes),
            new DriveProfile("sport", "运动", "Sport", .55f, 120, StopCars | StopPeds | Avoid | Lights | ChangeLanes | Shortcuts | Swerve),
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

    internal enum RecoveryStep { None, Replan, CheckReverse, Stuck }

    // Use actual displacement: bumping against a wall can produce noisy speed readings.
    internal sealed class RecoveryWatch
    {
        internal const int ReverseMs = 600;
        internal const int LongReverseMs = 1400;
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
