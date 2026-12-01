// HyperLoader.exe - tiny launcher compiled with the C# compiler that ships with Windows.
// Starts the portable python (runtime\pythonw.exe) with app\main.py and passes all arguments
// (URLs, dropped files) through. No console window.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("HyperLoader")]
[assembly: System.Reflection.AssemblyProduct("HyperLoader")]
[assembly: System.Reflection.AssemblyDescription("HyperLoader launcher")]
[assembly: System.Reflection.AssemblyVersion("1.1.1.0")]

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

    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string py = Path.Combine(root, @"runtime\pythonw.exe");
        string main = Path.Combine(root, @"app\main.py");
        if (!File.Exists(py) || !File.Exists(main))
        {
            MessageBox.Show("HyperLoader is incomplete.\n\nPlease extract the whole ZIP file " +
                            "(don't start it directly from inside the ZIP).", "HyperLoader",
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
