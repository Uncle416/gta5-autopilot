namespace GTA5AutoPilot
{
    /// <summary>
    /// Central configuration for all tunable parameters.
    /// Modify these values to adjust driving behavior.
    /// </summary>
    public static class Configuration
    {
        // --- Navigation ---
        public const int CommandServerPort = 21556;
        public const float DestinationArrivalRadius = 25f;    // Arrival threshold
        public const float NearDestinationRadius = 40f;       // "close enough" ring around the destination

        // Time-based watchdog (milliseconds on the script clock, which does not run while the game is paused).
        // All of these are untested starting values: calibrate on Windows.
        public const int ProgressCheckMs = 6000;          // progress check window
        public const int TaskSafetyReissueMs = 30000;     // re-issue the drive task at least this often when not progressing
        public const int NearStationaryArriveMs = 18000;  // stationary this long inside the near ring = "arrived (near)"
        public const int NearParkedArriveMs = 1000;       // the same once the game's driver has ended the trip by itself
        public const int StuckStationaryMs = 90000;       // stationary this long elsewhere = stuck; starts anew when a queue ends
        public const int ReplanMs = 12000;                // stationary this long = plan again, twice this = also try to back up
        public const int CagedMs = 15000;                 // rocking to and fro this long = try to back up, and again each time this passes
        public const float CagedRadius = 5f;              // ... without getting further away than this
        public const float SlowMps = 7f;                  // below this on an open road all the time = the car is broken
        public const int SlowMs = 45000;                  // ... repair it after this
        public const int SlowAgainMs = 120000;            // and not again before this
        public const int LightGapMs = 20000;              // the same right after a red light: the game's flag drops out for up to 15 s
        public const int QueuePatienceMs = 120000;        // wait this long behind a stopped driver before recovery steps
        public const int QueueStuckMs = 180000;           // stuck limit behind a stopped driver: long lines took 149 s
        public const float QueueSideM = 3f;               // that driver may stand this far to the side: 2.6 m was seen
        public const int ArrivalBrakeTimeoutMs = 8000;    // give up braking politely after this and zero the speed
        public const int StateHeartbeatMs = 1000;         // TCP state heartbeat interval
        public const int MaxRouteStops = 20;
        public const int MaxRoadPlaces = 20;              // per road search
        public const float RoadSearchRadius = 250f;       // a road this far from the place still counts
    }
}
