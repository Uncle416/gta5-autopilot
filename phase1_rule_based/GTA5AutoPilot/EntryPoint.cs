using System;
using System.Collections.Generic;
using System.IO;
using System.Windows.Forms;
using GTA;
using GTA.Math;
using GTA.Native;
using GTA5AutoPilot.Networking;
using Newtonsoft.Json.Linq;

namespace GTA5AutoPilot
{
    public class EntryPoint : Script
    {
        private WaypointManager _waypointManager;
        private TcpCommandServer _tcpServer;

        private bool _autoPilotEnabled;
        private int _arrivalDisplayTimer;
        private int _statusCounter, _nameTries = 200;

        // Keyboard
        private readonly NavigationChat _chat = new NavigationChat();
        private bool _showQueue;

        private int _agentId;
        private bool _agentStartedHere;             // the connected assistant is ours and gives way to one started by hand
        private readonly Assistant _assistant;
        private readonly bool _autoStart;           // from GTA5AutoPilot.ini, like the language
        private readonly string _language;
        private bool _assistantTried;
        private long _agentSubtitleUntil;

        // Script clock in milliseconds. Advances only while OnTick runs (so not while the
        // game is paused or the map is open) and is independent of frame rate.
        private readonly System.Diagnostics.Stopwatch _wall = System.Diagnostics.Stopwatch.StartNew();
        private long _lastWallMs;
        private long _clockMs;

        // Drive task / progress watchdog
        private bool _needsIssue;          // issue the drive task on the next driving tick
        private long _lastIssueMs;
        private long _windowStartMs;
        private Vector3 _windowStartPos;
        private readonly RecoveryWatch _recovery = new RecoveryWatch();
        private readonly PenWatch _pen = new PenWatch();
        private readonly SlowWatch _slow = new SlowWatch();
        private readonly GateWatch _gate = new GateWatch();
        private Prop _arm;                  // the barrier arm in front of the car
        private float _armFar;              // how far ahead it ends
        private readonly LineFollower _line = new LineFollower();
        private readonly PullOver _pull = new PullOver();
        private string _edgeFrom;          // how the edge of the road was found, for the logs
        private float _edgeM;               // metres from the lane to that edge
        private readonly BackUp _back = new BackUp();
        private long _backLookMs;           // look behind again then
        private readonly FreeTries _free = new FreeTries();
        private int _legRetries;

        // Arrival braking
        private bool _arrivalStopping;
        private long _arrivalStopStartMs;
        private Waypoint _arrivedWaypoint;
        private bool _arrivedNear;
        private float _arrivedDist;

        // Mission bookkeeping (protocol v2)
        private string _missionId;
        private int _localMissionCounter;
        private int _skippedCount;
        private string _blockedReason;
        private long _eventSeq;
        private long _stateSeq;
        private long _lastHeartbeatMs;
        private bool _tcpErrorShown;

        // Auto-detect map blip after closing map
        private Vector3 _lastKnownBlipPos;
        private bool _hasOwnGps;
        private Vector3 _ownGpsPos;

        // Runtime tunable (Num4/Num5)
        private int _profileIndex = 1;
        private DriveProfile Profile => DriveProfile.All[_profileIndex];
        private readonly ArrivalWatch _near = new ArrivalWatch();
        private readonly Protection _protection = new Protection();
        private bool _protect;      // for test drives: from GTA5AutoPilot.ini, or what the assistant asked for since
        private readonly Hotkeys _keys = new Hotkeys(null, null);
        private readonly RoadFinder _roads = new RoadFinder();
        private bool _atLight;
        private bool _queued;
        private long _queueCheckMs;
        private int _suppressStatusTicks;

        private readonly string _logPath;
        private string _logError;          // first failed write, reported in the state

        public EntryPoint()
        {
            // Not in the game folder: the running game keeps the files there locked against writing.
            _logPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    "GTA5AutoPilot", "GTA5AutoPilot.log");
            _assistant = new Assistant(Path.GetDirectoryName(BaseDirectory), Path.ChangeExtension(Filename, ".ini"));
            try
            {
                _protect = Settings.GetValue("Testing", "Protection", false);
                _autoStart = Settings.GetValue("Assistant", "AutoStart", true);
                _language = Settings.GetValue("Assistant", "Language", "auto").Trim().ToLowerInvariant();
                _keys = new Hotkeys(Settings.GetValue("Keys", "Chat", ""), Settings.GetValue("Keys", "Stop", ""));
            }
            catch (Exception ex) { WriteLog("settings: " + ex.Message); }
            Tick += OnTick;
            KeyDown += OnKeyDown;
            KeyUp += OnKeyUp;
            Aborted += OnAborted;
            Interval = 0;

            _waypointManager = new WaypointManager();

            // The server never calls into the game; requests are drained in OnTick.
            _tcpServer = new TcpCommandServer(Configuration.CommandServerPort);
            _tcpServer.Start();

            string version = GetType().Assembly.GetName().Version.ToString(3);
            WriteLog("GTA5AutoPilot " + version + ", protection for test drives: " + (_protect ? "on" : "off"));
            GTA.UI.Screen.ShowSubtitle("GTA5AutoPilot " + version + " ready | " + ChatKeys + ": Agent" + (_protect ? " | test protection on" : "")
                                         + (_keys.Problem == null ? "" : "~n~" + _keys.Problem), _keys.Problem == null ? 3000 : 10000);
            if (_keys.Problem != null) WriteLog("settings: " + _keys.Problem);
        }

        private void OnAborted(object sender, EventArgs e)
        {
            // Free the port when SHVDN reloads scripts.
            _chat.Dispose();
            _assistant.Stop();
            try { _tcpServer?.Stop(); } catch { }
            try { _protection.Release(); } catch { }
        }

        // =====================================================================
        //  Tick
        // =====================================================================

        private void OnTick(object sender, EventArgs e)
        {
            AdvanceClock();
            if (_chat.Active) TellChat();
            if (_chat.Focused)              // the mouse is for the window now, not for looking around
            {
                Game.DisableControlThisFrame(GTA.Control.LookLeftRight);
                Game.DisableControlThisFrame(GTA.Control.LookUpDown);
            }

            // ---- TCP: execute queued requests on the script thread ----
            DrainTcpRequests();
            _roads.Update(_clockMs);
            if (!_assistantTried && _clockMs > 2000)
            {
                _assistantTried = true;
                _chat.English = _language == "en" || _language != "zh" && !GameIsChinese();
                if (!_autoStart) WriteLog("assistant: not started, AutoStart is off");
                else if (!_assistant.Installed) WriteLog("assistant: not started, the folder GTA5AutoPilot is not in the game folder");
                else if (!_tcpServer.IsConnected(_agentId)) StartAssistant();
            }
            if (!_tcpErrorShown && _tcpServer.LastError != null)
            {
                _tcpErrorShown = true;
                GTA.UI.Screen.ShowSubtitle("TCP server error: " + _tcpServer.LastError, 5000);
            }

            while (_chat.Notes.TryDequeue(out var note)) WriteLog("chat window: " + note);
            while (_chat.Inputs.TryDequeue(out var input))
            {
                if (input.owner != _agentId || !_tcpServer.IsConnected(_agentId))
                {
                    _chat.Reply(_chat.Text("助手已断开，请重新启动导航助手。", "The assistant is gone. Please start it again."),
                                "done", input.owner);
                    continue;
                }
                _tcpServer.Send(_agentId, Serialize(new JObject
                {
                    ["type"] = "event", ["event"] = input.text == null ? "chat_closed" : "user_input",
                    ["text"] = input.text
                }));
            }

            // Auto-detect map blip after closing map (OnTick suspended while map open)
            if (_statusCounter % 10 == 0)
            {
                Vector3 blip = ReadMapBlipPos();
                if (blip != Vector3.Zero && WaypointManager.Distance2D(blip, _lastKnownBlipPos) > 3f)
                {
                    _lastKnownBlipPos = blip;
                    // Ignore the GPS marker this script placed itself (its Z differs from the stored stop).
                    bool isOwn = _hasOwnGps && WaypointManager.Distance2D(blip, _ownGpsPos) < 10f;
                    if (!isOwn && !_waypointManager.ContainsNear(blip, 5f))
                    {
                        _waypointManager.AddWaypoint(new Waypoint($"WP{_waypointManager.TotalCount + 1}", blip));
                        SetGpsToCurrent();
                        Emit("route_loaded", new JObject { ["mode"] = "map", ["queue"] = QueueJson() });
                        GTA.UI.Screen.ShowSubtitle(
                            $"WP {_waypointManager.TotalCount} added | {_waypointManager.TotalCount} total", 3000);
                    }
                }
                if (blip == Vector3.Zero)
                    _lastKnownBlipPos = Vector3.Zero;
            }

            // ---- State heartbeat for TCP clients ----
            if (_tcpServer.ClientCount > 0 && _clockMs - _lastHeartbeatMs >= Configuration.StateHeartbeatMs)
            {
                _lastHeartbeatMs = _clockMs;
                _tcpServer.Broadcast(Serialize(BuildState()));
            }

            Ped self = Game.Player.Character;
            Vehicle own = self?.CurrentVehicle;
            if (_protection.Update(_protect && _autoPilotEnabled, _clockMs, self, own) && own.HasDamageDecals)
                Repair(own, "protected");

            if (_clockMs < _lookUntil) TurnCamera(self);

            if (!_autoPilotEnabled)
            {
                _near.Reset();
                _atLight = false;
                _statusCounter++;
                return;
            }

            var driver = Game.Player.Character;
            Vehicle vehicle = (driver != null && driver.Exists()) ? driver.CurrentVehicle : null;

            // ---- Preconditions: report instead of silently idling ----
            bool needsVehicle = _waypointManager.State == NavigateState.Driving || _arrivalStopping;
            string blocked = null;
            if (needsVehicle)
            {
                if (driver == null || !driver.Exists() || driver.IsDead) blocked = "player_dead";
                else if (vehicle == null || !vehicle.Exists()) blocked = "no_vehicle";
                else if (vehicle.IsDead) blocked = "vehicle_destroyed";
            }
            if (blocked != _blockedReason)
            {
                _blockedReason = blocked;
                if (blocked != null)
                {
                    Emit("blocked", new JObject { ["reason"] = blocked });
                    GTA.UI.Screen.ShowSubtitle("AutoPilot paused: " + blocked, 4000);
                    _suppressStatusTicks = 120;
                }
                else
                {
                    Emit("unblocked");
                    _needsIssue = true;   // the old native task is gone; issue a fresh one
                    ResetRecovery();
                }
            }
            if (blocked != null) { _near.Reset(); _atLight = false; _statusCounter++; return; }

            if (driver == null || !driver.Exists() || driver.IsDead) return;
            if (vehicle == null || !vehicle.Exists() || vehicle.IsDead) return;

            // ---- Arrival braking: keep braking until fully stopped ----
            if (_arrivalStopping)
            {
                bool timedOut = _clockMs - _arrivalStopStartMs > Configuration.ArrivalBrakeTimeoutMs;
                if (vehicle.Speed > 0.5f && !timedOut)
                {
                    // Loop brake: re-apply temp action while still moving
                    Function.Call(Hash.TASK_VEHICLE_TEMP_ACTION, driver, vehicle, 1, 500);
                }
                else
                {
                    // Stopped (or gave up waiting) — process arrival
                    Function.Call(Hash.SET_VEHICLE_FORWARD_SPEED, vehicle, 0f);
                    _arrivalStopping = false;
                    ResetRecovery();
                    if (vehicle.HasDamageDecals) Repair(vehicle, "arrived");
                    FinishArrival();
                }
                return; // skip driving logic while braking
            }

            // ---- Driving ----
            if (_waypointManager.State == NavigateState.Driving)
            {
                Waypoint target = _waypointManager.Current;
                if (target != null)
                {
                    Vector3 dest = target.Position;
                    Vector3 pos = vehicle.Position;
                    float distToDest = WaypointManager.Distance2D(pos, dest);

                    bool atLight = vehicle.Speed < 1f &&
                        Function.Call<bool>(Hash.IS_VEHICLE_STOPPED_AT_TRAFFIC_LIGHTS, vehicle);
                    _atLight = atLight;
                    if (_needsIssue) { ResetRecovery(); _pull.Again(); }
                    if (_gate.Going && RollThrough(driver, vehicle, dest)) { _statusCounter++; return; }
                    if (_pull.On && PullingOver(driver, vehicle, distToDest)) { _statusCounter++; return; }
                    string order = null;        // why the driver gets a new one
                    if (_back.Going)
                    {
                        bool room = true;
                        if (_clockMs >= _backLookMs)
                        {
                            _backLookMs = _clockMs + Configuration.BackLookMs;
                            room = NothingBehind(driver, vehicle, 1f);
                        }
                        if (_back.Update(_clockMs, pos.X, pos.Y, atLight || !room))
                        {
                            Function.Call(Hash.TASK_VEHICLE_TEMP_ACTION, driver, vehicle, 22, 300);
                            if (vehicle.Speed > Configuration.BackUpMps)
                                Function.Call(Hash.SET_VEHICLE_FORWARD_SPEED, vehicle, -Configuration.BackUpMps);
                            _statusCounter++;
                            return;
                        }
                        order = "reversed";
                        StartProgressWindow(pos);
                        Emit("recovery", new JObject { ["action"] = "resume", ["moved_m"] = Round1(_back.Gone(pos.X, pos.Y)) });
                    }
                    var step = _recovery.Update(_clockMs, pos.X, pos.Y, vehicle.Speed, distToDest, atLight,
                                                !atLight && QueuedBehindDriver(vehicle));
                    if (_pen.Update(_clockMs, pos.X, pos.Y, atLight || _recovery.Queuing, _legRetries > 0))
                        step = RecoveryStep.Stuck;
                    if (step != RecoveryStep.Stuck && distToDest > Configuration.NearDestinationRadius)
                    {
                        var gate = _gate.Update(_clockMs, pos.X, pos.Y, vehicle.Speed, atLight || _recovery.Queuing,
                                                () => LookForGate(driver, vehicle));
                        if (gate == GateStep.Go)
                        {
                            _gate.Go(_clockMs, pos.X, pos.Y, _armFar - vehicle.Model.Dimensions.Item1.Y + 1f);
                            Emit("recovery", new JObject { ["action"] = "gate", ["model"] = _arm.Model.Hash,
                                ["stationary_ms"] = _recovery.HeldMs });
                            return;
                        }
                        if (gate == GateStep.Stuck) step = RecoveryStep.Stuck;
                    }
                    if (step == RecoveryStep.CheckReverse) TakeLine(target);
                    if (_slow.Update(_clockMs, vehicle.Speed, atLight || _recovery.Queuing)) Repair(vehicle, "slow");
                    bool driverDone = driver.GetScriptTaskStatus(ScriptTaskNameHash.VehicleDriveToCoordLongrange)
                                      == ScriptTaskStatus.Finished;
                    // Issue task once, reissue only if genuinely not progressing.
                    // NPCs drive well because their task isn't constantly reset.
                    if (_needsIssue || order != null) _line.Renew();
                    if (_line.On && !atLight)
                    {
                        if (_line.Update(_clockMs, pos.X, pos.Y, GpsLine, OffNode)) order = "gps_line";
                        if (!_line.On) Emit("gps_follow", new JObject { ["on"] = false, ["stop"] = StopJson(target) });
                    }
                    if (_needsIssue)
                    {
                        _near.Reset();
                        _needsIssue = false;
                        order = "start";
                        StartProgressWindow(pos);
                    }
                    else if (_clockMs - _windowStartMs >= Configuration.ProgressCheckMs)
                    {
                        if (DriveOrder.SendAgain(atLight || _recovery.Queuing, driverDone,
                            WaypointManager.Distance2D(pos, _windowStartPos), _clockMs - _lastIssueMs))
                            order = driverDone ? "driver_done" : "standing";
                        StartProgressWindow(pos);
                    }

                    if (step == RecoveryStep.CheckReverse && CanBackUp(driver, vehicle))
                    {
                        StartBackUp(pos, Configuration.BackUpM);
                        return;
                    }
                    if (step == RecoveryStep.Replan || step == RecoveryStep.CheckReverse)
                    {
                        order = "replan";
                        Emit("recovery", new JObject { ["action"] = "replan",
                            ["stationary_ms"] = _recovery.HeldMs });
                    }
                    if (order != null) IssueDriveTask(driver, vehicle, Aim(dest), order);

                    bool reached = !atLight && distToDest < Configuration.DestinationArrivalRadius;
                    bool nearAndParked = _near.Update(_clockMs, distToDest, vehicle.Speed, pos.X, pos.Y, atLight,
                                                      driverDone);

                    if (reached || nearAndParked)
                    {
                        _near.Reset();
                        _arrivedWaypoint = target;
                        _arrivedNear = !reached;
                        _arrivedDist = distToDest;
                        _arrivalStopping = true;
                        _arrivalStopStartMs = _clockMs;
                        Function.Call(Hash.CLEAR_PED_TASKS, driver);
                    }
                    else if (step == RecoveryStep.Stuck)
                    {
                        EnterStuck(driver, target, distToDest);
                    }
                }
            }

            // Waiting at intermediate — show prompt until user responds
            if (_waypointManager.State == NavigateState.Waiting)
            {
                _arrivalDisplayTimer--;
                if (_arrivalDisplayTimer > 0)
                {
                    if (_arrivalDisplayTimer % 60 == 0 || _arrivalDisplayTimer == 300)
                        GTA.UI.Screen.ShowSubtitle(_waypointManager.GetCurrentPrompt(AnswerKeys("go on")), 3000);
                }
            }

            // ---- Status (suppressed while special subtitle is active) ----
            _statusCounter++;
            if (_suppressStatusTicks > 0) _suppressStatusTicks--;
            if (!_chat.Active && _statusCounter % 30 == 0 && _clockMs >= _agentSubtitleUntil)
            {
                if (_showQueue)
                {
                    GTA.UI.Screen.ShowSubtitle(_waypointManager.GetQueueString(), 800);
                }
                else if (_arrivalDisplayTimer > 0 || _suppressStatusTicks > 0)
                {
                    // suppress normal status
                }
                else if (_waypointManager.State == NavigateState.Stuck)
                {
                    GTA.UI.Screen.ShowSubtitle(
                        $"STUCK -> {_waypointManager.CurrentWaypointName}~n~{AnswerKeys("retry")}", 1000);
                }
                else
                {
                    string status = _waypointManager.GetStatusString(vehicle);
                    if (string.IsNullOrEmpty(status))
                        status = _waypointManager.State == NavigateState.Waiting ? "WAITING" : "Idle";
                    GTA.UI.Screen.ShowSubtitle(
                        $"AI | {status} | {vehicle.Speed * 3.6f:F0}km/h", 1000);
                }
            }
        }

        private void AdvanceClock()
        {
            long now = _wall.ElapsedMilliseconds;
            long dt = now - _lastWallMs;
            _lastWallMs = now;
            if (dt < 0) dt = 0;
            if (dt > 250) dt = 250; // game was paused / map open / long hitch: do not count it
            _clockMs += dt;
        }

        private void StartProgressWindow(Vector3 pos)
        {
            _windowStartMs = _clockMs;
            _windowStartPos = pos;
        }

        private void ResetRecovery()
        {
            _recovery.Reset();
            _slow.Reset();
            _gate.Reset();
            _back.Reset();
        }

        // True behind a stopped car in our lane that has a driver. Parked cars have none and do not count.
        private bool QueuedBehindDriver(Vehicle vehicle)
        {
            if (vehicle.Speed >= 1f) { _queued = false; _queueCheckMs = 0; return false; }
            if (_clockMs < _queueCheckMs) return _queued;
            _queueCheckMs = _clockMs + 500;
            _queued = false;
            float front = vehicle.Model.Dimensions.Item2.Y;
            foreach (var other in World.GetNearbyVehicles(vehicle.Position, 25f))
            {
                if (other == null || !other.Exists() || other == vehicle || other.Speed >= 1f) continue;
                Vector3 offset = other.Position - vehicle.Position;
                float ahead = Vector3.Dot(offset, vehicle.ForwardVector);
                float gap = ahead - front + other.Model.Dimensions.Item1.Y;     // rear extent is negative
                if (ahead <= 0 || gap > 8f || System.Math.Abs(offset.Z) > 3f ||
                    System.Math.Abs(Vector3.Dot(offset, vehicle.RightVector)) > Configuration.QueueSideM ||
                    Vector3.Dot(other.ForwardVector, vehicle.ForwardVector) < 0.7f) continue;
                Ped driver = other.Driver;
                if ((driver != null && driver.Exists() && driver.IsAlive) ||
                    Function.Call<bool>(Hash.IS_ENTITY_ATTACHED_TO_ANY_VEHICLE, other))   // trailer
                {
                    _queued = true;
                    break;
                }
            }
            return _queued;
        }

        // Arms of barriers. The first two were seen in front of the standing car. Never those of railway crossings.
        private static readonly string[] ArmNames =
        {
            "prop_sec_barrier_ld_01a", "prop_sec_barrier_ld_02a", "prop_sec_barier_02a", "prop_sec_barier_02b",
            "prop_sec_barier_03a", "prop_sec_barier_03b", "prop_sec_barier_04a", "prop_sec_barier_04b"
        };
        private Model[] _arms;

        private Gate LookForGate(Ped driver, Vehicle car)
        {
            var size = car.Model.Dimensions;
            float front = size.Item2.Y;
            _arm = null;
            _arms = _arms ?? System.Array.ConvertAll(ArmNames, name => new Model(name));
            foreach (var prop in World.GetNearbyProps(car.Position, front + Configuration.GateReachM + 8f, _arms))
            {
                if (prop == null || !prop.Exists()) continue;
                var box = prop.Model.Dimensions;
                var corners = new Spot[8];
                for (int i = 0; i < 8; i++)
                    corners[i] = ToSpot(car.GetPositionOffset(prop.GetOffsetPosition(new Vector3(
                        (i & 1) == 0 ? box.Item1.X : box.Item2.X, (i & 2) == 0 ? box.Item1.Y : box.Item2.Y,
                        (i & 4) == 0 ? box.Item1.Z : box.Item2.Z))) - new Vector3(0, 0, size.Item1.Z));
                if (!GateWatch.Across(corners, size.Item2.X, front, out float far) || _arm != null && far <= _armFar) continue;
                _arm = prop;
                _armFar = far;
            }
            if (_arm == null) return Gate.None;
            // Soldiers and prison guards behind these. Better to turn back.
            string zone = Function.Call<string>(Hash.GET_NAME_OF_ZONE, _arm.Position.X, _arm.Position.Y, _arm.Position.Z);
            if (zone == "ARMYB" || zone == "JAIL") return Gate.Kept;
            float z = size.Item1.Z + 1f;
            foreach (float x in new[] { -size.Item2.X * .85f, 0f, size.Item2.X * .85f })
                if (Probe(car, new Vector3(x, front - .3f, z), new Vector3(x, _armFar + front - size.Item1.Y + 1f, z), 1) != false)
                    return Gate.Busy;
            return GateFree(driver, car) ? Gate.Arm : Gate.Busy;
        }

        // Nobody in the way, and no traffic coming along a road just behind the barrier.
        private static bool GateFree(Ped driver, Vehicle car)
        {
            float half = car.Model.Dimensions.Item2.X, front = car.Model.Dimensions.Item2.Y;
            foreach (var other in World.GetNearbyVehicles(car.Position, 35f))
            {
                if (other == null || !other.Exists() || other == car) continue;
                Vector3 at = car.GetPositionOffset(other.Position);
                if (at.Y < front || at.Y > 22f || System.Math.Abs(at.Z) > 4f) continue;
                if (System.Math.Abs(at.X) < half + 2f || other.Speed > 2f) return false;
            }
            foreach (var ped in World.GetNearbyPeds(car.Position, 20f))
            {
                if (ped == null || !ped.Exists() || ped == driver || ped.IsInVehicle()) continue;
                Vector3 at = car.GetPositionOffset(ped.Position);
                if (at.Y > 0f && at.Y < 18f && System.Math.Abs(at.X) < half + 1.5f && System.Math.Abs(at.Z) < 3f) return false;
            }
            return true;
        }

        /// <summary>Straight on, slowly, through the arm. False when that is over and the driver takes over again.</summary>
        private bool RollThrough(Ped driver, Vehicle car, Vector3 dest)
        {
            Vector3 pos = car.Position;
            if (_gate.Rolling(_clockMs, pos.X, pos.Y, _arm != null && _arm.Exists() && GateFree(driver, car)))
            {
                Function.Call(Hash.SET_ENTITY_NO_COLLISION_ENTITY, _arm, car, true);    // for this frame
                Function.Call(Hash.TASK_VEHICLE_TEMP_ACTION, driver, car, 9, 300);
                if (car.Speed > Configuration.GateMps)
                    Function.Call(Hash.SET_VEHICLE_FORWARD_SPEED, car, Configuration.GateMps);
                return true;
            }
            Emit("recovery", new JObject { ["action"] = "gate_done", ["moved_m"] = Round1(_gate.Gone(pos.X, pos.Y)) });
            IssueDriveTask(driver, car, Aim(dest), "gate");
            StartProgressWindow(pos);
            return false;
        }

        /// <summary>The driver's own way led into this. The purple line is another one, along roads that are open to everybody.</summary>
        private void TakeLine(Waypoint goal)
        {
            if (_line.Close) _line.Renew();
            else StartLine(goal, true);
        }

        private void StartLine(Waypoint goal, bool close)
        {
            if (!Function.Call<bool>(Hash.IS_WAYPOINT_ACTIVE)) SetGpsToCurrent();
            _line.Start(ToSpot(goal.Position), close);
            Emit("gps_follow", new JObject { ["on"] = true, ["stop"] = StopJson(goal) });
        }

        private void StartBackUp(Vector3 from, float metres)
        {
            _back.Start(_clockMs, from.X, from.Y, metres);
            _backLookMs = _clockMs + Configuration.BackLookMs;
            Emit("recovery", new JObject { ["action"] = "reverse", ["stationary_ms"] = _recovery.HeldMs, ["room_m"] = metres });
        }

        /// <summary>
        /// Somebody who sees the screen says that something blocks the way. The probes here miss much of that, such as a
        /// gate made of bars. Returns what is done: "reverse", "line" (no room behind) or "stuck" (tried here before).
        /// </summary>
        private string GetFree(out string error)
        {
            error = "invalid_state";
            Waypoint goal = _waypointManager.Current;
            Ped driver = Game.Player.Character;
            Vehicle car = driver != null && driver.Exists() ? driver.CurrentVehicle : null;
            if (!_autoPilotEnabled || _blockedReason != null || _arrivalStopping || goal == null ||
                _waypointManager.State != NavigateState.Driving || car == null || !car.Exists() || car.IsDead) return null;

            error = "not_stuck";
            Vector3 pos = car.Position;
            float left = WaypointManager.Distance2D(pos, goal.Position);
            if (_needsIssue || _back.Going || _gate.Going || _pull.On || _atLight || car.Speed >= .5f || !_recovery.Unexplained ||
                left <= Configuration.NearDestinationRadius || QueuedBehindDriver(car)) return null;

            error = null;
            if (!_free.Again(pos.X, pos.Y))
            {
                EnterStuck(driver, goal, left);
                return "stuck";
            }
            TakeLine(goal);
            for (float metres = Configuration.FreeBackM; metres >= Configuration.BackUpM; metres -= 1.5f)
            {
                if (!FreeBehind(driver, car, metres)) continue;
                StartBackUp(pos, metres);
                return "reverse";
            }
            return "line";
        }

        // Synchronous probes only on the second recovery attempt. Unknown results veto reversing.
        private static bool? Probe(Vehicle vehicle, Vector3 from, Vector3 to, int mask)
        {
            var a = vehicle.GetOffsetPosition(from);
            var b = vehicle.GetOffsetPosition(to);
            int test = Function.Call<int>(Hash.START_EXPENSIVE_SYNCHRONOUS_SHAPE_TEST_LOS_PROBE,
                a.X, a.Y, a.Z, b.X, b.Y, b.Z, mask, vehicle, 0);
            using (var hit = new OutputArgument())
            using (var end = new OutputArgument())
            using (var normal = new OutputArgument())
            using (var entity = new OutputArgument())
            {
                int result = Function.Call<int>(Hash.GET_SHAPE_TEST_RESULT, test, hit, end, normal, entity);
                if (result != 2) return null;
                return hit.GetResult<bool>();
            }
        }

        // Nobody and nothing behind the car, and no traffic coming up.
        private static bool NothingBehind(Ped driver, Vehicle v, float metres)
        {
            var bounds = v.Model.Dimensions;
            float rear = bounds.Item1.Y, width = bounds.Item2.X;
            foreach (var other in World.GetNearbyVehicles(v.Position, 30f))
            {
                if (other == null || !other.Exists() || other == v) continue;
                Vector3 at = v.GetPositionOffset(other.Position);
                if (at.Y < 0f && System.Math.Abs(at.X) < width + 2f && System.Math.Abs(at.Z) < 4f &&
                    (at.Y > rear - metres - 4f || other.Speed > 2f)) return false;
            }
            foreach (var ped in World.GetNearbyPeds(v.Position, metres + 10f))
            {
                if (ped == null || !ped.Exists() || ped == driver || ped.IsInVehicle()) continue;
                Vector3 at = v.GetPositionOffset(ped.Position);
                if (at.Y < 0f && at.Y > rear - metres - 2f && System.Math.Abs(at.X) < width + 1f &&
                    System.Math.Abs(at.Z) < 3f) return false;
            }
            float z = bounds.Item1.Z + 0.55f;
            foreach (float x in new[] { -width * .85f, 0f, width * .85f })
                if (Probe(v, new Vector3(x, rear + .3f, z), new Vector3(x, rear - metres - 1, z), 511) != false) return false;
            return true;
        }

        // The same with solid ground all the way.
        private static bool FreeBehind(Ped driver, Vehicle v, float metres)
        {
            if (!v.Model.IsCar || !v.IsOnAllWheels || v.Driver != driver ||
                Function.Call<bool>(Hash.IS_VEHICLE_ATTACHED_TO_TRAILER, v)) return false;
            var bounds = v.Model.Dimensions;
            float front = bounds.Item2.Y, rear = bounds.Item1.Y, width = bounds.Item2.X, z = bounds.Item1.Z + 0.55f;
            if (front <= 0 || rear >= 0 || front - rear > 6f || width <= 0 || width > 1.3f) return false;
            foreach (float x in new[] { -width * .85f, 0f, width * .85f })
                for (float far = metres; far > 0; far -= Configuration.BackUpM)
                    if (Probe(v, new Vector3(x, rear - far, z), new Vector3(x, rear - far, z - 1.3f), 1) != true) return false;
            return NothingBehind(driver, v, metres);
        }

        // For backing up without anybody having seen why the car stands: a wall in front, and nobody around at all.
        private static bool CanBackUp(Ped driver, Vehicle v)
        {
            foreach (var other in World.GetNearbyVehicles(v.Position, 9f))
                if (other != v) return false;
            foreach (var ped in World.GetNearbyPeds(v.Position, 9f))
                if (ped != driver) return false;

            var bounds = v.Model.Dimensions;
            float front = bounds.Item2.Y, width = bounds.Item2.X, z = bounds.Item1.Z + 0.55f;
            foreach (float x in new[] { -width * .85f, 0f, width * .85f })
                // Something solid in front, the world or an object like a bollard.
                if (Probe(v, new Vector3(x, front - .8f, z), new Vector3(x, front + .8f, z), 1 | 16) == true)
                    return FreeBehind(driver, v, Configuration.BackUpM);
            return false;
        }

        // Slot 0 is the marker on the map. The line belongs to it, and it always marks the current stop.
        private static bool GpsLine(float metres, out Spot spot)
        {
            using (var found = new OutputArgument())
            {
                bool ok = Function.Call<bool>(Hash.GET_POS_ALONG_GPS_TYPE_ROUTE, found, true, metres, 0);
                Vector3 at = ok ? found.GetResult<Vector3>() : Vector3.Zero;
                spot = new Spot(at.X, at.Y, at.Z);
                return ok;
            }
        }

        private static float OffNode(Spot spot) =>
            PathFind.GetClosestVehicleNodePosition(new Vector3(spot.X, spot.Y, spot.Z), out Vector3 node,
                                                   GetClosestVehicleNodeFlags.IncludeSwitchedOffNodes)
                ? spot.To(node.X, node.Y) : float.MaxValue;

        private Vector3 Aim(Vector3 dest) => _line.On ? ToVector(_line.Aim) : dest;
        private static Vector3 ToVector(Spot spot) => new Vector3(spot.X, spot.Y, spot.Z);
        private static Spot ToSpot(Vector3 at) => new Spot(at.X, at.Y, at.Z);
        private float CruiseMps => System.Math.Min(Profile.Kmh, _pull.On ? Configuration.PullKmh :
            _line.Close ? Configuration.CloseKmh : int.MaxValue) / 3.6f;

        private void IssueDriveTask(Ped driver, Vehicle vehicle, Vector3 dest, string reason,
                                    float stopWithinM = Configuration.DestinationArrivalRadius)
        {
            // Not guesswork any more when the car does something odd: every order is in the logs.
            Emit("drive_order", new JObject { ["reason"] = reason, ["x"] = dest.X, ["y"] = dest.Y });
            Function.Call(Hash.SET_DRIVER_ABILITY, driver, 1.0f);
            Function.Call(Hash.SET_DRIVER_AGGRESSIVENESS, driver, Profile.Aggression);
            Function.Call(Hash.TASK_VEHICLE_DRIVE_TO_COORD_LONGRANGE,
                driver, vehicle,
                dest.X, dest.Y, dest.Z,
                CruiseMps,
                Profile.Flags,
                stopWithinM);
            _lastIssueMs = _clockMs;
        }

        // =====================================================================
        //  "Stop up ahead"
        // =====================================================================

        private bool StartPullOver(out string error)
        {
            error = null;
            if (_waypointManager.State == NavigateState.Waiting)
            {
                EmitParked(true, true);     // at a stop already: just do not go on by itself
                return true;
            }
            if (_waypointManager.State != NavigateState.Driving || !_autoPilotEnabled) { error = "invalid_state"; return false; }
            error = DriveBlocker();
            if (error != null) return false;
            if (_pull.On) return true;
            _pull.Start(_clockMs);
            // A new order would make the driver plan the whole way afresh. This only slows them down.
            if (!_arrivalStopping) SetCruiseSpeed();
            return true;
        }

        private void SetCruiseSpeed() =>
            Function.Call(Hash.SET_DRIVE_TASK_CRUISE_SPEED, Game.Player.Character, CruiseMps);

        /// <summary>True while the car is on its way to the roadside: the usual rules must not interfere then.</summary>
        private bool PullingOver(Ped driver, Vehicle vehicle, float distToDest)
        {
            Vector3 pos = vehicle.Position;
            var step = _pull.Update(_clockMs, pos.X, pos.Y, vehicle.Speed, (float from, float to, out RoadSpot place) =>
            {
                place = default;
                // Shortly before a stop, that is where the car stops. FinishArrival keeps it there.
                if (distToDest < to) return false;
                try
                {
                    return Roadside.Find(ToSpot(pos), vehicle.Heading, from, to, NodesNear,
                                         (Spot lane, float heading, float edgeM, out Spot side) =>
                                             FreeRoadside(vehicle, lane, heading, edgeM, out side), out place);
                }
                catch (Exception ex)        // no reason to end the drive: it reports in the end that there is no place
                {
                    _logError = _logError ?? "roadside: " + ex.GetType().Name + ": " + ex.Message;
                    return false;
                }
            });
            switch (step)
            {
                case PullStep.Search:
                    return false;
                case PullStep.Approach:
                    IssueDriveTask(driver, vehicle, ToVector(_pull.Place.Lane), "pull_over", 5f);
                    return true;
                case PullStep.Park:
                    // Only now, because the game loads the ground just around the car.
                    string refused = OnShoulder(vehicle);
                    if (!HasRoom(vehicle, _pull.Place.Side, _pull.Place.Heading))       // from afar it looked free
                    {
                        _pull.Again();
                        _needsIssue = true;
                        return false;
                    }
                    Emit("drive_order", new JObject { ["reason"] = "park", ["x"] = _pull.Place.Side.X, ["y"] = _pull.Place.Side.Y,
                                                      ["edge"] = _edgeFrom, ["edge_m"] = Round1(_edgeM), ["shoulder"] = refused ?? "free" });
                    DriveStraight(driver, vehicle, _pull.Place.Entry);
                    return true;
                case PullStep.Along:
                    DriveStraight(driver, vehicle, _pull.Place.Beyond);
                    return true;
                case PullStep.Again:
                    _needsIssue = true;     // the driver still has the order to go to that place
                    return false;
                case PullStep.Brake:
                    Function.Call(Hash.TASK_VEHICLE_TEMP_ACTION, driver, vehicle, 1, 500);
                    return true;
                case PullStep.GaveUp:
                    SetCruiseSpeed();
                    Emit("pull_over_failed", new JObject { ["stop"] = StopJson(_waypointManager.Current) });
                    return false;
                case PullStep.Stopped:
                    Function.Call(Hash.CLEAR_PED_TASKS, driver);
                    Function.Call(Hash.SET_VEHICLE_FORWARD_SPEED, vehicle, 0f);
                    _waypointManager.Park();
                    ResetRecovery();
                    EmitParked(false, _pull.AtSide, _pull.Place.Side.To(pos.X, pos.Y));
                    return true;
                default:
                    return true;
            }
        }

        /// <summary>To a point beside the lane. With the usual orders the driver would stay on the road.</summary>
        private static void DriveStraight(Ped driver, Vehicle vehicle, Spot to) =>
            driver.Task.DriveTo(vehicle, ToVector(to), Configuration.PullEdgeMps, VehicleDrivingFlags.StopForVehicles |
                                VehicleDrivingFlags.StopForPeds | VehicleDrivingFlags.ForceStraightLine, 1f);

        /// <summary>Moves the place beyond the edge of the road if the car can stand there. Returns why not, or null.</summary>
        private string OnShoulder(Vehicle car)
        {
            RoadSpot place = _pull.Place;
            float half = car.Model.Dimensions.Item2.X;
            Spot stand = Roadside.Move(place.Lane, place.Heading, 0, _edgeM + half + 0.3f);
            const IntersectFlags solid = IntersectFlags.Map | IntersectFlags.Vehicles | IntersectFlags.Peds |
                                         IntersectFlags.Objects | IntersectFlags.Foliage;
            string refused;
            try
            {
                refused = Roadside.Shoulder(stand, place.Heading, half, (Spot at, out float height, out string why) =>
                {
                    var hit = World.Raycast(ToVector(at) + Vector3.WorldUp * 3f, ToVector(at) - Vector3.WorldUp * 4f,
                                            IntersectFlags.Map | IntersectFlags.Objects, car);
                    height = hit.HitPosition.Z;
                    why = System.Array.IndexOf(Drivable, hit.MaterialHash) < 0 ? hit.MaterialHash.ToString() : null;
                    return hit.DidHit;
                }, (from, to) =>
                {
                    foreach (float up in new[] { 0.5f, 1.2f })      // posts and low walls, then signs and branches
                        if (World.Raycast(ToVector(from) + Vector3.WorldUp * up, ToVector(to) + Vector3.WorldUp * up, solid, car).DidHit)
                            return true;
                    return false;
                });
            }
            catch (Exception ex)
            {
                _logError = _logError ?? "shoulder: " + ex.GetType().Name + ": " + ex.Message;
                return "error";
            }
            if (refused == null) _pull.MoveTo(stand);
            return refused;
        }

        // Not pavements, and no lawns either.
        private static readonly MaterialHash[] Drivable =
        {
            MaterialHash.Tarmac, MaterialHash.TarmacPainted, MaterialHash.TarmacPothole, MaterialHash.RumbleStrip,
            MaterialHash.DirtTrack, MaterialHash.Soil, MaterialHash.SandTrack, MaterialHash.SandCompact, MaterialHash.SandLoose,
            MaterialHash.GravelSmall, MaterialHash.GravelLarge, MaterialHash.MudHard, MaterialHash.ClayHard, MaterialHash.ClaySoft,
            MaterialHash.Grass, MaterialHash.GrassLong,
        };

        private void EmitParked(bool atStop, bool atSide, float offM = 0f)
        {
            Emit("parked", new JObject
            {
                ["stop"] = StopJson(_waypointManager.Current),      // where the trip goes on to
                ["at_stop"] = atStop,
                ["at_side"] = atSide,
                ["off_m"] = Round1(offM),
                ["aside_m"] = Round1(atStop ? 0f : _pull.AsideM),
            });
        }

        // =====================================================================
        //  Pictures of places
        // =====================================================================

        private const int LookMs = 2500;
        private long _lookUntil;
        private Vector3 _lookAt;
        private float _lookTurn;

        /// <summary>Every tick, because the game keeps turning the camera back behind the car.</summary>
        private void TurnCamera(Ped self)
        {
            if (self == null || !self.Exists()) return;
            Entity body = self.CurrentVehicle ?? (Entity)self;
            Vector3 way = _lookAt - body.Position;
            float turn = (float)(System.Math.Atan2(-way.X, way.Y) * 180 / System.Math.PI) + _lookTurn - body.Heading;
            GameplayCamera.RelativeHeading = (float)System.Math.IEEERemainder(turn, 360);
            GameplayCamera.RelativePitch = 0f;
        }

        /// <summary>What the game itself says about a place: a picture alone may not tell which branch of a shop it is.</summary>
        private static JObject Describe(Vector3 place)
        {
            var markers = new JArray();
            foreach (Blip blip in World.GetAllBlips())
            {
                if (blip == null || !blip.Exists() || blip.Sprite == BlipSprite.Waypoint) continue;
                Vector3 at = blip.Position;
                if (WaypointManager.Distance2D(at, place) > 150f || markers.Count >= 20) continue;
                markers.Add(new JObject { ["sprite"] = (int)blip.Sprite, ["name"] = blip.Sprite.ToString(),
                                          ["x"] = Round1(at.X), ["y"] = Round1(at.Y), ["z"] = Round1(at.Z) });
            }
            return new JObject { ["street"] = World.GetStreetName(place), ["zone"] = World.GetZoneLocalizedName(place), ["markers"] = markers };
        }

        private static RoadNode[] NodesNear(Spot about)
        {
            var found = new List<RoadNode>();
            for (int nth = 1; nth <= 8; nth++)
            {
                if (!PathFind.GetNthClosestVehicleNodePositionWithHeading(ToVector(about), nth, out Vector3 node, out float heading,
                        out int lanes, GetClosestVehicleNodeFlags.IncludeSwitchedOffNodes, 3f, 0f) ||
                    about.To(node.X, node.Y) > 35f) break;
                const VehiclePathNodePropertyFlags unfit = VehiclePathNodePropertyFlags.Junction |
                    VehiclePathNodePropertyFlags.TunnelOrInterior | VehiclePathNodePropertyFlags.Boat;
                found.Add(new RoadNode(ToSpot(node), heading, lanes, (RoadFinder.Properties(node) & unfit) != 0));
            }
            return found.ToArray();
        }

        // The game's two functions for the edge of a road are not documented. Whatever they answer has to be a bit to the
        // right of our lane, or the number of lanes decides.
        private bool FreeRoadside(Vehicle car, Spot lane, float heading, float edgeM, out Spot side)
        {
            float? right = null;
            using (var found = new OutputArgument())
            {
                foreach (float way in new[] { heading - 90f, heading })
                    if (right == null && Function.Call<bool>(Hash.GET_ROAD_BOUNDARY_USING_HEADING, lane.X, lane.Y, lane.Z, way, found))
                        right = RightOf(lane, heading, found.GetResult<Vector3>(), "boundary");
                foreach (int which in new[] { 0, 1, -1 })
                    if (right == null && Function.Call<bool>(Hash.GET_POSITION_BY_SIDE_OF_ROAD, lane.X, lane.Y, lane.Z, which, found))
                        right = RightOf(lane, heading, found.GetResult<Vector3>(), "side");
            }
            if (right == null) { right = edgeM; _edgeFrom = "lanes"; }
            _edgeM = right.Value;
            side = lane;
            if (right < 1f || right > 20f) return false;
            side = Roadside.Move(lane, heading, 0, System.Math.Max(0f, right.Value - car.Model.Dimensions.Item2.X - 0.3f));
            return HasRoom(car, side, heading);
        }

        /// <summary>
        /// Nobody stands there or on the last 20 m before it: the car gets there at a slant, so a gap between two
        /// parked cars has to be long.
        /// </summary>
        private static bool HasRoom(Vehicle car, Spot side, float heading)
        {
            foreach (float back in new[] { 0f, 8f, 16f })
                foreach (var other in World.GetNearbyVehicles(ToVector(Roadside.Move(side, heading, -back, 0)), back == 0f ? 6f : 4f))
                    if (other != null && other != car && other.Speed < 2f) return false;
            foreach (var ped in World.GetNearbyPeds(ToVector(side), 3f))
                if (ped != null && !ped.IsInVehicle()) return false;
            return true;
        }

        private float? RightOf(Spot lane, float heading, Vector3 edge, string from)
        {
            Spot at = ToSpot(edge);
            float right = Roadside.Right(lane, at, heading);
            if (right < 1f || right > 20f || System.Math.Abs(Roadside.Ahead(lane, at, heading)) > 10f ||
                System.Math.Abs(edge.Z - lane.Z) > 5f) return null;
            _edgeFrom = from;
            return right;
        }

        /// <summary>The car is stopped at (or near) the stop: update the queue and tell everyone.</summary>
        private void FinishArrival()
        {
            Waypoint arrived = _arrivedWaypoint;
            _arrivedWaypoint = null;
            bool isFinal = _waypointManager.OnArrival();
            Waypoint next = isFinal ? null : _waypointManager.Current;

            var data = new JObject
            {
                ["stop"] = StopJson(arrived),
                ["near"] = _arrivedNear,
                ["dist_m"] = Round1(_arrivedDist),
                ["final"] = isFinal,
                ["next"] = next != null ? StopJson(next) : null,
            };
            Emit("arrived", data);
            if (_pull.On && !isFinal) EmitParked(true, true);
            _pull.Stop();

            string name = arrived != null ? arrived.Name : "";
            string note = _arrivedNear ? $" (near, {_arrivedDist:F0}m)" : "";
            if (isFinal)
            {
                _autoPilotEnabled = false;
                Emit("mission_completed", new JObject { ["skipped"] = _skippedCount });
                GTA.UI.Screen.ShowSubtitle($"Arrived: {name}{note}", 5000);
            }
            else
            {
                GTA.UI.Screen.ShowSubtitle(_waypointManager.GetCurrentPrompt(AnswerKeys("go on"), note), 5000);
                _arrivalDisplayTimer = 300;
            }
        }

        private void Repair(Vehicle car, string reason)
        {
            Emit("repaired", new JObject
            {
                ["reason"] = reason,
                ["engine_health"] = Round1(car.EngineHealth),
                ["body_health"] = Round1(car.BodyHealth),
            });
            car.Repair();
        }

        private void EnterStuck(Ped driver, Waypoint target, float distToDest)
        {
            if (!_waypointManager.MarkStuck()) return;
            _pull.Stop();
            Function.Call(Hash.CLEAR_PED_TASKS, driver);
            Emit("stuck", new JObject
            {
                ["stop"] = StopJson(target),
                ["dist_m"] = Round1(distToDest),
                ["stationary_ms"] = System.Math.Max(_recovery.HeldMs, _pen.HeldMs),
                ["retries"] = _legRetries,
            });
            ResetRecovery();
            _pen.Reset();
            GTA.UI.Screen.ShowSubtitle($"Stuck on the way to {target.Name}~n~{AnswerKeys("retry")}", 5000);
            _suppressStatusTicks = 150;
        }

        // =====================================================================
        //  Navigation actions (shared by hotkeys and TCP). Script thread only.
        // =====================================================================

        private bool MissionActive =>
            _waypointManager.State != NavigateState.Idle || _arrivalStopping;

        private string NewLocalMissionId()
        {
            _localMissionCounter++;
            return "local-" + _localMissionCounter;
        }

        /// <summary>Why the player cannot be driven right now, or null if fine.</summary>
        private string DriveBlocker()
        {
            var ped = Game.Player.Character;
            if (ped == null || !ped.Exists() || ped.IsDead) return "player_dead";
            if (!ped.IsInVehicle()) return "no_vehicle";
            return null;
        }

        /// <summary>Mark the start of a leg towards the current waypoint.</summary>
        private void BeginLeg(bool isRetry)
        {
            if (!isRetry) { _legRetries = 0; _line.Stop(); }
            _pull.Stop();
            _needsIssue = true;
            ResetRecovery();
            _pen.Reset();
            _free.Reset();
            _arrivalStopping = false;
            _arrivalDisplayTimer = 0; // reset so status shows again
            SetGpsToCurrent();
            Emit("leg_started", new JObject
            {
                ["stop"] = StopJson(_waypointManager.Current),
                ["retry"] = _legRetries,
                ["remaining"] = _waypointManager.TotalCount,
            });
        }

        /// <summary>Stop the native driving task if this script owns one.</summary>
        private void EndDrivingTask()
        {
            ResetRecovery();
            bool owning = _autoPilotEnabled &&
                          (_waypointManager.State == NavigateState.Driving || _arrivalStopping);
            _arrivalStopping = false;
            _pull.Stop();
            if (!owning) return;
            var ped = Game.Player.Character;
            if (ped != null && ped.Exists())
                Function.Call(Hash.CLEAR_PED_TASKS, ped);
        }

        /// <summary>Start driving the loaded queue from its first stop.</summary>
        private bool StartMission(out string error)
        {
            error = null;
            if (_waypointManager.TotalCount == 0) { error = "empty_queue"; return false; }
            error = DriveBlocker();
            if (error != null) return false;

            if (_missionId == null) _missionId = NewLocalMissionId();
            _autoPilotEnabled = true;
            _blockedReason = null;
            _waypointManager.StartNavigation();
            BeginLeg(false);
            return true;
        }

        public void ToggleAutoPilot()
        {
            if (!_autoPilotEnabled)
            {
                var state = _waypointManager.State;
                if (_waypointManager.TotalCount > 0 && state != NavigateState.Driving)
                {
                    // Idle / Waiting / Stuck with a queue: (re)start from the first remaining stop.
                    if (!StartMission(out string error))
                    {
                        GTA.UI.Screen.ShowSubtitle("Cannot start: " + error, 3000);
                        _suppressStatusTicks = 90;
                        return;
                    }
                }
                else
                {
                    _autoPilotEnabled = true;
                    if (state == NavigateState.Driving)
                    {
                        // Resume a paused leg.
                        _needsIssue = true;
                        ResetRecovery();
                        _pen.Reset();
                        _arrivalStopping = false;
                        SetGpsToCurrent();
                        Emit("resumed");
                    }
                }
            }
            else
            {
                bool wasActive = MissionActive;
                EndDrivingTask();
                _autoPilotEnabled = false;
                _blockedReason = null;
                if (wasActive) Emit("paused");
            }
            GTA.UI.Screen.ShowSubtitle(_autoPilotEnabled ? "AutoPilot ON" : "AutoPilot OFF", 2000);
        }

        /// <summary>Num1: continue after a stop, retry when stuck, or start an idle queue.</summary>
        public void ContinueNavigation()
        {
            var state = _waypointManager.State;
            if (state == NavigateState.Stuck)
            {
                RetryLeg(out _);
                return;
            }
            if (state == NavigateState.Parked || state == NavigateState.Driving && _pull.On)
            {
                _pull.Stop();
                _waypointManager.Retry();
                _autoPilotEnabled = true;
                _needsIssue = true;
                SetGpsToCurrent();
                Emit("resumed", new JObject { ["stop"] = StopJson(_waypointManager.Current) });
                return;
            }
            if (state == NavigateState.Idle)
            {
                if (_waypointManager.TotalCount > 0 && !StartMission(out string error))
                    GTA.UI.Screen.ShowSubtitle("Cannot start: " + error, 3000);
                return;
            }
            if (state != NavigateState.Waiting) return;

            if (_waypointManager.ContinueToNext())
            {
                _autoPilotEnabled = true;
                BeginLeg(false);
                GTA.UI.Screen.ShowSubtitle(
                    $"Next: {_waypointManager.CurrentWaypointName} | {_waypointManager.TotalCount} left", 3000);
            }
            else
            {
                _autoPilotEnabled = false;
                Function.Call(Hash.CLEAR_PED_TASKS, Game.Player.Character);
                GTA.UI.Screen.ShowSubtitle("Navigation complete", 3000);
            }
        }

        private bool RetryLeg(out string error, bool rescue = false)
        {
            error = null;
            if (_waypointManager.State != NavigateState.Stuck) { error = "invalid_state"; return false; }
            error = DriveBlocker();
            if (error != null) return false;
            if (!_waypointManager.Retry()) { error = "invalid_state"; return false; }
            _legRetries++;
            _autoPilotEnabled = true;
            if (rescue) Emit("rescued", new JObject { ["ok"] = MoveToFreeRoad(Game.Player.Character?.CurrentVehicle) });
            BeginLeg(true);
            if (rescue) StartLine(_waypointManager.Current, true);
            return true;
        }

        /// <summary>Give up on the current target and move on. Never reported as an arrival.</summary>
        // For unattended drives: a car wedged in a ditch would be stuck again on every following leg.
        private static bool MoveToFreeRoad(Vehicle car)
        {
            if (car == null || !car.Exists() || car.IsDead) return false;
            Vector3 from = car.Position;
            for (int nth = 1; nth <= 60; nth += 2)
            {
                OutputArgument place = new OutputArgument(), heading = new OutputArgument(), lanes = new OutputArgument();
                if (!Function.Call<bool>(Hash.GET_NTH_CLOSEST_VEHICLE_NODE_WITH_HEADING, from.X, from.Y, from.Z, nth,
                        place, heading, lanes, 0 /* normal roads only */, 3f, 0f)) continue;
                Vector3 node = place.GetResult<Vector3>();
                if (WaypointManager.Distance2D(node, from) < 15f) continue;
                if (System.Array.Exists(World.GetNearbyVehicles(node, 7f), v => v != null && v != car)) continue;
                car.Position = node;
                car.Heading = heading.GetResult<float>();
                car.PlaceOnGround();
                car.Repair();
                car.ForwardSpeed = 0f;
                return true;
            }
            return false;
        }

        private bool SkipCurrentStop(out string error, bool rescue = false)
        {
            error = null;
            if (_waypointManager.TotalCount == 0) { error = "empty_queue"; return false; }

            bool wasActive = MissionActive;
            EndDrivingTask();
            if (rescue && _waypointManager.State == NavigateState.Stuck)
                Emit("rescued", new JObject { ["ok"] = MoveToFreeRoad(Game.Player.Character?.CurrentVehicle) });
            Waypoint skipped = _waypointManager.SkipCurrent();
            _skippedCount++;
            Emit("skipped", new JObject
            {
                ["stop"] = StopJson(skipped),
                ["remaining"] = _waypointManager.TotalCount,
            });

            if (_waypointManager.State == NavigateState.Driving)
            {
                BeginLeg(false);
            }
            else if (wasActive && _waypointManager.TotalCount == 0)
            {
                _autoPilotEnabled = false;
                Emit("mission_completed", new JObject { ["skipped"] = _skippedCount });
                GTA.UI.Screen.ShowSubtitle("Navigation ended (last stop skipped)", 3000);
            }
            return true;
        }

        /// <summary>Num2 / decimal key. Does nothing when no mission is running (a merely loaded queue is kept).</summary>
        public void StopAutopilot()
        {
            if (!_autoPilotEnabled && !MissionActive) return;
            StopAll("hotkey");
        }

        /// <summary>Stop the car's task and clear the queue. Idempotent.</summary>
        private void StopAll(string reason)
        {
            bool hadSomething = MissionActive || _waypointManager.TotalCount > 0;
            EndDrivingTask();
            _waypointManager.StopNavigation();
            _autoPilotEnabled = false;
            _blockedReason = null;
            _needsIssue = false;
            _line.Stop();
            ResetRecovery();
            if (hadSomething) Emit("cancelled", new JObject { ["reason"] = reason });
            GTA.UI.Screen.ShowSubtitle("Stopped — queue cleared", 2000);
        }

        // =====================================================================
        //  TCP protocol v2 (docs/PROTOCOL.md). Script thread only.
        // =====================================================================

        private void DrainTcpRequests()
        {
            for (int i = 0; i < 20; i++)
            {
                if (!_tcpServer.TryDequeue(out ClientRequest request)) break;
                JToken id = null;
                try
                {
                    if (request.Error != null || request.Json == null)
                    {
                        Reply(request.ClientId, null, "bad_json", request.Error ?? "not a JSON object");
                        continue;
                    }
                    id = request.Json["id"];
                    HandleRequest(request.ClientId, id, request.Json);
                }
                catch (Exception ex)
                {
                    Reply(request.ClientId, id, "internal_error", ex.Message);
                }
            }
        }

        private void HandleRequest(int clientId, JToken id, JObject obj)
        {
            string type = Str(obj["type"]);
            string reqMission = Str(obj["mission_id"]);
            string error;

            switch (type)
            {
                case "register_agent":
                    bool startedHere = obj["background"]?.Type == JTokenType.Boolean && obj["background"].Value<bool>();
                    if (_agentId != clientId && _tcpServer.IsConnected(_agentId))
                    {
                        // One started by hand, such as the one that can see, takes over from the one started with the game.
                        if (startedHere != _agentStartedHere) _assistant.Stop();
                        if (!_agentStartedHere)
                        {
                            Reply(clientId, id, "agent_busy", "Num6 already connected");
                            return;
                        }
                    }
                    _agentId = clientId;
                    _agentStartedHere = startedHere;
                    _chat.English = Str(obj["lang"]) == "en";       // older assistants do not say, and speak Chinese
                    _chat.Sees = obj["vision"]?.Type != JTokenType.Boolean || obj["vision"].Value<bool>();
                    _chat.Note = Str(obj["note"]);
                    WriteLog("assistant: connected, " + (startedHere ? "started with the game" : "started by hand"));
                    ReplyOk(clientId, id, new JObject { ["stop_key"] = Hotkeys.Name(_keys.Stop) });
                    AgentSubtitle(ChatKeys + ": Agent connected");
                    return;

                case "agent_reply":
                    if (clientId != _agentId || !_tcpServer.IsConnected(clientId))
                    {
                        Reply(clientId, id, "not_registered", "register first");
                        return;
                    }
                    _chat.English = Str(obj["lang"]) == "en";
                    string message = Str(obj["text"]);              // empty if only the language changed
                    if (!string.IsNullOrWhiteSpace(message))
                        _chat.Reply(message, Str(obj["phase"]) ?? "done", clientId);
                    if (id != null) ReplyOk(clientId, id, null);
                    return;

                case "get_spatial":
                {
                    if (_clockMs - _lastSpatialMs < 500)
                    {
                        Reply(clientId, id, "rate_limit", "wait 500 ms of game time");
                        return;
                    }
                    _lastSpatialMs = _clockMs;
                    var snapshot = SpatialSnapshot.Read(_clockMs);
                    if (snapshot == null) Reply(clientId, id, "unavailable", "no player");
                    else ReplyOk(clientId, id, new JObject { ["spatial"] = snapshot });
                    return;
                }

                case "look_at":
                {
                    if (!TryNumber(obj["x"], out float x) || !TryNumber(obj["y"], out float y) || !TryNumber(obj["z"], out float z))
                    {
                        Reply(clientId, id, "invalid_places", "x, y and z must be numbers");
                        return;
                    }
                    TryNumber(obj["turn"], out _lookTurn);
                    _lookAt = new Vector3(x, y, z);
                    _lookUntil = _clockMs + LookMs;
                    ReplyOk(clientId, id, Describe(_lookAt));
                    return;
                }

                case "find_roads":
                    HandleFindRoads(clientId, id, obj["places"] as JArray);
                    return;

                case "hello":
                case "get_state":
                    ReplyOk(clientId, id, new JObject { ["state"] = BuildState() });
                    return;

                case "set_style":
                {
                    int index = DriveProfile.Find(Str(obj["drive_style"]));
                    if (index < 0) { Reply(clientId, id, "invalid_style", "unknown drive_style"); return; }
                    SelectProfile(index, "agent");
                    ReplyOk(clientId, id, new JObject { ["drive_style"] = Profile.Id });
                    return;
                }

                case "set_protection":
                    if (obj["on"]?.Type != JTokenType.Boolean)
                    {
                        Reply(clientId, id, "invalid_protection", "on must be true or false");
                        return;
                    }
                    _protect = obj["on"].Value<bool>();
                    WriteLog("protection for test drives: " + (_protect ? "on" : "off"));
                    ReplyOk(clientId, id, new JObject { ["protection"] = _protect });
                    return;

                case "set_route":
                    HandleSetRoute(clientId, id, obj, false);
                    return;

                case "set_waypoints": // legacy v1
                    HandleSetRoute(clientId, id, obj, true);
                    return;

                case "command": // legacy v1
                {
                    string action = Str(obj["action"]);
                    if (action == "continue") { ContinueNavigation(); ReplyOk(clientId, id, null); }
                    else if (action == "stop") { StopAll("stop"); ReplyOk(clientId, id, null); }
                    else Reply(clientId, id, "unknown_type", "unknown action");
                    return;
                }
            }

            // Control commands: refuse ones addressed to a mission that is no longer current.
            if (type == "start" || type == "continue" || type == "retry" || type == "skip" ||
                type == "follow_gps" || type == "get_free" || type == "pull_over")
            {
                if (reqMission != null && reqMission != _missionId)
                {
                    Reply(clientId, id, "stale_mission", "current mission is " + (_missionId ?? "none"));
                    return;
                }
            }

            bool rescue = obj["rescue"]?.Type == JTokenType.Boolean && obj["rescue"].Value<bool>();
            if (type == "skip" || type == "get_free")
            {
                // An order nobody gave by hand names its stop: by now the car may be on its way to the next one.
                string only = Str(obj["stop_id"]);
                if (only != null && _waypointManager.Current != null && _waypointManager.Current.Id != only)
                {
                    Reply(clientId, id, "stale_stop", "current stop is " + (_waypointManager.Current.Id ?? "from the map"));
                    return;
                }
            }

            switch (type)
            {
                case "start":
                    if (_waypointManager.State == NavigateState.Idle)
                    {
                        if (StartMission(out error)) ReplyOk(clientId, id, null);
                        else Reply(clientId, id, error, "cannot start");
                    }
                    else if (!_autoPilotEnabled)
                    {
                        // Paused by hotkey: resume.
                        error = DriveBlocker();
                        if (error != null) { Reply(clientId, id, error, "cannot resume"); return; }
                        ToggleAutoPilot();
                        ReplyOk(clientId, id, null);
                    }
                    else Reply(clientId, id, "invalid_state", "already running");
                    return;

                case "continue":
                    if (_waypointManager.State != NavigateState.Waiting && _waypointManager.State != NavigateState.Parked && !_pull.On)
                    {
                        Reply(clientId, id, "invalid_state", "not waiting at a stop");
                        return;
                    }
                    error = DriveBlocker();
                    if (error != null) { Reply(clientId, id, error, "cannot continue"); return; }
                    ContinueNavigation();
                    ReplyOk(clientId, id, null);
                    return;

                case "retry":
                    if (RetryLeg(out error, rescue)) ReplyOk(clientId, id, null);
                    else Reply(clientId, id, error, "cannot retry");
                    return;

                case "skip":
                    if (SkipCurrentStop(out error, rescue)) ReplyOk(clientId, id, null);
                    else Reply(clientId, id, error, "cannot skip");
                    return;

                case "pull_over":
                    if (StartPullOver(out error)) ReplyOk(clientId, id, null);
                    else Reply(clientId, id, error, "cannot pull over");
                    return;

                case "follow_gps":
                    var goal = _waypointManager.Current;
                    if (_waypointManager.State != NavigateState.Driving || !_autoPilotEnabled || _arrivalStopping || goal == null)
                    {
                        Reply(clientId, id, "invalid_state", "not driving");
                        return;
                    }
                    StartLine(goal, false);
                    ReplyOk(clientId, id, null);
                    return;

                case "get_free":
                    string how = GetFree(out error);
                    if (how != null) ReplyOk(clientId, id, new JObject { ["how"] = how });
                    else Reply(clientId, id, error, "the car is not held up");
                    return;

                case "stop":
                    StopAll("stop");
                    ReplyOk(clientId, id, null);
                    return;

                default:
                    Reply(clientId, id, "unknown_type", "unknown type: " + (type ?? "(missing)"));
                    return;
            }
        }

        /// <summary>The reply follows a few frames later per place, when the game has loaded the roads there.</summary>
        private void HandleFindRoads(int clientId, JToken id, JArray array)
        {
            var places = new Vector2[array?.Count ?? 0];
            bool valid = places.Length > 0 && places.Length <= Configuration.MaxRoadPlaces;
            for (int i = 0; valid && i < places.Length; i++)
            {
                var place = array[i] as JObject;
                valid = TryNumber(place?["x"], out places[i].X) && TryNumber(place?["y"], out places[i].Y);
            }
            if (valid)
                _roads.Start(places, _clockMs, roads => ReplyOk(clientId, id, new JObject { ["roads"] = roads }));
            else
                Reply(clientId, id, "invalid_places",
                      "places must contain 1.." + Configuration.MaxRoadPlaces + " items with x and y");
        }

        private void HandleSetRoute(int clientId, JToken id, JObject obj, bool legacy)
        {
            int style = DriveProfile.Find(Str(obj["drive_style"]));
            if (obj["drive_style"] != null && style < 0)
            {
                Reply(clientId, id, "invalid_style", "unknown drive_style");
                return;
            }
            string mode = legacy ? "replace" : (Str(obj["mode"]) ?? "replace");
            if (mode != "replace" && mode != "append")
            {
                Reply(clientId, id, "invalid_route", "mode must be replace or append");
                return;
            }

            var array = obj[legacy ? "waypoints" : "stops"] as JArray;
            if (array == null || array.Count == 0 || array.Count > Configuration.MaxRouteStops)
            {
                Reply(clientId, id, "invalid_route", "stops must contain 1.." + Configuration.MaxRouteStops + " items");
                return;
            }

            // Validate everything before touching the queue.
            var stops = new List<Waypoint>();
            for (int i = 0; i < array.Count; i++)
            {
                string problem = ParseStop(array[i], out Waypoint wp);
                if (problem != null)
                {
                    Reply(clientId, id, "invalid_stop", "stops[" + i + "]: " + problem);
                    return;
                }
                stops.Add(wp);
            }

            string reqMission = Str(obj["mission_id"]);
            JToken autoToken = obj["autostart"];
            bool autostart = !legacy && autoToken != null && autoToken.Type == JTokenType.Boolean && autoToken.Value<bool>();

            if (mode == "append")
            {
                if (reqMission != null && _missionId != null && reqMission != _missionId)
                {
                    Reply(clientId, id, "stale_mission", "current mission is " + _missionId);
                    return;
                }
                if (_waypointManager.TotalCount + stops.Count > Configuration.MaxRouteStops)
                {
                    Reply(clientId, id, "invalid_route", "queue would exceed " + Configuration.MaxRouteStops + " stops");
                    return;
                }
                bool willStart = autostart && _waypointManager.State == NavigateState.Idle;
                if (willStart)
                {
                    string blocker = DriveBlocker();
                    if (blocker != null) { Reply(clientId, id, blocker, "cannot autostart; queue unchanged"); return; }
                }

                if (_missionId == null) _missionId = reqMission ?? NewLocalMissionId();
                if (style >= 0) SelectProfile(style, "agent");
                _waypointManager.AppendWaypoints(stops);
                Emit("route_loaded", new JObject { ["mode"] = "append", ["queue"] = QueueJson() });
                if (willStart) StartMission(out _);
                ReplyOk(clientId, id, null);
                return;
            }

            // replace
            if (autostart)
            {
                string blocker = DriveBlocker();
                if (blocker != null) { Reply(clientId, id, blocker, "cannot autostart; queue unchanged"); return; }
            }

            if (MissionActive)
            {
                EndDrivingTask();
                Emit("cancelled", new JObject { ["reason"] = "replaced" });
            }
            _autoPilotEnabled = false;
            _blockedReason = null;
            _missionId = reqMission ?? NewLocalMissionId();
            _skippedCount = 0;
            if (style >= 0) SelectProfile(style, "agent");
            _waypointManager.LoadWaypoints(stops);
            Emit("route_loaded", new JObject { ["mode"] = "replace", ["queue"] = QueueJson() });
            if (!_chat.Active) GTA.UI.Screen.ShowSubtitle($"Loaded {stops.Count} waypoints via TCP", 4000);
            _suppressStatusTicks = 120;

            if (autostart) StartMission(out _);
            else SetGpsToCurrent();
            ReplyOk(clientId, id, null);
        }

        /// <summary>Returns null and a waypoint on success, or a description of what is wrong.</summary>
        private static string ParseStop(JToken token, out Waypoint wp)
        {
            wp = null;
            var item = token as JObject;
            if (item == null) return "not an object";

            if (!TryNumber(item["x"], out float x)) return "x missing or not a number";
            if (!TryNumber(item["y"], out float y)) return "y missing or not a number";
            if (!TryNumber(item["z"], out float z)) return "z missing or not a number";
            if (x < -4500f || x > 5000f) return "x out of range";
            if (y < -4500f || y > 8500f) return "y out of range";
            if (z < -200f || z > 1500f) return "z out of range";

            string name = Str(item["name"]);
            if (string.IsNullOrWhiteSpace(name)) name = "Unknown";
            if (name.Length > 80) name = name.Substring(0, 80);
            wp = new Waypoint(Str(item["id"]), name, new Vector3(x, y, z));
            return null;
        }

        private static bool TryNumber(JToken token, out float value)
        {
            value = 0f;
            if (token == null) return false;
            if (token.Type != JTokenType.Integer && token.Type != JTokenType.Float) return false;
            value = token.Value<float>();
            return !float.IsNaN(value) && !float.IsInfinity(value);
        }

        /// <summary>String value of a scalar token; null for missing, null, objects and arrays.</summary>
        private static string Str(JToken token)
        {
            if (token == null || token.Type == JTokenType.Null) return null;
            if (!(token is JValue)) return null;
            return token.ToString();
        }

        private void ReplyOk(int clientId, JToken id, JObject extra)
        {
            var ack = extra ?? new JObject();
            ack["type"] = "ack";
            ack["id"] = id != null ? id.DeepClone() : null;
            ack["ok"] = true;
            ack["mission_id"] = _missionId;
            ack["nav"] = NavName(_waypointManager.State);
            _tcpServer.Send(clientId, Serialize(ack));
        }

        private void Reply(int clientId, JToken id, string error, string message)
        {
            var ack = new JObject
            {
                ["type"] = "ack",
                ["id"] = id != null ? id.DeepClone() : null,
                ["ok"] = false,
                ["error"] = error,
                ["message"] = message,
                ["mission_id"] = _missionId,
                ["nav"] = NavName(_waypointManager.State),
            };
            _tcpServer.Send(clientId, Serialize(ack));
        }

        private void Emit(string name, JObject data = null)
        {
            var ev = data ?? new JObject();
            ev["type"] = "event";
            ev["event"] = name;
            ev["seq"] = ++_eventSeq;
            ev["clock_ms"] = _clockMs;
            ev["mission_id"] = _missionId;
            string line = Serialize(ev);
            _tcpServer.Broadcast(line);
            WriteLog(line);
        }

        private void WriteLog(string line)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(_logPath));
                File.AppendAllText(_logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + line + "\n");
            }
            catch (Exception ex) { _logError = _logError ?? ex.GetType().Name + ": " + ex.Message; }   // never stop driving for a log
        }

        private long _lastSpatialMs = -500;

        private JObject BuildState()
        {
            var state = new JObject
            {
                ["type"] = "state",
                ["seq"] = ++_stateSeq,
                ["clock_ms"] = _clockMs,
                ["nav"] = NavName(_waypointManager.State),
                ["autopilot"] = _autoPilotEnabled,
                ["protection"] = _protect,
                ["protected"] = _protection.On,
                ["braking"] = _arrivalStopping,
                ["mission_id"] = _missionId,
                ["blocked"] = _blockedReason,
                ["in_vehicle"] = false,
                ["pos"] = null,
                ["speed_mps"] = 0,
                ["current"] = null,
                ["queue"] = QueueJson(),
                ["style"] = Profile.Aggression,
                ["drive_style"] = Profile.Id,
                ["target_kmh"] = Profile.Kmh,
                ["drive_flags"] = Profile.Flags,
                ["at_light"] = _atLight,
                ["queuing"] = _recovery.Queuing,
                ["gps_follow"] = _line.On,
                ["pulling_over"] = _pull.On,
                ["near_parked_ms"] = _near.ParkedMs,
                ["log_error"] = _logError,
            };

            try
            {
                var ped = Game.Player.Character;
                if (ped != null && ped.Exists())
                {
                    Vehicle v = ped.CurrentVehicle;
                    bool inVehicle = v != null && v.Exists();
                    Vector3 p = inVehicle ? v.Position : ped.Position;
                    state["in_vehicle"] = inVehicle;
                    state["pos"] = new JObject { ["x"] = Round1(p.X), ["y"] = Round1(p.Y), ["z"] = Round1(p.Z) };
                    if (inVehicle) state["speed_mps"] = Round1(v.Speed);

                    Waypoint cur = _waypointManager.Current;
                    if (cur != null)
                    {
                        JObject c = StopJson(cur);
                        c["dist_m"] = Round1(WaypointManager.Distance2D(p, cur.Position));
                        state["current"] = c;
                    }
                }
            }
            catch { /* state is best-effort */ }
            return state;
        }

        private JArray QueueJson()
        {
            var arr = new JArray();
            foreach (var wp in _waypointManager.Waypoints) arr.Add(StopJson(wp));
            return arr;
        }

        private static JObject StopJson(Waypoint wp)
        {
            if (wp == null) return new JObject { ["id"] = null, ["name"] = "" };
            return new JObject { ["id"] = wp.Id, ["name"] = wp.Name };
        }

        private static string NavName(NavigateState state)
        {
            switch (state)
            {
                case NavigateState.Driving: return "driving";
                case NavigateState.Waiting: return "waiting";
                case NavigateState.Parked: return "parked";
                case NavigateState.Stuck: return "stuck";
                default: return "idle";
            }
        }

        private static double Round1(float value)
        {
            return System.Math.Round(value, 1);
        }

        private static string Serialize(JObject obj)
        {
            return obj.ToString(Newtonsoft.Json.Formatting.None);
        }

        // =====================================================================
        //  Input
        // =====================================================================

        // How the messages in the game name the keys. First the ones every keyboard has. With a name in front they are too
        // long for one line, so they get a line of their own (~n~).
        private string ChatKeys => Hotkeys.Name(_keys.Chat) + " / Num6";
        private string AnswerKeys(string yes) => $"{Hotkeys.Name(_keys.Chat)}: chat | Num1: {yes} | {Hotkeys.Name(_keys.Stop)} / Num2: stop";

        private void OnKeyDown(object sender, KeyEventArgs e)
        {
            if (_chat.Focused) return;      // open but not in use, the window must not take away the keys, least of all "stop"
            if (e.KeyCode == Keys.NumPad0) ToggleAutoPilot();
            else if (e.KeyCode == Keys.NumPad1) ContinueNavigation();
            else if (e.KeyCode == Keys.NumPad2 || _keys.IsStop(e.KeyData)) StopAutopilot();
            else if (e.KeyCode == Keys.NumPad3) _showQueue = true;
            else if (e.KeyCode == Keys.NumPad4) SelectProfile(System.Math.Max(0, _profileIndex - 1), "hotkey");
            else if (e.KeyCode == Keys.NumPad5) SelectProfile(System.Math.Min(DriveProfile.All.Length - 1, _profileIndex + 1), "hotkey");
            else if (e.KeyCode == Keys.NumPad6 || _keys.IsChat(e.KeyData)) OpenChat();
            else if (e.KeyCode == Keys.Decimal && _autoPilotEnabled) StopAutopilot();
            e.Handled = true;
        }

        private void OnKeyUp(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.NumPad3) _showQueue = false;
        }

        private void SelectProfile(int index, string source)
        {
            if (_profileIndex != index)
                Emit("style_changed", new JObject
                {
                    ["from"] = Profile.Id, ["to"] = DriveProfile.All[index].Id, ["source"] = source
                });
            if (_profileIndex != index && _autoPilotEnabled && !_arrivalStopping &&
                _waypointManager.State == NavigateState.Driving) _needsIssue = true;
            _profileIndex = index;
            if (!_chat.Active)
                GTA.UI.Screen.ShowSubtitle(_chat.Text($"驾驶风格 {Profile.Chinese}", $"Driving style: {Profile.English}")
                                           + $" | {Profile.Kmh} km/h", 2200);
            _suppressStatusTicks = 120;
        }

        private void AgentSubtitle(string text)
        {
            // Neutralize GTA formatting tokens from external messages.
            text = text.Replace("~", "-").Replace("\r", "").Replace("\n", " ");
            if (text.Length > 160) text = text.Substring(0, 157) + "...";
            _agentSubtitleUntil = _clockMs + 7500;
            GTA.UI.Screen.ShowSubtitle(text, 7500);
        }

        /// <summary>Where the trip goes, or null, and the rest of it in one line.</summary>
        private (string goal, string line) TripLine()
        {
            string profile = _chat.Text(Profile.Chinese + "档", Profile.English);
            var target = _waypointManager.Current;
            if (target == null || _waypointManager.State == NavigateState.Idle)
                return (null, _chat.Text("未在导航", "No trip") + " · " + profile);
            string line = _blockedReason != null || _waypointManager.State != NavigateState.Driving
                ? _chat.Text("已暂停 · ", "Paused · ") : "";
            var player = Game.Player.Character;
            if (player != null && player.Exists())
            {
                float metres = WaypointManager.Distance2D(player.Position, target.Position);
                line += (metres >= 1000 ? (metres / 1000).ToString("F1") + " km" : metres.ToString("F0") + " m") + " · ";
            }
            int left = _waypointManager.TotalCount;
            if (left > 1) line += _chat.Text($"还剩 {left} 站 · ", $"{left} stops left · ");
            return (target.Name, line + profile);
        }

        private void StartAssistant()
        {
            WriteLog("assistant: starting");
            _assistant.Start(_chat.English);
        }

        private static bool GameIsChinese()
        {
            return Game.Language == Language.Chinese || Game.Language == Language.ChineseSimplified;
        }

        private void OpenChat()
        {
            if (!_tcpServer.IsConnected(_agentId))
            {
                if (!_autoStart || !_assistant.Installed) AgentSubtitle(ChatKeys + ": Start Navigation Agent first");
                else if (_assistant.Problem() is string problem)
                {
                    WriteLog("assistant: " + problem);
                    AgentSubtitle(_chat.Text("助手没能运行，正在重试。原因见 %LOCALAPPDATA%\\GTA5AutoPilot\\logs\\assistant.log",
                                             "The assistant stopped, trying again. See %LOCALAPPDATA%\\GTA5AutoPilot\\logs\\assistant.log"));
                    StartAssistant();
                }
                else
                {
                    AgentSubtitle(_chat.Text("助手正在启动，过几秒再按 " + ChatKeys, "The assistant is starting. Press " + ChatKeys + " again in a few seconds"));
                    if (!_assistant.Running) StartAssistant();
                }
                return;
            }
            if (_chat.Failed)
            {
                AgentSubtitle("Chat unavailable. Use the navigation terminal.");
                return;
            }
            TellChat();
            _chat.Open(_agentId);
        }

        private void TellChat()
        {
            (_chat.Goal, _chat.Trip) = TripLine();
            _chat.Hour = Function.Call<int>(Hash.GET_CLOCK_HOURS) + Function.Call<int>(Hash.GET_CLOCK_MINUTES) / 60f;
            _chat.Rain = World.RainLevel;
            if (_nameTries > 0 && _chat.Player == null)
            {
                _chat.Player = PlayerName();
                if (--_nameTries == 0 || _chat.Player != null)       // the log does not say the name itself
                    WriteLog("chat window: name of the player " + (_chat.Player == null ? "not known" : "known"));
            }
        }

        private static string PlayerName()
        {
            string name = Game.Player.Name?.Trim();
            return string.IsNullOrEmpty(name) || name.Contains("*") || name.Equals("Player", StringComparison.OrdinalIgnoreCase)
                ? null : name;      // what the game says when it does not know
        }

        private void SetGpsToCurrent()
        {
            Vector3 dest = _waypointManager.GetCurrentDestination();
            // Fallback: first queued waypoint when not yet driving
            if (dest == Vector3.Zero && _waypointManager.TotalCount > 0)
                dest = _waypointManager.Waypoints[0].Position;
            if (dest != Vector3.Zero)
            {
                Function.Call(Hash.SET_NEW_WAYPOINT, dest.X, dest.Y);
                _hasOwnGps = true;
                _ownGpsPos = dest;
            }
        }

        private Vector3 ReadMapBlipPos()
        {
            try
            {
                int id = Function.Call<int>(Hash.GET_FIRST_BLIP_INFO_ID, 8);
                if (Function.Call<bool>(Hash.DOES_BLIP_EXIST, id))
                    return Function.Call<Vector3>(Hash.GET_BLIP_INFO_ID_COORD, id);
            }
            catch { }
            return Vector3.Zero;
        }
    }
}
