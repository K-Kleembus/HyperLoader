// HyperLoaderSetup.exe - small web installer, compiled with the C# compiler that ships with Windows (C# 5).
// Downloads the latest release zip from GitHub and installs it for the current user (no admin rights):
//   %LOCALAPPDATA%\Programs\HyperLoader  +  Start menu entry  +  optional desktop shortcut  +  entry in
//   Settings > Apps (uninstall). Running it again updates in place; settings, AI engines and models stay.
// "HyperLoaderSetup.exe /uninstall [folder] [/confirmed] [/quiet]" removes it again (the copy in System\Uninstall.exe
// is registered for that; every release also ships one in System\app, used by the app's own Uninstall button).
// Only HyperLoader's own entries are deleted: other files in the folder and Output\ stay.
// The setup always fetches the newest version, so this file only changes when this source changes.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("HyperLoader Setup")]
[assembly: AssemblyProduct("HyperLoader")]
[assembly: AssemblyDescription("Installs HyperLoader for the current user")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Setup
{
    public const string Repo = "K-Kleembus/HyperLoader";
    public const string Name = "HyperLoader";
    public const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\HyperLoader";
    // the app's own folders that an update or reinstall never touches
    public static readonly string[] Personal = { "data", "engines", "models" };
    public static readonly string[] Code = { "runtime", "app", "bin" };

    [STAThread]
    static int Main(string[] args)
    {
        try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | (SecurityProtocolType)12288; }
        catch (NotSupportedException) { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int i = Array.FindIndex(args, a => a.Equals("/uninstall", StringComparison.OrdinalIgnoreCase));
        if (i >= 0)
        {
            string dir = i + 1 < args.Length && !args[i + 1].StartsWith("/") ? args[i + 1] : null;
            bool confirmed = Array.Exists(args, a => a.Equals("/confirmed", StringComparison.OrdinalIgnoreCase));
            bool quiet = Array.Exists(args, a => a.Equals("/quiet", StringComparison.OrdinalIgnoreCase));
            return Uninstaller.Run(dir, confirmed, quiet);
        }
        Application.Run(new SetupForm());
        return 0;
    }

    public static string DefaultDir()
    {
        string known = Registry.GetValue(@"HKEY_CURRENT_USER\" + UninstallKey, "InstallLocation", null) as string;
        if (!string.IsNullOrEmpty(known)) return known;
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\HyperLoader");
    }

    public static string StartMenuLink()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Name + ".lnk");
    }

    public static string DesktopLink()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Name + ".lnk");
    }

    // true if a HyperLoader from this folder is running (its python lives in System\runtime)
    public static bool IsRunning(string dir)
    {
        string runtime = Path.Combine(dir, @"System\runtime\").ToLowerInvariant();
        foreach (string exe in new[] { "pythonw", "python" })
        {
            foreach (Process p in Process.GetProcessesByName(exe))
            {
                try { if (p.MainModule.FileName.ToLowerInvariant().StartsWith(runtime)) return true; }
                catch (Exception) { }
            }
        }
        return false;
    }

    public static void CreateShortcut(string link, string target, string workDir)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        object sc = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { link });
        Type t = sc.GetType();
        t.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
        t.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workDir });
        t.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { target + ",0" });
        t.InvokeMember("Description", BindingFlags.SetProperty, null, sc, new object[] { "Download videos, music and more" });
        t.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
    }

    // only our own shortcuts are touched: a "HyperLoader.lnk" may also point to a portable copy elsewhere
    public static bool LinkPointsInto(string link, string dir)
    {
        if (!File.Exists(link)) return false;
        try
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            object shell = Activator.CreateInstance(shellType);
            object sc = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { link });
            string target = (string)sc.GetType().InvokeMember("TargetPath", BindingFlags.GetProperty, null, sc, null);
            return Path.GetFullPath(target).StartsWith(Path.GetFullPath(dir).TrimEnd('\\') + "\\",StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception) { return false; }
    }

    // the logo as PNG (System.Drawing can't read the PNG-compressed sizes of the .ico)
    public static Image Logo()
    {
        Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("HyperLoader.png");
        return s == null ? SystemIcons.Application.ToBitmap() : Image.FromStream(s);
    }

    public static Icon AppIcon(int size)
    {
        Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("HyperLoader.ico");
        if (s == null) return SystemIcons.Application;
        using (s) return new Icon(s, size, size);
    }
}

// ============================================================================================ download
// Every real release (tag vX.Y.Z) carries HyperLoader.zip and HyperLoader.zip.sha256 under these fixed names.
// "releases/latest/download/<file>" redirects to "releases/download/vX.Y.Z/<file>" - that one hop tells the
// version without the GitHub API (which allows only 60 requests per hour). Pre-releases (like the "installer"
// release this setup lives in) are never "latest".
class Release
{
    public const string ZipName = "HyperLoader.zip";
    public string Version, ZipUrl, Sha256;

    public static Release Latest()
    {
        var req = (HttpWebRequest)WebRequest.Create("https://github.com/" + Setup.Repo + "/releases/latest/download/" + ZipName);
        req.UserAgent = "HyperLoaderSetup";
        req.AllowAutoRedirect = false;
        req.Method = "HEAD";
        req.KeepAlive = false;
        req.Timeout = 20000;
        string loc;
        try
        {
            using (var resp = (HttpWebResponse)req.GetResponse())
                loc = resp.Headers["Location"] ?? "";
        }
        catch (WebException e)
        {
            var r = e.Response as HttpWebResponse;
            bool missing = r != null && r.StatusCode == HttpStatusCode.NotFound;
            if (r != null) r.Close();
            if (missing) throw new Exception("No HyperLoader download found on GitHub. Please try again later.");
            throw;
        }
        Match m = Regex.Match(loc, "/releases/download/v?([^/]+)/");
        if (!m.Success) throw new Exception("No HyperLoader download found on GitHub. Please try again later.");
        var rel = new Release();
        rel.Version = Uri.UnescapeDataString(m.Groups[1].Value);
        rel.ZipUrl = "https://github.com/" + Setup.Repo + "/releases/download/v" + rel.Version + "/" + ZipName;
        rel.Sha256 = ReadSha256(rel.ZipUrl + ".sha256");
        return rel;
    }

    // "<64 hex chars>  HyperLoader.zip"; null if the release has no checksum file
    static string ReadSha256(string url)
    {
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.UserAgent = "HyperLoaderSetup";
            req.Timeout = 20000;
            req.KeepAlive = false;
            using (var resp = req.GetResponse())
            using (var r = new StreamReader(resp.GetResponseStream()))
            {
                Match m = Regex.Match(r.ReadToEnd(), "\\b[0-9a-fA-F]{64}\\b");
                return m.Success ? m.Value.ToLowerInvariant() : null;
            }
        }
        catch (WebException e)
        {
            var r = e.Response as HttpWebResponse;
            bool missing = r != null && r.StatusCode == HttpStatusCode.NotFound;
            if (r != null) r.Close();  // an open error response breaks the next request to the same host
            if (missing) return null;
            throw;
        }
    }
}

// ============================================================================================ window
class SetupForm : Form
{
    TextBox pathBox;
    Button changeBtn, installBtn, cancelBtn;
    CheckBox desktopBox;
    Label status;
    ProgressBar bar;
    volatile bool cancel;
    Thread worker;
    bool done;
    string installedExe;

    public SetupForm()
    {
        Text = "HyperLoader Setup";
        Icon = Setup.AppIcon(32);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 9f);
        AutoScaleMode = AutoScaleMode.Font;
        ClientSize = new Size(520, 292);
        BackColor = Color.White;

        var header = new Panel { Bounds = new Rectangle(0, 0, 520, 78), BackColor = Color.FromArgb(0x1B, 0x1C, 0x21) };
        var logo = new PictureBox { Bounds = new Rectangle(22, 15, 48, 48), SizeMode = PictureBoxSizeMode.Zoom };
        logo.Image = Setup.Logo();
        var title = new Label { Text = "HyperLoader", ForeColor = Color.White, BackColor = Color.Transparent, AutoSize = true,
                                Font = new Font("Segoe UI Semibold", 15f), Location = new Point(82, 13) };
        var sub = new Label { Text = "Download videos, music and more", ForeColor = Color.FromArgb(170, 172, 185),
                              BackColor = Color.Transparent, AutoSize = true, Location = new Point(85, 46) };
        header.Controls.AddRange(new Control[] { logo, title, sub });

        var where = new Label { Text = "Install to", AutoSize = true, Location = new Point(22, 98) };
        pathBox = new TextBox { Bounds = new Rectangle(22, 119, 380, 25), Text = Setup.DefaultDir() };
        changeBtn = new Button { Text = "Change…", Bounds = new Rectangle(410, 118, 88, 27) };
        changeBtn.Click += (s, e) => PickFolder();
        desktopBox = new CheckBox { Text = "Create a desktop shortcut", AutoSize = true, Location = new Point(24, 156), Checked = true };

        status = new Label { Bounds = new Rectangle(22, 192, 476, 20), ForeColor = Color.FromArgb(80, 80, 90) };
        bar = new ProgressBar { Bounds = new Rectangle(22, 214, 476, 14), Visible = false, Maximum = 1000 };

        installBtn = new Button { Text = "Install", Bounds = new Rectangle(306, 248, 96, 30) };
        cancelBtn = new Button { Text = "Cancel", Bounds = new Rectangle(410, 248, 88, 30) };
        installBtn.Click += (s, e) => OnPrimary();
        cancelBtn.Click += (s, e) => Close();
        AcceptButton = installBtn;

        Controls.AddRange(new Control[] { header, where, pathBox, changeBtn, desktopBox, status, bar, installBtn, cancelBtn });
        UpdateMode();
        pathBox.TextChanged += (s, e) => UpdateMode();
    }

    // "Update" instead of "Install" when HyperLoader is already in that folder
    void UpdateMode()
    {
        if (done || worker != null) return;
        bool exists = File.Exists(Path.Combine(pathBox.Text.Trim(), "HyperLoader.exe"));
        installBtn.Text = exists ? "Update" : "Install";
        status.ForeColor = Color.FromArgb(80, 80, 90);
        status.Text = exists ? "HyperLoader is already installed here. Your settings and downloads stay." : "";
        if (exists) desktopBox.Checked = Setup.LinkPointsInto(Setup.DesktopLink(), pathBox.Text.Trim());
    }

    void PickFolder()
    {
        using (var dlg = new FolderBrowserDialog())
        {
            dlg.Description = "Choose where HyperLoader is installed (a \"HyperLoader\" folder is created inside).";
            dlg.ShowNewFolderButton = true;
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            string p = dlg.SelectedPath;
            if (!Path.GetFileName(p.TrimEnd('\\')).Equals("HyperLoader", StringComparison.OrdinalIgnoreCase))
                p = Path.Combine(p, "HyperLoader");
            pathBox.Text = p;
        }
    }

    void OnPrimary()
    {
        if (done)
        {
            try { Process.Start(new ProcessStartInfo(installedExe) { WorkingDirectory = Path.GetDirectoryName(installedExe) }); }
            catch (Exception ex) { MessageBox.Show(this, "HyperLoader could not be started:\n" + ex.Message, Text); return; }
            Close();
            return;
        }
        string dir;
        try { dir = Path.GetFullPath(pathBox.Text.Trim()); }
        catch (Exception) { ShowError("That folder path isn't valid."); return; }
        // a typed folder with other things in it (like D:\Apps): HyperLoader gets its own folder inside, so an
        // uninstall can never touch the rest
        if (Directory.Exists(dir) && !File.Exists(Path.Combine(dir, "HyperLoader.exe"))
            && Directory.GetFileSystemEntries(dir).Length > 0
            && !Path.GetFileName(dir.TrimEnd('\\')).Equals("HyperLoader", StringComparison.OrdinalIgnoreCase))
        {
            dir = Path.Combine(dir, "HyperLoader");
            pathBox.Text = dir;
        }
        if (Setup.IsRunning(dir))
        {
            ShowError("HyperLoader is running. Close it, then click " + installBtn.Text + " again.");
            return;
        }
        cancel = false;
        pathBox.Enabled = changeBtn.Enabled = desktopBox.Enabled = installBtn.Enabled = false;
        status.ForeColor = Color.FromArgb(80, 80, 90);
        bar.Visible = true;
        bar.Style = ProgressBarStyle.Marquee;
        bool desktop = desktopBox.Checked;
        worker = new Thread(() => Work(dir, desktop)) { IsBackground = true };
        worker.Start();
    }

    void ShowError(string msg)
    {
        status.ForeColor = Color.FromArgb(200, 40, 40);
        status.Text = msg;
    }

    void Ui(Action a)
    {
        if (IsDisposed) return;
        try { BeginInvoke(a); } catch (InvalidOperationException) { }
    }

    void Progress(string text, double fraction)
    {
        Ui(() =>
        {
            status.Text = text;
            if (fraction < 0) { bar.Style = ProgressBarStyle.Marquee; return; }
            bar.Style = ProgressBarStyle.Continuous;
            bar.Value = Math.Max(0, Math.Min(bar.Maximum, (int)(fraction * bar.Maximum)));
        });
    }

    void Work(string dir, bool desktop)
    {
        string zip = null;
        try
        {
            Progress("Looking for the latest version …", -1);
            Release rel = Release.Latest();
            zip = Path.Combine(Path.GetTempPath(), "HyperLoader-" + rel.Version + "-setup.zip");
            Download(rel, zip);
            Ui(() => cancelBtn.Enabled = false);  // a half-extracted install would be broken: no cancel from here
            Install(zip, dir, rel.Version, desktop);
            installedExe = Path.Combine(dir, "HyperLoader.exe");
            Ui(() =>
            {
                done = true;
                bar.Visible = false;
                status.ForeColor = Color.FromArgb(30, 130, 60);
                status.Text = "HyperLoader " + rel.Version + " is installed. You'll find it in the Start menu.";
                installBtn.Text = "Open HyperLoader";
                installBtn.Width = 130;
                installBtn.Left = 410 - 8 - 130;
                installBtn.Enabled = true;
                cancelBtn.Text = "Close";
                cancelBtn.Enabled = true;
                installBtn.Focus();
            });
        }
        catch (Exception ex)
        {
            string msg = cancel ? "Canceled." : Friendly(ex);
            Ui(() =>
            {
                bar.Visible = false;
                ShowError(msg);
                worker = null;
                pathBox.Enabled = changeBtn.Enabled = desktopBox.Enabled = installBtn.Enabled = cancelBtn.Enabled = true;
                installBtn.Text = "Try again";
            });
        }
        finally
        {
            if (zip != null) try { File.Delete(zip); } catch (Exception) { }
        }
    }

    static string Friendly(Exception ex)
    {
        if (ex is WebException) return "Couldn't reach GitHub (" + ex.Message.TrimEnd('.') + "). Check your internet connection and try again.";
        if (ex is UnauthorizedAccessException) return "No permission to write to that folder. Choose another one.";
        if (ex is IOException && ex.Message.IndexOf("space", StringComparison.OrdinalIgnoreCase) >= 0)
            return "Not enough free disk space (about 600 MB are needed).";
        return ex.Message;
    }

    void Download(Release rel, string zip)
    {
        var req = (HttpWebRequest)WebRequest.Create(rel.ZipUrl);
        req.UserAgent = "HyperLoaderSetup";
        req.Timeout = 30000;
        req.ReadWriteTimeout = 60000;
        using (var resp = req.GetResponse())
        using (var src = resp.GetResponseStream())
        using (var dst = File.Create(zip))
        {
            long total = resp.ContentLength;
            var buf = new byte[1 << 16];
            var sha = SHA256.Create();
            long got = 0;
            var clock = Stopwatch.StartNew();
            long lastUi = -1000;
            int n;
            while ((n = src.Read(buf, 0, buf.Length)) > 0)
            {
                if (cancel) throw new OperationCanceledException();
                dst.Write(buf, 0, n);
                sha.TransformBlock(buf, 0, n, null, 0);
                got += n;
                if (clock.ElapsedMilliseconds - lastUi >= 150)
                {
                    lastUi = clock.ElapsedMilliseconds;
                    double mbs = got / 1048576.0 / Math.Max(0.5, clock.Elapsed.TotalSeconds);
                    string text = total > 0
                        ? string.Format("Downloading HyperLoader {0} · {1:0} of {2:0} MB · {3:0.0} MB/s", rel.Version, got / 1048576.0, total / 1048576.0, mbs)
                        : string.Format("Downloading HyperLoader {0} · {1:0} MB", rel.Version, got / 1048576.0);
                    Progress(text, total > 0 ? (double)got / total : -1);
                }
            }
            if (total > 0 && got != total) throw new WebException("Download incomplete");
            sha.TransformFinalBlock(buf, 0, 0);
            string hash = BitConverter.ToString(sha.Hash).Replace("-", "").ToLowerInvariant();
            if (rel.Sha256 != null && hash != rel.Sha256)
                throw new InvalidDataException("The download is damaged (checksum mismatch). Please try again.");
        }
    }

    static List<string> MoveAside(string sys)
    {
        var moved = new List<string>();
        try
        {
            foreach (string name in Setup.Code)
            {
                string d = Path.Combine(sys, name);
                if (!Directory.Exists(d)) continue;
                if (Directory.Exists(d + ".old")) Directory.Delete(d + ".old", true);  // left from an earlier try
                Directory.Move(d, d + ".old");
                moved.Add(d);
            }
        }
        catch
        {
            foreach (string d in moved) Directory.Move(d + ".old", d);
            throw;
        }
        return moved;
    }

    static void TryDelete(string d)
    {
        try { if (Directory.Exists(d)) Directory.Delete(d, true); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    void Extract(string zip, string dir)
    {
        using (ZipArchive archive = ZipFile.OpenRead(zip))
        {
            long total = 0, doneBytes = 0;
            foreach (ZipArchiveEntry e in archive.Entries) total += e.Length;
            string root = dir.TrimEnd('\\') + "\\";
            foreach (ZipArchiveEntry e in archive.Entries)
            {
                // entries look like "HyperLoader/System/app/main.py"
                string rel = e.FullName.Replace('/', '\\');
                int slash = rel.IndexOf('\\');
                rel = slash >= 0 ? rel.Substring(slash + 1) : "";
                if (rel == "" || rel.EndsWith("\\")) continue;
                if (rel.StartsWith("Output\\", StringComparison.OrdinalIgnoreCase)) continue;  // installed: Downloads\HyperLoader
                string target = Path.GetFullPath(Path.Combine(dir, rel));
                if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase)) continue;    // never write outside
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                e.ExtractToFile(target, true);
                doneBytes += e.Length;
                Progress("Installing …", total > 0 ? (double)doneBytes / total : -1);
            }
        }
    }

    void Install(string zip, string dir, string version, bool desktop)
    {
        Progress("Installing …", 0);
        Directory.CreateDirectory(dir);
        string sys = Path.Combine(dir, "System");
        // an update replaces the code folders completely (no stale files), personal folders are never touched.
        // The old folders are only moved aside (a locked file fails right here, before anything changed) and come
        // back if extracting fails halfway (yt-dlp.exe still running, disk full) - never a half-deleted install.
        List<string> moved = MoveAside(sys);
        try
        {
            Extract(zip, dir);
        }
        catch
        {
            foreach (string d in moved)
            {
                TryDelete(d);  // what was extracted so far
                Directory.Move(d + ".old", d);
            }
            throw;
        }
        foreach (string d in moved) TryDelete(d + ".old");
        // marks an installed copy: the app then saves to Downloads\HyperLoader instead of an Output folder in here
        File.WriteAllText(Path.Combine(sys, "installed"), "Installed with HyperLoaderSetup.exe\r\n");
        string uninstaller = Path.Combine(sys, "Uninstall.exe");
        string self = Assembly.GetExecutingAssembly().Location;
        if (!string.Equals(Path.GetFullPath(self), uninstaller, StringComparison.OrdinalIgnoreCase))
            File.Copy(self, uninstaller, true);

        string exe = Path.Combine(dir, "HyperLoader.exe");
        Setup.CreateShortcut(Setup.StartMenuLink(), exe, dir);
        if (desktop) Setup.CreateShortcut(Setup.DesktopLink(), exe, dir);
        else if (Setup.LinkPointsInto(Setup.DesktopLink(), dir)) File.Delete(Setup.DesktopLink());

        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Setup.UninstallKey))
        {
            k.SetValue("DisplayName", "HyperLoader");
            k.SetValue("DisplayVersion", version);
            k.SetValue("Publisher", "Kleembus");
            k.SetValue("DisplayIcon", exe + ",0");
            k.SetValue("InstallLocation", dir);
            k.SetValue("UninstallString", "\"" + uninstaller + "\" /uninstall");
            k.SetValue("URLInfoAbout", "https://github.com/" + Setup.Repo);
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            k.SetValue("EstimatedSize", (int)(FolderSize(dir) / 1024), RegistryValueKind.DWord);
        }
    }

    static long FolderSize(string dir)
    {
        long size = 0;
        try { foreach (string f in Directory.GetFiles(dir, "*", SearchOption.AllDirectories)) size += new FileInfo(f).Length; }
        catch (Exception) { }
        return size;
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (worker != null && worker.IsAlive && !done)
        {
            if (!cancelBtn.Enabled) { e.Cancel = true; return; }  // extracting: only a few seconds
            if (MessageBox.Show(this, "Cancel the installation?", Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            {
                e.Cancel = true;
                return;
            }
            cancel = true;
        }
        base.OnFormClosing(e);
    }
}

// ============================================================================================ uninstall
static class Uninstaller
{
    // what a release puts into the folder (plus what updates leave): nothing else is ever deleted
    static readonly string[] Ours = { "HyperLoader.exe", "HyperLoader.exe.old", "HyperLoader.exe.new", "README.txt",
                                      "LIESMICH.txt", "System" };

    public static int Run(string dirArg, bool confirmed, bool quiet)
    {
        string self = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
        string dir = dirArg ?? (Registry.GetValue(@"HKEY_CURRENT_USER\" + Setup.UninstallKey, "InstallLocation", null) as string);
        if (string.IsNullOrEmpty(dir) || !File.Exists(Path.Combine(dir, "HyperLoader.exe")))
        {
            // nothing (left) to remove: just clean up the entry
            RemoveEntries(dir);
            if (!quiet)
                MessageBox.Show("HyperLoader is not installed.", "HyperLoader", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 0;
        }
        dir = Path.GetFullPath(dir);
        // a program can't delete the folder it runs from: continue from a copy in the temp folder
        if (self.StartsWith(dir.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
        {
            string tmp = Path.Combine(Path.GetTempPath(), "HyperLoader-Uninstall.exe");
            File.Copy(self, tmp, true);
            Process.Start(tmp, "/uninstall \"" + dir + "\"" + (confirmed ? " /confirmed" : "") + (quiet ? " /quiet" : ""));
            return 0;
        }
        string downloads = Path.Combine(KnownDownloads(), "HyperLoader");
        string q = "Remove HyperLoader from this computer?\n\nYour downloaded files stay where they are" +
                   (Directory.Exists(downloads) ? " (" + downloads + ")." : ".");
        if (!confirmed && MessageBox.Show(q, "Uninstall HyperLoader", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            return 1;
        // started by the app's own Uninstall button: it is closing right now
        for (int n = 0; confirmed && n < 60 && Setup.IsRunning(dir); n++) Thread.Sleep(500);
        while (Setup.IsRunning(dir))
        {
            if (MessageBox.Show("HyperLoader is still running. Close it, then click Retry.", "Uninstall HyperLoader",
                                MessageBoxButtons.RetryCancel, MessageBoxIcon.Warning) != DialogResult.Retry)
                return 1;
        }
        var failed = new List<string>();
        foreach (string entry in Directory.GetFileSystemEntries(dir))
        {
            string name = Path.GetFileName(entry);
            // Output (files made with HyperLoader) and anything that isn't HyperLoader's stays
            if (!Array.Exists(Ours, o => o.Equals(name, StringComparison.OrdinalIgnoreCase))) continue;
            try
            {
                if (Directory.Exists(entry)) Directory.Delete(entry, true);
                else File.Delete(entry);
            }
            catch (Exception) { failed.Add(name); }
        }
        try { if (Directory.GetFileSystemEntries(dir).Length == 0) Directory.Delete(dir); } catch (Exception) { }
        RemoveEntries(dir);
        string output = Path.Combine(dir, "Output");
        string kept = Directory.Exists(output) ? "\n\nYour downloads stay in:\n" + output : "";
        if (quiet) return failed.Count > 0 ? 2 : 0;
        if (failed.Count > 0)
            MessageBox.Show("HyperLoader was removed, but some files are in use and stay in:\n" + dir + kept,
                            "Uninstall HyperLoader", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        else
            MessageBox.Show("HyperLoader was removed." + kept, "Uninstall HyperLoader", MessageBoxButtons.OK, MessageBoxIcon.Information);
        return 0;
    }

    static void RemoveEntries(string dir)
    {
        foreach (string link in new[] { Setup.StartMenuLink(), Setup.DesktopLink() })
            try { if (!string.IsNullOrEmpty(dir) && Setup.LinkPointsInto(link, dir)) File.Delete(link); } catch (Exception) { }
        // the entry in Settings > Apps only if it belongs to this folder (a portable copy must not remove the
        // installed one's)
        string known = Registry.GetValue(@"HKEY_CURRENT_USER\" + Setup.UninstallKey, "InstallLocation", null) as string;
        bool same = false;
        try { same = known != null && !string.IsNullOrEmpty(dir)
                     && Path.GetFullPath(known).TrimEnd('\\').Equals(Path.GetFullPath(dir).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase); }
        catch (Exception) { }
        if (known == null || same)
            try { Registry.CurrentUser.DeleteSubKeyTree(Setup.UninstallKey, false); } catch (Exception) { }
    }

    static string KnownDownloads()
    {
        object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
                                     "{374DE290-123F-4565-9164-39C4925E467B}", null);
        string p = v as string;
        if (!string.IsNullOrEmpty(p)) return Environment.ExpandEnvironmentVariables(p);
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
    }
}
