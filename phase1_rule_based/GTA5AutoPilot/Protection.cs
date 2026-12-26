using GTA;
using GTA.Native;

namespace GTA5AutoPilot
{
    /// <summary>
    /// For test drives nobody watches, and off unless GTA5AutoPilot.ini says otherwise: keeps the player alive and in
    /// the car while the autopilot is on, so that no thief, police or crash ends the drive. Getting out with F still works.
    /// </summary>
    internal sealed class Protection
    {
        private const int RefreshMs = 1000;     // the game may reset the flags, for example after a cutscene
        private Ped _ped;
        private Vehicle _car;
        private long _nextMs;

        internal bool On => _ped != null;

        internal void Update(bool wanted, long now, Ped ped, Vehicle car)
        {
            if (!wanted || ped == null || !ped.Exists() || ped.IsDead) { Release(); return; }
            if (car != null && !car.Exists()) car = null;
            if (ped == _ped && car == _car && now < _nextMs) return;
            _nextMs = now + RefreshMs;

            if (ped != _ped) Protect(_ped, false);      // switched character
            if (car != _car) Protect(_car, false);
            Protect(_ped = ped, true);
            Protect(_car = car, true);
            if (Game.Player.Wanted.WantedLevel > 0) Function.Call(Hash.CLEAR_PLAYER_WANTED_LEVEL, Game.Player);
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
        }
    }
}
