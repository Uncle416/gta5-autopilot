using GTA;
using GTA.Native;

namespace GTA5AutoPilot
{
    /// <summary>
    /// For test drives nobody watches, and off unless GTA5AutoPilot.ini or the user says otherwise: keeps the player
    /// alive and in the car and the car undamaged while the autopilot is on, so that no thief, police or crash ends the
    /// drive. Getting out with F still works.
    /// </summary>
    internal sealed class Protection
    {
        private const int RefreshMs = 1000;     // the game may reset the flags, for example after a cutscene
        private Ped _ped;
        private Vehicle _car;
        private long _nextMs;

        internal bool On => _ped != null;

        /// <summary>True when a car has just come under protection. It may be damaged from before.</summary>
        internal bool Update(bool wanted, long now, Ped ped, Vehicle car)
        {
            if (!wanted || ped == null || !ped.Exists() || ped.IsDead) { Release(); return false; }
            if (car != null && !car.Exists()) car = null;
            if (ped == _ped && car == _car && now < _nextMs) return false;
            _nextMs = now + RefreshMs;
            bool another = car != null && car != _car;

            if (ped != _ped) Protect(_ped, false);      // switched character
            if (car != _car) Protect(_car, false);
            Protect(_ped = ped, true);
            Protect(_car = car, true);
            if (Game.Player.Wanted.WantedLevel > 0) Function.Call(Hash.CLEAR_PLAYER_WANTED_LEVEL, Game.Player);
            return another;
        }

        internal void Release()
        {
            Protect(_ped, false);
            Protect(_car, false);
            _ped = null;
            _car = null;
        }

        // Off means the game's defaults, not the values from before: reading these flags back needs memory
        // offsets that may not fit this game version, and a wrong "false" would stick to the player.
        private static void Protect(Ped ped, bool on)
        {
            if (ped == null || !ped.Exists()) return;
            ped.IsInvincible = on;
            ped.CanBeDraggedOutOfVehicle = !on;
            ped.StaysInVehicleWhenJacked = on;
            ped.CanFlyThroughWindscreen = !on;
        }

        private static void Protect(Vehicle car, bool on)
        {
            if (car == null || !car.Exists()) return;
            car.IsInvincible = on;
            car.CanTiresBurst = !on;
            // An invincible car keeps its health in a crash, but still gets dented and can lose a wheel.
            car.CanBeVisiblyDamaged = !on;
            car.CanWheelsBreak = !on;
            car.CanEngineDegrade = !on;
            car.IsAxlesStrong = on;
        }
    }
}
