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
        public const int TaskSafetyReissueMs = 30000;     // re-issue the drive task this often while the car does not move
        public const int NearStationaryArriveMs = 18000;  // stationary this long inside the near ring = "arrived (near)"
        public const int NearParkedArriveMs = 1000;       // the same once the game's driver has ended the trip by itself
        public const int StuckStationaryMs = 90000;       // stationary this long elsewhere = stuck; starts anew when a queue ends
        public const int ReplanMs = 12000;                // stationary this long = plan again, twice this = also try to back up
        public const int CagedMs = 15000;                 // rocking to and fro this long = try to back up, and again each time this passes
        public const float BackUpM = 3.5f;                // back up this far; must stay inside CagedRadius, or "stuck" starts anew
        public const float BackUpMps = 2f;
        public const int BackUpMs = 4000;                 // ... or for this long
        public const int BackLookMs = 250;                // look behind this often while backing up
        public const int FreeMs = 5000;                   // "get free" is only for a car that has stood this long
        public const float FreeBackM = 8f;                // ... back up this far for it, or less where there is no room
        public const int FreeTries = 2;                   // this often at one place; then the car counts as stuck
        public const float CagedRadius = 5f;              // ... without getting further away than this
        public const float PenRadius = 40f;               // not further away than this, however much the car moves ...
        public const int PenMs = 180000;                  // ... for this long without lights and queues = stuck
        public const int PenAgainMs = 90000;              // the same on the second try, when the car is still in the same trap
        public const int GateWaitMs = 6000;               // standing this long in front of a barrier arm = the driver will not go on
        public const int GateLookMs = 1000;               // look for an arm this often while standing
        public const float GateReachM = 9f;               // ... this far ahead of the bumper
        public const float GateHighM = 2f;                // an arm above this is open
        public const float GateMps = 4f;                  // roll through at this speed
        public const float GateFarM = 14f;                // ... and no further than this
        public const int GateMs = 6000;                   // ... nor longer
        public const int GateTries = 2;
        public const float GateLeaveM = 15f;              // this far away from the last try: another barrier
        public const float SlowMps = 7f;                  // below this on an open road all the time = the car is broken
        public const int SlowMs = 45000;                  // ... repair it after this
        public const int SlowAgainMs = 120000;            // and not again before this
        public const float HopM = 350f;                   // following the GPS line: aim this far ahead on it
        public const float HopSpreadM = 100f;             // ... or up to this much nearer, where the line meets a road node
        public const float HopRenewM = 150f;              // aim anew after this distance, long before the car brakes for the aim
        public const float HopNearM = 60f;                // ... or this close to the aim, after a short cut
        public const float CloseHopM = 100f;              // around an obstacle: aim so near that the driver's own way is out of reach
        public const float CloseSpreadM = 30f;
        public const float CloseRenewM = 40f;
        public const float CloseNearM = 40f;
        public const float CloseForM = 300f;              // ... for this long, and to the end if the stop is not much further
        public const int CloseKmh = 50;                   // the driver brakes for an aim this near
        public const int HopPauseMs = 2000;               // never more often than this
        public const int LineLostMs = 5000;               // without a line for this long, drive as usual again
        public const int PullKmh = 40;                    // "stop up ahead": go no faster than this while looking for a place
        public const float PullBrakeMps2 = 3f;            // ... and brake no harder than this
        public const float PullMinM = 25f;                // look this far beyond the braking distance
        public const float PullRangeM = 120f;             // ... and over this length of road
        public const int PullSearchMs = 500;
        public const float PullGiveUpM = 1500f;           // no place on this length of road, or for this long: drive on
        public const int PullGiveUpMs = 180000;
        public const int PullApproachMs = 30000;          // not there after this: look for another place
        public const float PullParkM = 15f;               // head for the roadside this far beyond the braking distance
        public const float PullStraightM = 8f;            // drive the last metres along the edge, so that the car stands straight
        public const float PullEdgeMps = 5f;              // speed from there on
        public const int PullParkMs = 25000;              // still not parked after this: stop on the spot
        public const float PullNearM = 5f;                // this close to the place along the road counts as parked there
        public const float PullAsideM = 1.5f;             // ... and this close sideways
        public const float PullPassedM = 15f;             // this far beyond it: missed
        public const int PullHeldUpMs = 8000;             // standing this long elsewhere: something is in the way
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
