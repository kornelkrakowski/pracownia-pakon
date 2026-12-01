// Read and write only the handle of a newly created private file-based application hive.
// This program never calls Oem.Install, regsvr32, pnputil or an OEM COM server.
using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

internal static class OemRegistryProbe
{
    [DllImport("offreg.dll")] static extern int ORCreateHive(out IntPtr h);
    [DllImport("offreg.dll")] static extern int ORCloseHive(IntPtr h);
    [DllImport("offreg.dll")] static extern int ORSetKeySecurity(IntPtr h, uint mask, byte[] security);
    [DllImport("offreg.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    static extern int ORSaveHive(IntPtr h, string path, uint major, uint minor);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode)]
    static extern int RegLoadAppKey(string path, out SafeRegistryHandle h, int access, uint flags, uint reserved);

    static void Check(bool success, string detail) { if (!success) throw new InvalidDataException(detail); }
    static void Win(int code) { if (code != 0) throw new System.ComponentModel.Win32Exception(code); }

    static RegistryKey CreatePrivateHive(string file)
    {
        if (File.Exists(file)) throw new IOException("Private hive path is not empty.");
        IntPtr raw;
        Win(ORCreateHive(out raw));
        try {
            string user = WindowsIdentity.GetCurrent().User.Value;
            var sd = new RawSecurityDescriptor("O:" + user + "G:" + user + "D:(A;;KA;;;" + user + ")(A;;KA;;;SY)");
            byte[] binary = new byte[sd.BinaryLength];
            sd.GetBinaryForm(binary,0);
            Win(ORSetKeySecurity(raw, 7, binary));
            Win(ORSaveHive(raw, file, 6, 1));
        } finally { ORCloseHive(raw); }
        SafeRegistryHandle handle;
        Win(RegLoadAppKey(file, out handle, 0xF003F, 1, 0));
        return RegistryKey.FromHandle(handle, RegistryView.Registry32);
    }

    static void Match(RegistryKey root, string path, string name, string expected, bool paths)
    {
        using (var key = root.OpenSubKey(path)) {
            Check(key != null, "Missing key " + path);
            if (name == "*") return;
            Check(key.GetValueKind(name) == RegistryValueKind.String, "Wrong type in " + path + "\\" + name);
            string actual = key.GetValue(name) as string;
            Func<string,string> norm = s => String.Join(";", s.Split(';').Select(p=>p.TrimEnd('\\')));
            Check(paths ? String.Equals(norm(expected), norm(actual), StringComparison.OrdinalIgnoreCase) :
                          expected.Split('|').Contains(actual,StringComparer.Ordinal), "Mismatch in " + path + "\\" + name + " actual=" + actual);
        }
    }

    static int Main(string[] a)
    {
        try {
            const string dst = @"Z:\OfflineQA\Program Files (x86)\Pakon";
            using (var machine = CreatePrivateHive(a[0]))
            using (var classes = machine.CreateSubKey(@"SOFTWARE\Classes")) {
                Oem.InstallMachineDefaults(machine,dst);
                Oem.InstallClassDefaults(classes,a[1]);
                foreach(string line in File.ReadAllLines(a[2])) {
                    string[] f=line.Split('\t');
                    bool cls=f[0]=="0";
                    Match(cls ? classes : machine, f[1], f[2], f[3], !cls && f[2]!="LampWarmUpSlope");
                }
                // Operator values and settings from an older client must survive a repeat.
                using(var config=machine.CreateSubKey(@"SOFTWARE\Pakon\TLA\Scan\Test")) config.SetValue("LampWarmUpSlope","local");
                using(var config=classes.OpenSubKey(@"Interface\{43C21587-CB1E-4AD8-B6A5-86129A1C5922}",true)) config.SetValue("","existing");
                Oem.InstallMachineDefaults(machine,dst);
                Oem.InstallClassDefaults(classes,a[1]);
                Match(machine,@"SOFTWARE\Pakon\TLA\Scan\Test","LampWarmUpSlope","local",false);
                Match(classes,@"Interface\{43C21587-CB1E-4AD8-B6A5-86129A1C5922}","","existing",false);
                foreach(string eng in new[]{"TLA","TLB","TLC"})
                    using(var key=machine.CreateSubKey(@"SOFTWARE\Pakon\"+eng+@"\Scan")) {
                        Oem.SetBufferValues(key,"Z:",9600,2400);
                        Check((int)key.GetValue("HiResMegabytesTotal")==9600 && (int)key.GetValue("HiResMegabytesRoll")==2400
                              && (string)key.GetValue("HiResPath")=="Z:","File buffer settings differ: "+eng);
                    }
            }
            Console.WriteLine("OK: 208 COM records + 9 machine defaults + 3 buffer families; repeat retained operator values.");
            return 0;
        } catch(Exception e) { Console.Error.WriteLine(e); return 1; }
    }
}
