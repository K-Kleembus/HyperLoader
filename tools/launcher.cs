// HyperLoader.exe - tiny launcher compiled with the C# compiler that ships with Windows.
// Starts the portable python (System\runtime\pythonw.exe) with System\app\main.py and passes all arguments
// (URLs, dropped files) through. No console window.
// While an update is being installed (System\updating.lock exists), it waits with a small
// "finishing the update" window instead of starting a half-copied app.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("HyperLoader")]
[assembly: System.Reflection.AssemblyProduct("HyperLoader")]
[assembly: System.Reflection.AssemblyDescription("HyperLoader launcher")]
[assembly: System.Reflection.AssemblyVersion("1.2.0.0")]

static class Launcher
{
    static string Quote(string a)
    {
        if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return a;
        var sb = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in a)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { sb.Append('\\', slashes * 2 + 1); sb.Append('"'); slashes = 0; continue; }
            sb.Append('\\', slashes); slashes = 0; sb.Append(c);
        }
        sb.Append('\\', slashes * 2);
        return sb.Append('"').ToString();
    }

    // true while the lock exists and is fresh (a crashed update must not block the app forever)
    static bool Updating(string lockFile)
    {
        try
        {
            return File.Exists(lockFile) && (DateTime.Now - File.GetLastWriteTime(lockFile)).TotalMinutes < 5;
        }
        catch { return false; }
    }

    // false: the window was closed by hand while the update still runs -> don't start
    static bool WaitForUpdate(string lockFile)
    {
        if (!Updating(lockFile)) return true;
        var form = new Form();
        form.Text = "HyperLoader";
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.MaximizeBox = false;
        form.MinimizeBox = false;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.ClientSize = new System.Drawing.Size(320, 84);
        var text = new Label();
        text.Text = "Finishing the update ...";
        text.SetBounds(16, 16, 288, 22);
        var bar = new ProgressBar();
        bar.Style = ProgressBarStyle.Marquee;
        bar.SetBounds(16, 46, 288, 16);
        form.Controls.Add(text);
        form.Controls.Add(bar);
        var timer = new System.Windows.Forms.Timer();
        timer.Interval = 250;
        timer.Tick += (s, e) => { if (!Updating(lockFile)) form.Close(); };
        timer.Start();
        Application.Run(form);
        timer.Stop();
        if (Updating(lockFile)) return false;
        Thread.Sleep(500);  // let the update script finish its last file operations
        return true;
    }

    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        if (!WaitForUpdate(Path.Combine(root, @"System\updating.lock"))) return 0;
        string py = Path.Combine(root, @"System\runtime\pythonw.exe");
        string main = Path.Combine(root, @"System\app\main.py");
        if (!File.Exists(py) || !File.Exists(main))
        {
            MessageBox.Show("HyperLoader is incomplete.\n\nPlease extract the whole ZIP file.", "HyperLoader",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        var cmd = new StringBuilder("-E -s ").Append(Quote(main));
        foreach (string a in args) cmd.Append(' ').Append(Quote(a));
        var psi = new ProcessStartInfo(py, cmd.ToString());
        psi.UseShellExecute = false;
        psi.WorkingDirectory = root;
        psi.EnvironmentVariables["HYPERLOADER_HOME"] = root;
        try { Process.Start(psi); }
        catch (Exception e)
        {
            MessageBox.Show("HyperLoader could not be started:\n" + e.Message, "HyperLoader",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        return 0;
    }
}
