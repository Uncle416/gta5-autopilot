using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

namespace GTA5AutoPilot
{
    /// <summary>Dark, round and quiet, with the dusk of Los Santos in the icon and in what the user says.</summary>
    internal static class Theme
    {
        internal static readonly Color Back = Color.FromArgb(20, 18, 25);
        internal static readonly Color Surface = Color.FromArgb(41, 38, 51);
        internal static readonly Color Raised = Color.FromArgb(58, 54, 71);         // Surface under the mouse
        internal static readonly Color Dusk = Color.FromArgb(178, 58, 122);         // left end of the warm colour
        internal static readonly Color Glow = Color.FromArgb(226, 104, 80);         // right end
        internal static readonly Color Text = Color.FromArgb(243, 240, 246);
        internal static readonly Color Muted = Color.FromArgb(150, 144, 163);
        internal static readonly Color Soft = Color.FromArgb(200, 196, 210);         // on the sky
        internal static readonly Color Danger = Color.FromArgb(255, 138, 124);
        internal const TextFormatFlags Middle = TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter |
                                                TextFormatFlags.NoPrefix;

        internal static GraphicsPath Round(RectangleF r, float radius)
        {
            float d = Math.Max(1, Math.Min(radius * 2, Math.Min(r.Width, r.Height)));
            var path = new GraphicsPath();
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        internal static void FillRound(Graphics g, Color color, Rectangle r, int radius) => FillRound(g, color, color, r, radius);

        internal static void FillRound(Graphics g, Color left, Color right, Rectangle r, int radius)
        {
            if (r.Width <= 0 || r.Height <= 0) return;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var path = Round(r, radius))
            using (var brush = new LinearGradientBrush(new Rectangle(r.X - 1, r.Y - 1, r.Width + 2, r.Height + 2), left, right, 20f))
                g.FillPath(brush, path);
        }

        internal static void Prepare(Action<ControlStyles, bool> set)
        {
            set(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                ControlStyles.ResizeRedraw, true);
            set(ControlStyles.Selectable, false);       // never takes focus, so typing continues after a click
        }
    }

    internal sealed class PillButton : Control
    {
        private readonly bool warm;
        private bool hover;

        internal PillButton(Color fore, Action click, bool warm = false)
        {
            this.warm = warm;
            ForeColor = fore;
            Cursor = Cursors.Hand;
            Theme.Prepare(SetStyle);
            Click += (s, e) => click();
        }

        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            Color left = warm ? Theme.Dusk : hover ? Theme.Raised : Theme.Surface, right = warm ? Theme.Glow : left;
            if (warm && hover) { left = ControlPaint.Light(left, 0.2f); right = ControlPaint.Light(right, 0.2f); }
            e.Graphics.Clear(Parent.BackColor);
            Theme.FillRound(e.Graphics, left, right, new Rectangle(0, 0, Width - 1, Height - 1), Height / 2);
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, ForeColor, Theme.Middle);
        }
    }

    /// <summary>The colour of the sky over the city: warm at sunrise and sunset, blue by day, midnight at night.</summary>
    internal static class Sky
    {
        private static readonly (Color left, Color right) Night = (Color.FromArgb(24, 28, 78), Color.FromArgb(52, 50, 122));
        private static readonly (Color left, Color right) Warm = (Color.FromArgb(104, 44, 110), Color.FromArgb(204, 92, 74));
        private static readonly (Color left, Color right) Day = (Color.FromArgb(28, 84, 156), Color.FromArgb(74, 150, 204));
        private static readonly Color Cloud = Color.FromArgb(58, 68, 86);
        private static readonly (double hour, (Color left, Color right) sky)[] Hours =
        {
            (0, Night), (4.5, Night), (6, Warm), (7.5, Warm), (9, Day), (17.5, Day), (19, Warm), (20.5, Warm), (22, Night), (24, Night)
        };

        internal static (Color left, Color right) At(double hour, double rain)
        {
            hour = (hour % 24 + 24) % 24;
            int next = 1;
            while (Hours[next].hour < hour) next++;
            var (from, a) = Hours[next - 1];
            var (to, b) = Hours[next];
            double share = (hour - from) / (to - from), grey = 0.5 * Math.Max(0, Math.Min(1, rain));
            return (Mix(Mix(a.left, b.left, share), Cloud, grey), Mix(Mix(a.right, b.right, share), Cloud, grey));
        }

        private static Color Mix(Color a, Color b, double share)
        {
            int Part(int x, int y) => (int)Math.Round(x + (y - x) * share);
            return Color.FromArgb(Part(a.R, b.R), Part(a.G, b.G), Part(a.B, b.B));
        }
    }

    /// <summary>Icon, name and trip, like the top of a chat on a phone, under the sky of the game.</summary>
    internal sealed class Header : Control
    {
        private readonly float scale;
        private readonly Font small;
        private string trip = "";
        private (Color left, Color right) sky = Sky.At(19.5, 0);
        private float rain;

        internal Header(float scale, Font small)
        {
            this.scale = scale;
            this.small = small;
            Theme.Prepare(SetStyle);
        }

        internal string Trip
        {
            get => trip;
            set { if (trip == value) return; trip = value; Invalidate(); }
        }

        /// <summary>Called all the time. Paints only when the colour has changed or drops are falling.</summary>
        internal void Weather(float hour, float level)
        {
            var now = Sky.At(hour, level);
            if (now == sky && level < 0.02f && rain < 0.02f) return;
            sky = now;
            rain = level;
            Invalidate();
        }

        private void Rain(Graphics g)
        {
            if (rain < 0.02f) return;
            double Part(double value) => value - Math.Floor(value);
            double seconds = Environment.TickCount / 1000.0;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            for (int i = 0, count = 16 + (int)(40 * Math.Min(1, rain)); i < count; i++)
            {
                double near = Part(i * 0.377), length = (7 + 9 * near) * scale;
                double fall = seconds * (0.9 + 0.8 * near) + i * 0.731;
                double x = Part(i * 0.618 + Math.Floor(fall) * 0.287) * (Width + length), y = Part(fall) * (Height + length) - length;
                int alpha = (int)((45 + 75 * near) * Math.Max(0, 1 - y / Height));
                if (alpha <= 0) continue;
                using (var pen = new Pen(Color.FromArgb(alpha, 214, 226, 245), scale * (0.7f + 0.5f * (float)near)))
                    g.DrawLine(pen, (float)x, (float)y, (float)(x - length * 0.25), (float)(y + length));
            }
        }

        protected override void OnTextChanged(EventArgs e) { base.OnTextChanged(e); Invalidate(); }
        private int S(float value) => (int)(value * scale);

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            using (var colour = new LinearGradientBrush(new Rectangle(-1, 0, Width + 2, Height), sky.left, sky.right, 0f))
                g.FillRectangle(colour, ClientRectangle);
            using (var fade = new LinearGradientBrush(new Rectangle(0, -1, Width, Height + 2), Color.FromArgb(90, Theme.Back), Theme.Back, 90f))
                g.FillRectangle(fade, ClientRectangle);
            Rain(g);
            Icon(g, S(18), S(15), S(38));
            const TextFormatFlags line = TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding | TextFormatFlags.VerticalCenter |
                                         TextFormatFlags.EndEllipsis;
            TextRenderer.DrawText(g, Text, Font, new Rectangle(S(67), S(13), Width - S(85), S(23)), Theme.Text, line);
            TextRenderer.DrawText(g, trip, small, new Rectangle(S(67), S(35), Width - S(85), S(20)), Theme.Soft, line);
        }

        /// <summary>A palm in front of the evening sun, drawn in units of 38.</summary>
        private static void Icon(Graphics g, int x, int y, int size)
        {
            var before = g.Save();
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TranslateTransform(x, y);
            g.ScaleTransform(size / 38f, size / 38f);
            using (var shape = Theme.Round(new RectangleF(0, 0, 38, 38), 11))
            using (var sky = new LinearGradientBrush(new RectangleF(0, -1, 38, 40), Color.Black, Color.Black, 90f))
            using (var sun = new SolidBrush(Color.FromArgb(255, 226, 160)))
            using (var dark = new SolidBrush(Color.FromArgb(46, 18, 52)))
            using (var trunk = new Pen(dark, 2.1f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
            {
                sky.InterpolationColors = new ColorBlend
                {
                    Colors = new[] { Color.FromArgb(104, 44, 132), Color.FromArgb(214, 72, 116), Color.FromArgb(250, 164, 92) },
                    Positions = new[] { 0f, 0.55f, 1f }
                };
                g.FillPath(sky, shape);
                g.FillEllipse(sun, 8, 12, 17, 17);
                g.SetClip(shape);
                g.FillEllipse(dark, -8, 31, 54, 20);
                g.DrawBezier(trunk, 21, 33, 21.5f, 26, 24, 20, 23.5f, 14);
                foreach (var (dx, dy) in new[] { (-1f, 0.5f), (-1.1f, -0.05f), (-0.6f, -0.5f), (0.5f, -0.5f), (1.05f, -0.05f), (0.95f, 0.5f) })
                    using (var leaf = new GraphicsPath())
                    {
                        const float reach = 10.5f;
                        float cx = 23.5f, cy = 14, ex = cx + dx * reach, ey = cy + dy * reach;
                        float mx = cx + dx * reach * 0.5f, my = cy + dy * reach * 0.5f - reach * 0.34f;
                        leaf.AddBezier(cx, cy, mx, my, mx, my, ex, ey);
                        leaf.AddBezier(ex, ey, mx, my + reach * 0.34f, mx, my + reach * 0.34f, cx, cy);
                        g.FillPath(dark, leaf);
                    }
            }
            g.Restore(before);
        }
    }
}
