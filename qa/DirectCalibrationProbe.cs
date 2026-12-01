// Compile with the production worker and /main:CalibrationCacheProbe.
// No scanner object is created. HKCU is redirected only inside this QA process.
using System;
using System.Reflection;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using TLXLib;

internal static class CalibrationCacheProbe
{
    [DllImport("advapi32")] private static extern int RegOverridePredefKey(IntPtr key, IntPtr target);

    private static PrivateConfig Attach(RegistryKey machine, int model, int serial)
    {
        var config = (PrivateConfig)Activator.CreateInstance(typeof(PrivateConfig), true);
        typeof(PrivateConfig).GetField("root", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(config, machine);
        config.AttachCalibration(model, serial);
        return config;
    }

    private static void Require(bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException(detail);
    }

    private static int Main()
    {
        try { return Run(); } catch (Exception ex) { Console.Error.WriteLine(ex.ToString()); return 1; }
    }

    private static int Run()
    {
        string qa = @"Software\PakonStudio\QA-" + Guid.NewGuid().ToString("N");
        IntPtr hkcu = new IntPtr(unchecked((int)0x80000001));
        using (var isolated = Registry.CurrentUser.CreateSubKey(qa))
        {
            Require(RegOverridePredefKey(hkcu, isolated.Handle.DangerousGetHandle()) == 0, "redirect");
            try
            {
                const int serial = 200923;
                int model = (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235;
                const string vendor = @"SOFTWARE\Pakon\TLA";
                using (var machine = isolated.CreateSubKey("Machine"))
                using (var scan = machine.CreateSubKey(vendor + @"\Scan"))
                using (var colors = machine.CreateSubKey(vendor + @"\ColorKodak"))
                using (var steps = scan.CreateSubKey(@"DpiBase8_35\ColNeg"))
                {
                    scan.SetValue("ScannerSerialNumber", serial);
                    scan.SetValue("HiResPath", "Z:");
                    colors.SetValue("NegMatrix0", 140);
                    steps.SetValue("Offset", 7);
                    Attach(machine, model, serial).SaveCalibration();
                    using (var cache = Registry.CurrentUser.OpenSubKey(@"Software\PakonStudio\Calibration\TLA\" + model + "-" + serial + @"\Scan"))
                        Require(cache != null && cache.GetValue("HiResPath") == null, "buffer path leaked into cache");
                    colors.SetValue("NegMatrix0", 204);
                    steps.DeleteValue("Offset");
                    Attach(machine, model, serial);
                    Require((int)colors.GetValue("NegMatrix0") == 204, "overrode OEM value");
                    Require((int)steps.GetValue("Offset") == 7, "missing value not restored");
                    steps.DeleteValue("Offset");
                    Attach(machine, model, serial + 1);
                    Require(steps.GetValue("Offset") == null, "other unit restored");
                    scan.DeleteValue("ScannerSerialNumber");
                    Attach(machine, model, serial);
                    Require(steps.GetValue("Offset") == null, "unverified serial restored");
                }
            }
            finally
            {
                if (RegOverridePredefKey(hkcu, IntPtr.Zero) != 0) Environment.FailFast("QA HKCU restoration failed.");
            }
        }
        Registry.CurrentUser.DeleteSubKeyTree(qa);
        Console.WriteLine("OK: OEM precedence, local missing-value recovery, verified serial, no buffer settings.");
        return 0;
    }
}
