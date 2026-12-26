namespace GTA5AutoPilot
{
    /// <summary>What the window says while there is no trip: another line each time it opens, fitting the hour in the game.</summary>
    public static class Greetings
    {
        public const int Each = 4;      // lines for every part of the day

        // {0} is where the name goes, with the comma in front of it.
        private static readonly (float until, string[] chinese, string[] english)[] Parts =
        {
            (5, new[] { "夜深了{0}", "还没睡呀{0}？", "深夜好{0}", "晚上好{0}" },
                new[] { "Still up{0}?", "Up late{0}?", "Evening{0}", "Hey{0}" }),
            (11, new[] { "早上好{0}", "早安{0}", "早呀{0}", "您好{0}" },
                new[] { "Good morning{0}", "Morning{0}", "Rise and shine{0}", "Hello{0}" }),
            (13, new[] { "中午好{0}", "午安{0}", "吃了吗{0}？", "您好{0}" },
                new[] { "Good afternoon{0}", "Lunch time{0}?", "Hi there{0}", "Hello{0}" }),
            (18, new[] { "下午好{0}", "又见面了{0}", "您好{0}", "嗨{0}" },
                new[] { "Good afternoon{0}", "Afternoon{0}", "Hi there{0}", "Hello{0}" }),
            (23, new[] { "晚上好{0}", "欢迎回来{0}", "您好{0}", "嗨{0}" },
                new[] { "Good evening{0}", "Evening{0}", "Welcome back{0}", "Hey{0}" })
        };

        /// <param name="player">Name of the player, or null when the game does not say.</param>
        /// <param name="turn">Which of the lines, 0 to Each - 1.</param>
        public static string Line(float hour, string player, bool english, int turn)
        {
            var part = Parts[0];        // from 23 on it is night again
            foreach (var one in Parts)
                if (hour < one.until) { part = one; break; }
            string name = string.IsNullOrEmpty(player) ? "" : (english ? ", " : "，") + player;
            return (english ? part.english : part.chinese)[turn].Replace("{0}", name);
        }
    }
}
