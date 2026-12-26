using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

namespace GTA5AutoPilot
{
    /// <summary>
    /// The navigation assistant in the folder GTA5AutoPilot of the game, running without a window. It reads its keys from
    /// the settings file itself. The pipe to its input is its leash: it ends when the pipe closes, so also after a crash.
    /// </summary>
    internal sealed class Assistant
    {
        private readonly string _folder, _settings, _python;
        private readonly object _gate = new object();
        private volatile Process _process;
        private volatile bool _wanted;
        private volatile string _problem;

        internal Assistant(string gameFolder, string settings)
        {
            _folder = Path.Combine(gameFolder, "GTA5AutoPilot");
            _python = Path.Combine(_folder, "python", "python.exe");
            _settings = settings;
        }

        internal bool Installed => File.Exists(_python);

        /// <summary>It was asked to start and has not ended since.</summary>
        internal bool Running => _wanted && _problem == null;

        /// <summary>Why it is not running although it should be, or null. The first call after its end finds out.</summary>
        internal string Problem()
        {
            Process process = _process;
            if (_wanted && _problem == null && process != null && process.HasExited) _problem = "ended with code " + process.ExitCode;
            return _problem;
        }

        /// <summary>In the background: Windows may check the program first, and the game must not wait for that.</summary>
        internal void Start(bool english)
        {
            Stop();
            _problem = null;
            _wanted = true;
            ThreadPool.QueueUserWorkItem(_ => Launch(english ? "en" : "zh"));
        }

        private void Launch(string language)
        {
            lock (_gate)
            {
                if (!_wanted || _process != null) return;
                try
                {
                    _process = Process.Start(new ProcessStartInfo(_python, "-B -X utf8 -m agent.background \"" + _settings + "\" " + language)
                    {
                        WorkingDirectory = _folder,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardInput = true,
                    });
                }
                catch (Exception ex) { _problem = ex.Message; }
            }
        }

        internal void Stop()
        {
            lock (_gate)
            {
                _wanted = false;
                if (_process == null) return;
                try { _process.StandardInput.Close(); } catch { }
                _process.Dispose();
                _process = null;
            }
        }
    }
}
