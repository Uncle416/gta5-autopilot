using System;
using System.Linq;
using System.Windows.Forms;

namespace GTA5AutoPilot
{
    /// <summary>
    /// Two keys that every keyboard has, from [Keys] in the settings file. They do the same as 6 and 2 on the
    /// number pad, which always stay. Everything else can be typed into the chat window.
    /// </summary>
    public sealed class Hotkeys
    {
        public const Keys DefaultChat = Keys.F9, DefaultStop = Keys.F11;

        // Already in use, or sent together with other keys.
        private static readonly Keys[] Taken =
        {
            Keys.None, Keys.NumPad0, Keys.NumPad1, Keys.NumPad2, Keys.NumPad3, Keys.NumPad4, Keys.NumPad5, Keys.NumPad6, Keys.Decimal,
            Keys.Escape, Keys.Enter, Keys.ShiftKey, Keys.ControlKey, Keys.Menu, Keys.Shift, Keys.Control, Keys.Alt
        };

        public Keys Chat { get; }
        public Keys Stop { get; }

        /// <summary>What is wrong with the settings, for the player, or null.</summary>
        public string Problem { get; }

        public Hotkeys(string chat, string stop)
        {
            bool chatOk = TryParse(chat, DefaultChat, out Keys c), stopOk = TryParse(stop, DefaultStop, out Keys s);
            if (c == s)                 // also when the one that is wrong falls back to the key chosen for the other
            {
                chatOk = stopOk = false;
                c = DefaultChat;
                s = DefaultStop;
            }
            Chat = c;
            Stop = s;
            if (!chatOk || !stopOk) Problem = $"Check [Keys] in GTA5AutoPilot.ini. Using {Name(c)} for chat, {Name(s)} for stop";
        }

        /// <summary>An empty or missing setting means the default. Returns false if what is written cannot be used.</summary>
        private static bool TryParse(string text, Keys fallback, out Keys key)
        {
            key = fallback;
            text = text?.Trim();
            if (string.IsNullOrEmpty(text)) return true;
            if (text.Length == 1 && text[0] >= '0' && text[0] <= '9') text = "D" + text;    // or 9 would be the Tab key
            // Letters and digits only: "F9, F10" and "-1" would be read as something, too.
            if (!char.IsLetter(text[0]) || !text.All(char.IsLetterOrDigit)
                || !Enum.TryParse(text, true, out Keys read) || Taken.Contains(read)) return false;
            key = read;
            return true;
        }

        // With Alt held, the key belongs to another program: Alt+F9 starts a recording in the NVIDIA app.
        public bool IsChat(Keys pressed) => Is(pressed, Chat);
        public bool IsStop(Keys pressed) => Is(pressed, Stop);
        private static bool Is(Keys pressed, Keys key) => (pressed & Keys.KeyCode) == key && (pressed & Keys.Alt) == 0;

        /// <summary>As it is printed on the keyboard, as far as the name says so.</summary>
        public static string Name(Keys key)
        {
            return key >= Keys.D0 && key <= Keys.D9 ? ((char)('0' + (key - Keys.D0))).ToString() : key.ToString();
        }
    }
}
