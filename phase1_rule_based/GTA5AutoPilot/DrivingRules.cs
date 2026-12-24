namespace GTA5AutoPilot
{
    internal sealed class DriveProfile
    {
        internal readonly string Id, Label;
        internal readonly float Aggression;
        internal readonly int Kmh, Flags;
        private const int StopCars = 1, StopPeds = 2, Swerve = 4, Avoid = 8 | 16 | 32,
                          Lights = 128, Shortcuts = 262144, ChangeLanes = 524288;
        private DriveProfile(string id, string label, float aggression, int kmh, int flags)
        {
            Id = id; Label = label; Aggression = aggression; Kmh = kmh; Flags = flags;
        }
        internal static readonly DriveProfile[] All =
        {
            new DriveProfile("comfort", "舒适", .05f, 50, StopCars | StopPeds | Avoid | Lights),
            new DriveProfile("standard", "标准", .20f, 80, StopCars | StopPeds | Avoid | Lights | ChangeLanes),
            new DriveProfile("sport", "运动", .55f, 120, StopCars | StopPeds | Avoid | Lights | ChangeLanes | Shortcuts | Swerve),
            new DriveProfile("wild", "狂野", .95f, 180, StopPeds | Avoid | ChangeLanes | Shortcuts | Swerve)
        };
        internal static int Find(string id) => System.Array.FindIndex(All, p => p.Id == id);
    }

    internal sealed class ArrivalWatch
    {
        private long since = -1;
        private float anchorX, anchorY;
        internal long ParkedMs { get; private set; }
        internal void Reset() { since = -1; ParkedMs = 0; }

        internal bool Update(long now, float distance, float speed, float x, float y, bool atLight)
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
            return ParkedMs >= Configuration.NearStationaryArriveMs;
        }
    }
}
