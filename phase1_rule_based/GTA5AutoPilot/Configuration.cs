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
        public const int StuckStationaryMs = 90000;       // stationary this long elsewhere = stuck (must exceed red lights / jams)
        public const int QueuePatienceMs = 120000;        // wait this long behind a stopped driver before recovery steps
        public const int QueueStuckMs = 180000;           // stuck limit behind a stopped driver: long lines took 106 s
        public const int ArrivalBrakeTimeoutMs = 8000;    // give up braking politely after this and zero the speed
        public const int StateHeartbeatMs = 1000;         // TCP state heartbeat interval
        public const int MaxRouteStops = 20;
    }
}
