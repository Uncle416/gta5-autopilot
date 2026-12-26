using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace GTA5AutoPilot
{
    // Only the GTA script thread talks to the game. All controls live on one STA.
    internal sealed class NavigationChat : IDisposable
    {
        internal readonly ConcurrentQueue<(int owner, string text)> Inputs =
            new ConcurrentQueue<(int, string)>();
        /// <summary>Where the window opened and why, for the plugin's log.</summary>
        internal readonly ConcurrentQueue<string> Notes = new ConcurrentQueue<string>();
        private readonly ConcurrentQueue<Action<ChatWindow>> jobs =
            new ConcurrentQueue<Action<ChatWindow>>();
        private volatile bool stopping;
        public volatile bool Active;
        public volatile bool Failed;
        public volatile bool Focused;          // the keyboard belongs to the window; otherwise it is only being looked at
        public volatile string Trip = "";      // one-line trip status, written by the script thread
        public volatile bool English;          // the language the assistant speaks at the moment, likewise
        public volatile bool Sees = true;      // the assistant can look at the game
        public volatile string Note;           // what the assistant wants to say before anything else, or null
        private Thread worker;

        internal string Text(string chinese, string english) => English ? english : chinese;

        /// <summary>Opens the window. If it is open already, it gets the keyboard back.</summary>
        public void Open(int owner)
        {
            if (stopping) return;
            if (Active)
            {
                jobs.Enqueue(w => w.TakeKeyboard());
                return;
            }
            Active = true;
            jobs.Enqueue(w => w.OpenChat(owner));
            if (worker != null) return;
            worker = new Thread(Run) { IsBackground = true, Name = "Navigation chat" };
            worker.SetApartmentState(ApartmentState.STA);
            worker.Start();
        }

        public void Reply(string text, string phase, int owner)
        {
            if (worker != null) jobs.Enqueue(w => w.Receive(text, phase, owner));
        }

        private void Run()
        {
            try
            {
                using (var window = new ChatWindow(this))
                using (var timer = new System.Windows.Forms.Timer { Interval = 40 })
                {
                    timer.Tick += (s, e) =>
                    {
                        try
                        {
                            if (stopping) { Application.ExitThread(); return; }
                            while (jobs.TryDequeue(out var action)) action(window);
                            window.CheckDeadline();
                        }
                        catch { Failed = true; Application.ExitThread(); }
                    };
                    timer.Start();
                    Application.Run();
                }
            }
            catch { Failed = true; }
            finally { Active = Focused = false; }
        }

        public void Dispose()
        {
            stopping = true;
            worker?.Join(500);
        }
    }

    internal static class Theme
    {
        internal static readonly Color Back = Color.FromArgb(17, 20, 26);
        internal static readonly Color Surface = Color.FromArgb(35, 40, 50);
        internal static readonly Color Accent = Color.FromArgb(99, 232, 191);
        internal static readonly Color UserBubble = Color.FromArgb(32, 88, 78);
        internal static readonly Color Text = Color.FromArgb(238, 241, 245);
        internal static readonly Color Muted = Color.FromArgb(146, 156, 171);
        internal static readonly Color Danger = Color.FromArgb(255, 138, 128);

        internal static void FillRound(Graphics g, Color color, Rectangle r, int radius)
        {
            int d = Math.Min(radius * 2, Math.Min(r.Width, r.Height));
            if (d <= 0) return;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var path = new GraphicsPath())
            using (var brush = new SolidBrush(color))
            {
                path.AddArc(r.X, r.Y, d, d, 180, 90);
                path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
                path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
                path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
                path.CloseFigure();
                g.FillPath(brush, path);
            }
        }
    }

    // Never takes focus, so typing continues after a click.
    internal sealed class PillButton : Control
    {
        private readonly Color fill;
        private bool hover;

        internal PillButton(string text, Color fill, Color fore, Action click)
        {
            this.fill = fill;
            Text = text;
            ForeColor = fore;
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                     ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            SetStyle(ControlStyles.Selectable, false);
            Click += (s, e) => click();
        }

        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(Parent.BackColor);
            Theme.FillRound(e.Graphics, hover ? ControlPaint.Light(fill, 0.25f) : fill,
                            new Rectangle(0, 0, Width - 1, Height - 1), Height / 2);
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, ForeColor,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }
    }

    internal enum Speaker { Agent, User, Notice }

    internal sealed class BubbleList : Control
    {
        private const TextFormatFlags Wrap = TextFormatFlags.WordBreak | TextFormatFlags.TextBoxControl |
                                             TextFormatFlags.NoPrefix;
        private const int MaxItems = 60;

        private sealed class Item { internal Speaker Who; internal string Text; internal int Top; internal Size Size; }

        private readonly List<Item> items = new List<Item>();
        private readonly float scale;
        private int total, scroll, dots;
        private bool busy;

        internal BubbleList(float scale)
        {
            this.scale = scale;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                     ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            SetStyle(ControlStyles.Selectable, false);
        }

        internal int Count => items.Count;
        private int S(int value) => (int)(value * scale);
        private int MaxScroll => Math.Max(0, total - Height);

        internal bool Busy
        {
            get => busy;
            set { if (busy == value) return; busy = value; dots = 0; Arrange(); scroll = MaxScroll; }
        }

        internal void Clear() { items.Clear(); scroll = 0; Arrange(); }

        internal void Add(Speaker who, string text)
        {
            bool following = who == Speaker.User || scroll >= MaxScroll - S(4);
            items.Add(new Item { Who = who, Text = text.Replace("\r", "").Trim() });
            if (items.Count > MaxItems) items.RemoveAt(0);
            Arrange();
            scroll = following ? MaxScroll : Math.Min(scroll, MaxScroll);   // do not interrupt reading back
        }

        internal void ScrollBy(int pixels)
        {
            scroll = Math.Max(0, Math.Min(MaxScroll, scroll + pixels));
            Invalidate();
        }

        internal void Animate() { if (busy) { dots++; Invalidate(); } }

        protected override void OnResize(EventArgs e) { base.OnResize(e); Arrange(); scroll = MaxScroll; }

        private void Arrange()
        {
            int y = S(4), limit = Math.Max(1, Width * 82 / 100 - S(24));
            foreach (var item in items)
            {
                item.Top = y;
                int wrapAt = item.Who == Speaker.Notice ? Math.Max(1, Width - S(12)) : limit;
                item.Size = TextRenderer.MeasureText(item.Text, Font, new Size(wrapAt, int.MaxValue), Wrap);
                y += item.Size.Height + (item.Who == Speaker.Notice ? S(10) : S(26));
            }
            total = y + (busy ? S(40) : 0);
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.Clear(BackColor);
            foreach (var item in items)
            {
                int y = item.Top - scroll;
                if (y > Height || y + item.Size.Height + S(20) < 0) continue;
                if (item.Who == Speaker.Notice)
                {
                    var line = new Rectangle((Width - item.Size.Width) / 2, y, item.Size.Width, item.Size.Height);
                    TextRenderer.DrawText(g, item.Text, Font, line, Theme.Muted, Wrap | TextFormatFlags.HorizontalCenter);
                    continue;
                }
                bool user = item.Who == Speaker.User;
                int width = item.Size.Width + S(24), x = user ? Width - width - S(10) : 0;
                Theme.FillRound(g, user ? Theme.UserBubble : Theme.Surface,
                                new Rectangle(x, y, width, item.Size.Height + S(16)), S(12));
                TextRenderer.DrawText(g, item.Text, Font,
                    new Rectangle(x + S(12), y + S(8), item.Size.Width, item.Size.Height), Theme.Text, Wrap);
            }
            if (busy)
            {
                int y = total - S(40) - scroll;
                Theme.FillRound(g, Theme.Surface, new Rectangle(0, y, S(58), S(30)), S(12));
                for (int i = 0; i < 3; i++)
                    Theme.FillRound(g, dots / 8 % 3 == i ? Theme.Accent : Theme.Muted,
                                    new Rectangle(S(15 + i * 11), y + S(12), S(6), S(6)), S(3));
            }
            if (MaxScroll > 0)
            {
                int length = Math.Max(S(24), Height * Height / total);
                Theme.FillRound(g, Theme.Surface, new Rectangle(Width - S(4),
                    (int)((long)(Height - length) * scroll / MaxScroll), S(3), length), S(2));
            }
        }
    }

    internal class ChatWindow : Form
    {
        private const int ConfirmGuardMs = 600;     // a second Enter typed before the plan was visible is ignored
        private const int ReadS = 5, DecideS = 15;  // how long it stays when the keyboard has gone back to the game
        // Label on the button, line it sends.
        private static readonly (string, string)[] ChineseShortcuts =
            { ("到哪了", "到哪了"), ("前面路况", "前面路况怎么样"), ("开慢点", "开慢点"), ("停下", "停下") };
        private static readonly (string, string)[] EnglishShortcuts =
            { ("Status", "Where are we?"), ("Road ahead", "How is the road ahead?"), ("Slower", "Slow down"), ("Stop", "Stop") };
        private static readonly (string, string)[] ChineseBlind =
            { ("到哪了", "到哪了"), ("跳过", "跳过这一站"), ("开慢点", "开慢点"), ("停下", "停下") };
        private static readonly (string, string)[] EnglishBlind =
            { ("Status", "Where are we?"), ("Skip", "Skip this stop"), ("Slower", "Slow down"), ("Stop", "Stop") };
        private readonly NavigationChat bridge;
        private readonly BubbleList bubbles;
        private readonly TextBox editor = new TextBox();
        private readonly Label title = new Label(), hint = new Label(), trip = new Label(), close = new Label();
        private readonly PillButton yes, no;
        private readonly List<PillButton> shortcuts = new List<PillButton>();
        private readonly List<string> sent = new List<string>();
        private readonly float scale;
        private int owner, recall, read = ReadS;
        private bool confirming, english;
        private (string chinese, string english) hinted;
        private IntPtr game;
        private DateTime confirmFrom, placeUntil, takeUntil, giveUntil, leaveAt = DateTime.MaxValue, mouseMoved;
        private Point mouse;
        private InputLanguage typedWith, gameInput;     // of the window when it was last used, and of the game
        private int moved;
        private DateTime hideAt = DateTime.MaxValue;
        private DateTime timeout = DateTime.MaxValue;

        internal ChatWindow(NavigationChat bridge)
        {
            this.bridge = bridge;
            // Not CreateGraphics(): that makes the window right now, where Windows likes it, and it shows up there first.
            using (var graphics = Graphics.FromHwnd(IntPtr.Zero)) scale = Math.Max(1f, graphics.DpiX / 96f);
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            AutoScaleMode = AutoScaleMode.None;
            TopMost = true;
            ShowInTaskbar = false;
            KeyPreview = true;
            DoubleBuffered = true;
            BackColor = Theme.Back;
            ForeColor = Theme.Text;
            Font = new Font("Microsoft YaHei UI", 10);
            var small = new Font(Font.FontFamily, 8.5f);
            ClientSize = new Size(S(420), S(448));

            title.ForeColor = Theme.Accent;
            title.Font = new Font(Font, FontStyle.Bold);
            Place(title, 18, 13, 90, 24);
            trip.Font = small;
            trip.ForeColor = Theme.Muted;
            trip.AutoEllipsis = true;
            trip.UseMnemonic = false;
            trip.TextAlign = ContentAlignment.MiddleRight;
            Place(trip, 110, 13, 292, 24);

            bubbles = new BubbleList(scale) { BackColor = Theme.Back };
            Place(bubbles, 18, 46, 390, 270);

            for (int i = 0; i < ChineseShortcuts.Length; i++)
            {
                int index = i;
                var chip = new PillButton("", Theme.Surface, i == ChineseShortcuts.Length - 1 ? Theme.Danger : Theme.Text,
                                          () => SendLine(Shortcuts[index].line)) { Font = small };
                Controls.Add(chip);
                shortcuts.Add(chip);
            }
            yes = new PillButton("", Theme.Accent, Theme.Back, Agree) { Font = new Font(Font, FontStyle.Bold) };
            no = new PillButton("", Theme.Surface, Theme.Text, () => SendLine(T("不", "no")));
            Place(yes, 18, 324, 268, 34);
            Place(no, 294, 324, 108, 34);

            var box = new Panel { BackColor = Theme.Back };
            box.Paint += (s, e) => Theme.FillRound(e.Graphics, Theme.Surface, new Rectangle(0, 0, box.Width - 1, box.Height - 1), S(14));
            box.Click += (s, e) => editor.Focus();
            Place(box, 18, 368, 384, 42);
            editor.MaxLength = 400;
            editor.ForeColor = Theme.Text;
            editor.BackColor = Theme.Surface;
            editor.BorderStyle = BorderStyle.None;
            editor.ImeMode = ImeMode.NoControl;
            editor.Font = new Font(Font.FontFamily, 11);
            editor.SetBounds(S(14), (S(42) - editor.PreferredHeight) / 2, S(356), editor.PreferredHeight);
            editor.TextChanged += (s, e) => { if (editor.TextLength > 0) hideAt = DateTime.MaxValue; };
            box.Controls.Add(editor);

            hint.Font = small;
            hint.ForeColor = Theme.Muted;
            hint.TextAlign = ContentAlignment.MiddleLeft;
            Place(hint, 18, 416, 300, 22);
            close.Font = small;
            close.ForeColor = Theme.Muted;
            close.Cursor = Cursors.Hand;
            close.TextAlign = ContentAlignment.MiddleRight;
            close.Click += (s, e) => Dismiss();
            Place(close, 322, 416, 80, 22);
            Relabel();

            KeyDown += OnKey;
            MouseWheel += (s, e) => { hideAt = DateTime.MaxValue; bubbles.ScrollBy(-e.Delta * S(48) / 120); };
            FormClosing += (s, e) =>
            {
                if (e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; Dismiss(); }
            };
        }

        private int S(int value) => (int)(value * scale);
        private string T(string chinese, string other) => english ? other : chinese;
        private (string label, string line)[] Shortcuts => english
            ? bridge.Sees ? EnglishShortcuts : EnglishBlind
            : bridge.Sees ? ChineseShortcuts : ChineseBlind;

        private void Relabel()
        {
            english = bridge.English;
            Text = T("GTA5 导航助手", "GTA5 Navigation");
            title.Text = T("导航助手", "Navigator");
            close.Text = T("Esc 收起", "Esc to close");
            yes.Text = T("确认  Enter", "Confirm  Enter");
            no.Text = T("放弃", "Cancel");
            Hint(hinted.chinese, hinted.english);
            int x = S(18);
            for (int i = 0; i < shortcuts.Count; i++)
            {
                shortcuts[i].Text = Shortcuts[i].label;
                int width = TextRenderer.MeasureText(shortcuts[i].Text, shortcuts[i].Font).Width + S(28);
                shortcuts[i].SetBounds(x, S(326), width, S(30));
                x += width + S(8);
            }
            Invalidate(true);
        }

        private void Hint(string chinese, string other)
        {
            hinted = (chinese, other);
            hint.Text = T(chinese, other);
        }

        private void Place(Control control, int x, int y, int width, int height)
        {
            control.SetBounds(S(x), S(y), S(width), S(height));
            Controls.Add(control);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            try
            {
                int round = 2;      // Windows 11 only. Older systems keep square corners.
                DwmSetWindowAttribute(Handle, 33, ref round, sizeof(int));
                int still = 1;      // no flying in or out
                DwmSetWindowAttribute(Handle, 3, ref still, sizeof(int));
            }
            catch (Exception ex) when (ex is DllNotFoundException || ex is EntryPointNotFoundException) { }
        }

        private void OnKey(object sender, KeyEventArgs e)
        {
            switch (e.KeyCode)
            {
                case Keys.Escape:
                    Dismiss();
                    break;
                case Keys.Enter:
                    if (editor.Text.Trim().Length > 0) SendLine(editor.Text);
                    else if (confirming && DateTime.UtcNow >= confirmFrom) Agree();
                    break;
                case Keys.Up:
                case Keys.Down:
                    if (sent.Count == 0) break;
                    recall = Math.Max(0, Math.Min(sent.Count, recall + (e.KeyCode == Keys.Up ? -1 : 1)));
                    editor.Text = recall < sent.Count ? sent[recall] : "";
                    editor.SelectionStart = editor.TextLength;
                    break;
                case Keys.PageUp:
                case Keys.PageDown:
                    hideAt = DateTime.MaxValue;
                    bubbles.ScrollBy((e.KeyCode == Keys.PageUp ? -1 : 1) * bubbles.Height * 3 / 4);
                    break;
                default:
                    return;
            }
            e.Handled = e.SuppressKeyPress = true;
        }

        internal void OpenChat(int id)
        {
            game = GetForegroundWindow();
            giveUntil = DateTime.MinValue;
            Prepare(id);
            Location = Corner(out string why);
            if (!IsHandleCreated) CreateHandle();       // in its place, but not to be seen before the controls are there
            Show();
            TakeKeyboard();
            // Seen in the game, not outside of it: the first time the window stood left of the middle, near the top.
            placeUntil = DateTime.UtcNow.AddSeconds(3);
            moved = 0;
            bridge.Notes.Enqueue($"{why}, shown at {Standing().Location}, size {Size}, scale {scale:0.##}");
        }

        /// <summary>The window belongs to the game's program, so Windows allows this, but the game may want it back at once.</summary>
        internal void TakeKeyboard()
        {
            if (!Visible) return;
            var front = GetForegroundWindow();
            if (front != Handle && front != IntPtr.Zero) game = front;
            takeUntil = DateTime.UtcNow.AddMilliseconds(800);
            leaveAt = DateTime.MaxValue;
            Take();
        }

        private void Take()
        {
            SetForegroundWindow(Handle);
            Activate();
            editor.Focus();
        }

        protected override void OnActivated(EventArgs e)
        {
            base.OnActivated(e);
            bridge.Focused = true;
            leaveAt = DateTime.MaxValue;
            gameInput = InputLanguage.CurrentInputLanguage;
            UseInput(typedWith ?? (english ? null : Installed(true)));
            ClipCursor(IntPtr.Zero);        // the game keeps the mouse inside its own window
        }

        protected override void OnDeactivate(EventArgs e)
        {
            base.OnDeactivate(e);
            bridge.Focused = false;
        }

        protected override bool ProcessTabKey(bool forward)     // WinForms keeps this key from KeyDown
        {
            SwitchInput();
            return true;
        }

        /// <summary>Chinese and back with one key. The usual shortcuts of Windows do not always work above the game.</summary>
        private void SwitchInput()
        {
            UseInput(Installed(!IsChinese(InputLanguage.CurrentInputLanguage)));
            typedWith = InputLanguage.CurrentInputLanguage;
        }

        private static bool IsChinese(InputLanguage language) => language.Culture.TwoLetterISOLanguageName == "zh";

        private static InputLanguage Installed(bool chinese)
        {
            foreach (InputLanguage language in InputLanguage.InstalledInputLanguages)
                if (IsChinese(language) == chinese) return language;
            return null;
        }

        private static void UseInput(InputLanguage language)
        {
            if (language != null && !language.Equals(InputLanguage.CurrentInputLanguage)) InputLanguage.CurrentInputLanguage = language;
        }

        // Lower right of the game: clear of the road ahead, the minimap and the subtitles.
        private Point Corner(out string why)
        {
            var area = Screen.FromPoint(Cursor.Position).WorkingArea;
            GetWindowThreadProcessId(game, out int process);
            bool ours = process == System.Diagnostics.Process.GetCurrentProcess().Id && !(IsHandleCreated && game == Handle);
            bool known = GetWindowRect(game, out var r);
            var window = Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom);
            bool use = ours && known && window.Width >= Width && window.Height >= Height;
            why = $"screen {area}, window in front {window}{(ours ? "" : " of another program")}{(use ? "" : ", not used")}";
            if (use) area = window;
            return new Point(area.Right - Width - S(28), area.Bottom - Height - S(48));
        }

        private Rectangle Standing()
        {
            GetWindowRect(Handle, out var r);
            return Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom);
        }

        private void KeepPlace()
        {
            if (DateTime.UtcNow >= placeUntil) return;
            Point corner = Corner(out string why), at = Standing().Location;
            if (Math.Abs(at.X - corner.X) <= 2 && Math.Abs(at.Y - corner.Y) <= 2) return;
            SetWindowPos(Handle, IntPtr.Zero, corner.X, corner.Y, 0, 0, 0x15);     // no size, order or activation
            if (moved++ < 3) bridge.Notes.Enqueue($"stood at {at}, moved to {Standing().Location}; {why}");
        }

        internal void Prepare(int id)
        {
            if (owner != id) bubbles.Clear();
            owner = id;
            hideAt = timeout = leaveAt = DateTime.MaxValue;
            recall = sent.Count;
            bubbles.Busy = false;
            SetConfirming(false);
            bool both = Installed(true) != null && Installed(false) != null;
            Hint("Enter 发送 · ↑ 上一条" + (both ? " · Tab 换输入法" : ""), "Enter: send · ↑: previous" + (both ? " · Tab: 中/EN" : ""));
            Relabel();
            trip.Text = bridge.Trip;
            if (bubbles.Count > 0) return;
            bubbles.Add(Speaker.Agent, T("想去哪儿？", "Where to? ") +
                (bridge.Sees ? T("也可以问我前面的路况。", "You can also ask me about the road ahead.") : "") +
                T("\n例如：先去机场，再去游乐园", "\nFor example: go to the airport, then the amusement park"));
            if (bridge.Note != null) bubbles.Add(Speaker.Notice, bridge.Note);
        }

        private void SetConfirming(bool value)
        {
            confirming = value;
            confirmFrom = DateTime.UtcNow.AddMilliseconds(ConfirmGuardMs);
            yes.Visible = no.Visible = value;
            foreach (var chip in shortcuts) chip.Visible = !value;
        }

        private void Agree() => SendLine(T("好", "yes"));

        internal void SendLine(string line)
        {
            line = line.Trim();
            if (line.Length == 0) return;
            editor.Clear();
            if (!confirming && (sent.Count == 0 || sent[sent.Count - 1] != line)) sent.Add(line);
            if (sent.Count > 30) sent.RemoveAt(0);
            recall = sent.Count;
            SetConfirming(false);
            bubbles.Add(Speaker.User, line);
            bubbles.Busy = true;
            Hint("正在处理…", "Working on it…");
            hideAt = DateTime.MaxValue;
            timeout = DateTime.UtcNow.AddSeconds(65);
            bridge.Inputs.Enqueue((owner, line));
            editor.Focus();
        }

        internal void Receive(string text, string phase, int id)
        {
            if (owner != id) return;
            bubbles.Add(phase == "notice" ? Speaker.Notice : Speaker.Agent, text);
            leaveAt = DateTime.MaxValue;        // time to read this one
            read = Math.Min(12, 4 + text.Length / 18);
            if (!Visible || phase == "notice") return;
            timeout = hideAt = DateTime.MaxValue;
            bubbles.Busy = false;
            SetConfirming(phase == "confirm");
            if (phase == "confirm") Hint("也可以直接输入新的要求", "Or type what you want instead");
            else if (phase == "clarify") Hint("请补充信息，Enter 发送", "Type your answer, Enter to send");
            else
            {
                Hint("可继续输入，稍后自动收起", "Keep typing, or this closes soon");
                if (editor.TextLength == 0)
                    hideAt = DateTime.UtcNow.AddSeconds(read);
            }
        }

        internal void CheckDeadline()
        {
            var now = DateTime.UtcNow;
            var front = GetForegroundWindow();
            if (!Visible)
            {
                // The game did not get the keyboard back: once more.
                if (now < giveUntil && front != game && (front == IntPtr.Zero || front == Handle)) SetForegroundWindow(game);
                else if (giveUntil != DateTime.MinValue)
                {
                    bridge.Notes.Enqueue(front == game ? "closed, keyboard back in the game" : "closed, keyboard in another program");
                    giveUntil = DateTime.MinValue;
                }
                return;
            }
            KeepPlace();
            if (now < takeUntil)
            {
                if (front == game) Take();
            }
            else if (takeUntil != DateTime.MinValue)
            {
                bridge.Notes.Enqueue(front == Handle ? "has the keyboard" : "did not get the keyboard");
                takeUntil = DateTime.MinValue;
            }
            if (Cursor.Position != mouse) { mouse = Cursor.Position; mouseMoved = now; }
            // Left alone while the keyboard is in the game: it must not stand there for ever.
            if (front == Handle || bubbles.Busy) leaveAt = DateTime.MaxValue;
            else if (leaveAt == DateTime.MaxValue) leaveAt = now.AddSeconds(confirming ? DecideS : Math.Max(ReadS, read));
            if (now >= leaveAt)
            {
                Dismiss(true);
                return;
            }
            bubbles.Animate();
            if (english != bridge.English) Relabel();
            if (trip.Text != bridge.Trip) trip.Text = bridge.Trip;
            if (DateTime.UtcNow >= timeout)
            {
                timeout = DateTime.MaxValue;
                bubbles.Busy = false;
                Hint("未收到回复，请检查助手连接", "No reply. Is the assistant running?");
            }
            bool pointing = Bounds.Contains(mouse) && now < mouseMoved.AddSeconds(ReadS);
            if (now >= hideAt && editor.TextLength == 0 && !pointing) Dismiss();
        }

        private void Dismiss(bool keepDraft = false)
        {
            if (!Visible) return;
            bridge.Inputs.Enqueue((owner, null));
            if (!keepDraft) editor.Clear();
            // Only hand focus back to the game if the user has not already switched elsewhere.
            if (game != IntPtr.Zero && GetForegroundWindow() == Handle)
            {
                typedWith = InputLanguage.CurrentInputLanguage;
                UseInput(gameInput);        // a Chinese input method would catch the keys for driving
                SetForegroundWindow(game);
                giveUntil = DateTime.UtcNow.AddSeconds(1);
            }
            Hide();
            bridge.Focused = bridge.Active = false;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Rect { public int Left, Top, Right, Bottom; }

        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern bool ClipCursor(IntPtr area);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Rect rect);
        [DllImport("user32.dll")] private static extern int GetWindowThreadProcessId(IntPtr window, out int process);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, int flags);
        [DllImport("dwmapi.dll")] private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
    }
}
