using System;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

// The original PTS is AnyCPU CLR 1.1 and calls 32-bit COM. Keep its file intact.
internal static class PtsHost
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            if (IntPtr.Size != 4) throw new InvalidOperationException("PTS wymaga procesu 32-bitowego.");
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            Environment.CurrentDirectory = folder;
            string file = Path.Combine(folder, "PTS.exe");
            if (args.Length == 1 && args[0] == "--check")
            {
                Assembly a = Assembly.LoadFrom(file);
                if (a.EntryPoint == null || !a.ImageRuntimeVersion.StartsWith("v1.1")) return 2;
                foreach (string dep in new string[] { "Interop.TLXLib.dll", "Interop.LLCLib.dll", "Calibration.dll" })
                    Assembly.LoadFrom(Path.Combine(folder, dep));
                return 0;
            }
            return AppDomain.CurrentDomain.ExecuteAssembly(file, args);
        }
        catch (Exception ex)
        {
            if (args.Length == 1 && args[0] == "--check") { Console.Error.WriteLine(ex); return 3; }
            MessageBox.Show(ex.GetBaseException().Message, "Pakon PTS", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}

