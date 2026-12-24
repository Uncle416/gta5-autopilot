using System;
using System.Collections.Concurrent;
using System.Drawing;
using System.Threading;
using System.Windows.Forms;

namespace GTA5AutoPilot
{
    // Only the GTA script thread talks to the game. All controls live on one STA.
    internal sealed class NavigationChat : IDisposable
    {
        internal readonly ConcurrentQueue<(int owner, string text)> Inputs =
            new ConcurrentQueue<(int, string)>();
        private readonly ConcurrentQueue<Action<ChatWindow>> jobs =
            new ConcurrentQueue<Action<ChatWindow>>();
        private volatile bool stopping;
        public volatile bool Active;
        public volatile bool Failed;
        private Thread worker;

        public void Open(int owner)
        {
            if (Active || stopping) return;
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
            finally { Active = false; }
        }

        public void Dispose()
        {
            stopping = true;
            worker?.Join(500);
        }
    }

    internal sealed class ChatWindow : Form
    {
        private readonly NavigationChat bridge;
        private readonly RichTextBox history = new RichTextBox();
        private readonly TextBox editor = new TextBox();
        private readonly Label hint = new Label();
        private readonly Button yes, no;
        private int owner;
        private DateTime hideAt = DateTime.MaxValue;
        private DateTime timeout = DateTime.MaxValue;
        private static readonly Color Mint = Color.FromArgb(99, 232, 191);
        private static readonly Color Pale = Color.FromArgb(165, 190, 215);
        private static readonly Color PanelColor = Color.FromArgb(31, 44, 59);

        internal ChatWindow(NavigationChat bridge)
        {
            this.bridge = bridge;
            Text = "GTA5 导航助手";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            TopMost = true;
            ShowInTaskbar = false;
            KeyPreview = true;
            BackColor = Color.FromArgb(15, 24, 35);
            ForeColor = Color.White;
            Font = new Font("Microsoft YaHei UI", 11);

            AutoScaleMode = AutoScaleMode.None;
            ClientSize = new Size(556, 386);
            Controls.Add(new Label { Text="导航助手", ForeColor=Mint, Bounds=new Rectangle(20,14,120,30),
                Font=new Font(Font, FontStyle.Bold) });
            var close = MakeButton("收起  Esc", 438, 10, 98, Dismiss);
            close.ForeColor = Pale;
            history.SetBounds(20,54,516,212);
            history.BackColor = BackColor;
            history.BorderStyle = BorderStyle.None;
            history.ReadOnly = true;
            history.TabStop = false;
            history.DetectUrls = false;
            history.ScrollBars = RichTextBoxScrollBars.Vertical;
            history.ForeColor = ForeColor;
            Controls.Add(history);
            hint.SetBounds(20,278,300,32);
            hint.TextAlign = ContentAlignment.MiddleLeft;
            hint.ForeColor = Pale;
            Controls.Add(hint);
            no = MakeButton("放弃", 338, 278, 78, () => SendLine("不"));
            yes = MakeButton("确认路线", 424, 278, 112, () => SendLine("好"));
            yes.ForeColor = Mint;
            var box = new Panel { BackColor=PanelColor, Bounds=new Rectangle(20,322,410,44) };
            box.Controls.Add(new Label { Text="你", ForeColor=Pale, Bounds=new Rectangle(11,10,32,26) });
            editor.SetBounds(46,10,350,26);
            editor.MaxLength = 200;
            editor.ForeColor = Color.White;
            editor.BackColor = PanelColor;
            editor.BorderStyle = BorderStyle.None;
            editor.ImeMode = ImeMode.NoControl;
            editor.TextChanged += (s,e) => { if (editor.TextLength > 0) hideAt = DateTime.MaxValue; };
            box.Controls.Add(editor);
            Controls.Add(box);
            var send = MakeButton("发送", 440, 322, 96, () => SendLine(editor.Text));
            send.Height = 44;
            send.BackColor = Mint;
            send.ForeColor = BackColor;
            AcceptButton = send;
            using (var graphics = CreateGraphics())
            {
                float scale = graphics.DpiX / 96f;
                if (scale > 1f) Scale(new SizeF(scale, scale));
            }
            KeyDown += (s,e) =>
            {
                if (e.KeyCode == Keys.Escape) { e.SuppressKeyPress = true; Dismiss(); }
            };
            FormClosing += (s,e) =>
            {
                if (e.CloseReason == CloseReason.UserClosing) { e.Cancel=true; Dismiss(); }
            };
        }

        private Button MakeButton(string label, int x, int y, int width, Action click)
        {
            var b = new Button { Text=label, Bounds=new Rectangle(x,y,width,34),
                BackColor=PanelColor, FlatStyle=FlatStyle.Flat, Cursor=Cursors.Hand };
            b.FlatAppearance.BorderSize = 0;
            b.Click += (s,e) => click();
            Controls.Add(b);
            return b;
        }

        internal void OpenChat(int id)
        {
            if (owner != id) history.Clear();
            owner = id;
            hideAt = timeout = DateTime.MaxValue;
            yes.Visible = no.Visible = false;
            hint.Text = "输入目的地或查询行程";
            if (history.TextLength == 0) AddLine(false, "想去哪儿？试试「先去 A 点，再去 B 点」。");
            var area = Screen.FromPoint(Cursor.Position).WorkingArea;
            Location = new Point(area.Left + (area.Width-Width)/2, area.Top + Math.Max(0,(area.Height-Height)/3));
            Show();
            Activate();
            editor.Focus();
        }

        private void AddLine(bool user, string text)
        {
            if (history.TextLength > 16000)
            {
                history.Select(0, history.Text.IndexOf('\n', 4000)+1);
                history.SelectedText = "";
            }
            history.Select(history.TextLength,0);
            history.SelectionColor = user ? Pale : Mint;
            if (history.TextLength > 0) history.AppendText("\n");
            history.AppendText(user ? "你    " : "导航    ");
            history.SelectionColor = Color.White;
            history.AppendText(text);
            history.Select(history.TextLength,0);
            history.ScrollToCaret();
        }

        private void SendLine(string line)
        {
            line = line.Trim();
            if (line.Length == 0) return;
            editor.Clear();
            yes.Visible = no.Visible = false;
            AddLine(true, line);
            hint.Text = "正在处理…";
            hideAt = DateTime.MaxValue;
            timeout = DateTime.UtcNow.AddSeconds(65);
            bridge.Inputs.Enqueue((owner,line));
            editor.Focus();
        }

        internal void Receive(string text, string phase, int id)
        {
            if (owner != id) return;
            AddLine(false, text);
            if (!Visible || phase == "notice") return;
            timeout = hideAt = DateTime.MaxValue;
            yes.Visible = no.Visible = phase == "confirm";
            if (phase == "confirm") hint.Text = "请核对路线，也可以直接改口";
            else if (phase == "clarify") hint.Text = "请补充信息，回车发送";
            else
            {
                hint.Text = "继续输入，或稍后自动收起";
                if (editor.TextLength == 0)
                    hideAt = DateTime.UtcNow.AddSeconds(Math.Min(12, 4 + text.Length/18));
            }
        }

        internal void CheckDeadline()
        {
            if (!Visible) return;
            if (DateTime.UtcNow >= timeout)
            {
                timeout = DateTime.MaxValue;
                hint.Text = "未收到回复，请检查助手连接";
            }
            if (DateTime.UtcNow >= hideAt && editor.TextLength == 0) Dismiss();
        }

        private void Dismiss()
        {
            if (!Visible) return;
            bridge.Inputs.Enqueue((owner,null));
            editor.Clear();
            Hide();
            bridge.Active = false;
        }
    }
}
