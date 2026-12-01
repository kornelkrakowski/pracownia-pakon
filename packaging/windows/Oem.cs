using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using Microsoft.Win32;

internal static class Oem
{
    const string Com = "F-X35 COM SERVER";
    const string Classes = @"SOFTWARE\Classes";
    const string AppPaths = @"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\";
    static readonly string[] Engines = { "TLA", "TLB", "TLC", "TLX" };
    static readonly string[,] Servers = {
        { @"FirmwareLoader\FirmwareLoaderCom.dll", "{443AC297-597D-4E5A-95FD-B81B4F043D1E}", "FirmwareLoaderCom.FWLoaderMain", "FirmwareLoaderCom.FWLoaderMain.1" },
        { Com + @"\TLA.dll", "{8DDDFE2E-EF6D-46A6-821B-4D3EE6380B3B}", "TLA.TLAMain", "TLA.TLAMain.1" },
        { Com + @"\TLB.dll", "{52B5538B-7926-40AD-9DBE-810228E147AD}", "TLB.TLAMain", "TLB.TLAMain.1" },
        { Com + @"\TLC.dll", "{6449DE65-60A9-4A45-A3A1-337F5E6B41E0}", "TLC.TLAMain", "TLC.TLAMain.1" },
        { Com + @"\tlx.dll", "{EA82986B-E47C-4C0F-97EA-FB50ED216D2E}", "Tlx.iTLXMain", "Tlx.TLXMain.1" }
    };

    static string Read(RegistryKey root, string key, string name)
    {
        using (RegistryKey k = root.OpenSubKey(key))
            return k == null ? null : Convert.ToString(k.GetValue(name, null));
    }
    static string ClassServer(RegistryKey machine, string clsid)
    {
        return Read(machine, Classes + @"\CLSID\" + clsid + @"\InprocServer32", "");
    }
    static bool Complete(RegistryKey machine, string root)
    {
        if (!File.Exists(Path.Combine(root, Com, "TLXClientDemo.exe"))
            || !File.Exists(Path.Combine(root, Com, "PakonIMAu.dll"))
            || !File.Exists(Path.Combine(root, "PTS", "Interop.TLXLib.dll"))) return false;
        for (int i = 0; i < Servers.GetLength(0); i++)
        {
            string server = ClassServer(machine, Servers[i,1]);
            if (String.IsNullOrEmpty(server) || !File.Exists(server)
                || !String.Equals(Path.GetFullPath(server), Path.GetFullPath(Path.Combine(root, Servers[i,0])), StringComparison.OrdinalIgnoreCase)) return false;
        }
        foreach (string engine in Engines)
            if (String.IsNullOrEmpty(Read(machine, @"SOFTWARE\Pakon\" + engine, "ProgramPath"))) return false;
        return String.Equals(Read(machine, Classes + @"\Tlx.iTLXMain\CLSID", ""), Servers[4,1], StringComparison.OrdinalIgnoreCase);
    }
    static void SetMissing(RegistryKey root, string key, string name, string value)
    {
        using (RegistryKey entry = root.CreateSubKey(key))
            if (entry.GetValue(name) == null)
                entry.SetValue(name, value, RegistryValueKind.String);
    }

    internal static void InstallClassDefaults(RegistryKey classes, string registryFile)
    {
        foreach (string line in File.ReadAllLines(registryFile, Encoding.UTF8))
        {
            string[] fields = line.Split('\t');
            if (fields.Length != 3 || !(fields[0].StartsWith(@"Interface\{", StringComparison.Ordinal)
                || fields[0].StartsWith(@"CLSID\{", StringComparison.Ordinal)
                || fields[0].StartsWith(@"AppID\", StringComparison.Ordinal)
                || fields[0].StartsWith("Tlx.iTLXMain.1", StringComparison.Ordinal)))
                throw new InvalidDataException(Lang.T("comEntry"));
            if (fields[1] == "*")
            {
                using (classes.CreateSubKey(fields[0])) { }
            }
            else SetMissing(classes, fields[0], fields[1], fields[2]);
        }
    }

    static void CheckAncestors(string path)
    {
        string p = Path.GetFullPath(path);
        while (!String.IsNullOrEmpty(p))
        {
            if ((Directory.Exists(p) || File.Exists(p)) && (File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                throw new IOException(Lang.T("linkPath", p));
            p = Path.GetDirectoryName(p);
        }
    }
    static string Under(string root, string relative)
    {
        if (String.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.IndexOf(':') >= 0)
            throw new InvalidDataException(Lang.T("modulePath"));
        string result = Path.GetFullPath(Path.Combine(root, relative));
        string prefix = Path.GetFullPath(root).TrimEnd('\\') + "\\";
        if (!result.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException(Lang.T("outside"));
        return result;
    }
    static string Digest(string path)
    {
        using (SHA256 h = SHA256.Create())
        using (Stream f = File.OpenRead(path)) return BitConverter.ToString(h.ComputeHash(f)).Replace("-", "");
    }
    internal static List<string> VerifyMedia(string media)
    {
        string oem = Path.Combine(media, "oem");
        string[] lines = File.ReadAllLines(Path.Combine(oem, "oem-files.sha256"), Encoding.UTF8);
        var names = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string line in lines)
        {
            if (line.Length < 68 || line.Substring(64, 2) != "  ") throw new InvalidDataException(Lang.T("badTlxList"));
            string name = line.Substring(66).Replace('/', '\\');
            string f = Under(oem, name);
            if (!seen.Add(name) || !String.Equals(Digest(f), line.Substring(0, 64), StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException(Lang.T("wrongTlx", name));
            names.Add(name);
        }
        foreach (string name in new string[] { "License.rtf", "com-defaults.tsv", Com + @"\TLXClientDemo.exe", Com + @"\tlx.dll",
            Com + @"\TLA.dll", Com + @"\TLB.dll", Com + @"\TLC.dll", Com + @"\PakonIMAu.dll", Com + @"\DMLDICELib.dll",
            Com + @"\Config\Firmware\FirmwareLoader.exe", Com + @"\anselinstalldir\minilab.reg", Com + @"\kodakcms.dll",
            Com + @"\xerces-c_2_2_0.dll", Com + @"\ekjpegi.dll", Com + @"\mfc71u.dll", Com + @"\msvcr71.dll",
            @"PTS\Interop.TLXLib.dll", @"PTS\PTS.exe", @"PTS\PTS-x86.exe", @"FirmwareLoader\FirmwareLoaderCom.dll" })
            if (!seen.Contains(name)) throw new InvalidDataException(Lang.T("missingOem", name));
        return names;
    }
    static void CopyMissing(string from, string to)
    {
        CheckAncestors(to);
        if (File.Exists(to)) return;
        Directory.CreateDirectory(Path.GetDirectoryName(to));
        string tmp = to + ".pakon-" + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.Copy(from, tmp, false);
            try { File.Move(tmp, to); }
            catch (IOException) { if (!File.Exists(to)) throw; }
        }
        finally { if (File.Exists(tmp)) File.Delete(tmp); }
    }

    static void GrantOperators(string folder)
    {
        CheckAncestors(folder);
        Directory.CreateDirectory(folder);
        DirectorySecurity acl = Directory.GetAccessControl(folder);
        var users = new SecurityIdentifier(WellKnownSidType.BuiltinUsersSid, null);
        acl.AddAccessRule(new FileSystemAccessRule(users, FileSystemRights.Modify,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        Directory.SetAccessControl(folder, acl);
    }

    static bool BufferVirgin(RegistryKey machine)
    {
        foreach (string engine in new string[] {"TLA","TLB","TLC"})
            foreach (string suffix in new string[] {"", @"\Scan"})
                using (RegistryKey k = machine.OpenSubKey(@"SOFTWARE\Pakon\" + engine + suffix))
                    if (k != null && (k.GetValue("HiResPath") != null || k.GetValue("HiResMegabytesTotal") != null || k.GetValue("HiResMegabytesRoll") != null))
                        return false;
        return true;
    }
    static DriveInfo ChooseBuffer()
    {
        DriveInfo chosen = null;
        long room = 0;
        foreach (DriveInfo drive in DriveInfo.GetDrives())
        {
            try
            {
                string dir = Path.Combine(drive.RootDirectory.FullName, "Buffers");
                if (!drive.IsReady || drive.DriveType != DriveType.Fixed || !String.Equals(drive.DriveFormat, "NTFS", StringComparison.OrdinalIgnoreCase)
                    || drive.AvailableFreeSpace < 6L * 1024 * 1024 * 1024 || File.Exists(dir)) continue;
                // Do not change permissions of another application's directory.
                if (Directory.Exists(dir))
                {
                    if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0) continue;
                    using (var items = Directory.EnumerateFileSystemEntries(dir).GetEnumerator()) if (items.MoveNext()) continue;
                }
                if (drive.AvailableFreeSpace > room) { chosen = drive; room = drive.AvailableFreeSpace; }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        if (chosen == null) throw new IOException(Lang.T("needVolume"));
        return chosen;
    }
    internal static void SetBufferValues(RegistryKey key, string drive, int total, int roll)
    {
        if (drive == null || drive.Length != 2 || !Char.IsLetter(drive[0]) || drive[1] != ':' || roll < 1000 || total < 2L * roll)
            throw new ArgumentException(Lang.T("badBuffer"));
        key.SetValue("HiResMegabytesTotal", total, RegistryValueKind.DWord);
        key.SetValue("HiResMegabytesRoll", roll, RegistryValueKind.DWord);
        key.Flush();
        if (!Object.Equals(key.GetValue("HiResMegabytesTotal"), total) || !Object.Equals(key.GetValue("HiResMegabytesRoll"), roll))
            throw new IOException(Lang.T("bufferSize"));
        // Zero MB is the historical raw-volume mode. Publish the drive letter only after confirming file mode.
        key.SetValue("HiResPath", drive, RegistryValueKind.String);
        key.Flush();
        if (!Object.Equals(key.GetValue("HiResPath"), drive)) throw new IOException(Lang.T("bufferDrive"));
    }
    static void NewBuffer(RegistryKey machine, DriveInfo drive, Action<string> log)
    {
        string scratch = Path.Combine(drive.RootDirectory.FullName, "Buffers");
        if (Directory.Exists(scratch))
        {
            using (var items = Directory.EnumerateFileSystemEntries(scratch).GetEnumerator())
                if (items.MoveNext()) throw new IOException(Lang.T("bufferUsed", scratch));
        }
        GrantOperators(scratch);
        int total = drive.AvailableFreeSpace >= 12L * 1024 * 1024 * 1024 ? 9600 : 4800;
        string letter = drive.Name.Substring(0, 2);
        foreach (string engine in new string[] {"TLA","TLB","TLC"})
            foreach (string suffix in new string[] {"", @"\Scan"})
                using (RegistryKey k = machine.CreateSubKey(@"SOFTWARE\Pakon\" + engine + suffix))
                    SetBufferValues(k, letter, total, 2400);
        log(Lang.T("bufferReady", scratch, total));
    }

    static void RegisterDll(string dll, string com)
    {
        string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "SysWOW64", "regsvr32.exe");
        var psi = new ProcessStartInfo(path, "/s \"" + dll + "\"");
        psi.WorkingDirectory = Path.GetDirectoryName(dll);
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.EnvironmentVariables["PATH"] = com + ";" + Path.GetDirectoryName(dll) + ";" + Path.GetDirectoryName(path)
            + ";" + Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        using (Process p = Process.Start(psi))
        {
            p.WaitForExit();
            if (p.ExitCode != 0)
                throw new IOException(Lang.T("comRegFail", dll, p.ExitCode));
        }
    }
    static void AppPath(RegistryKey machine, string name, string executable, string search)
    {
        SetMissing(machine, AppPaths + name, "", executable);
        SetMissing(machine, AppPaths + name, "Path", search);
    }
    internal static void InstallMachineDefaults(RegistryKey machine, string dest)
    {
        string com = Path.Combine(dest, Com), pts = Path.Combine(dest, "PTS");
        foreach (string engine in Engines) SetMissing(machine, @"SOFTWARE\Pakon\" + engine, "ProgramPath", com);
        SetMissing(machine, @"SOFTWARE\Pakon\TLA\Scan\Test", "LampWarmUpSlope", "-.22");
        AppPath(machine, "TLXClientDemo.exe", Path.Combine(com, "TLXClientDemo.exe"), com + ";" + dest);
        AppPath(machine, "PTS.exe", Path.Combine(pts, "PTS-x86.exe"), pts + ";" + com);
    }
    static void Shortcut(string name, string exe, string working)
    {
        string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), "Pakon");
        string link = Path.Combine(folder, name + ".lnk");
        CheckAncestors(link);
        if (File.Exists(link)) return;
        Directory.CreateDirectory(folder);
        object shell = null, shortcut = null;
        string temporary = Path.Combine(folder, "." + name + "-" + Guid.NewGuid().ToString("N") + ".lnk");
        try
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell", true);
            shell = Activator.CreateInstance(t);
            shortcut = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] {temporary});
            Type s = shortcut.GetType();
            s.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] {exe});
            s.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] {working});
            s.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
            File.Move(temporary,link);
        }
        finally
        {
            if (shortcut != null) Marshal.FinalReleaseComObject(shortcut);
            if (shell != null) Marshal.FinalReleaseComObject(shell);
            if (File.Exists(temporary)) File.Delete(temporary);
        }
    }

    internal static void Install(string media, Action<string> log)
    {
        List<string> entries = VerifyMedia(media);
        string src = Path.Combine(media, "oem");
        using (RegistryKey machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry32))
        {
            string dest = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Pakon");
            string registered = ClassServer(machine, Servers[4,1]);
            if (!String.IsNullOrWhiteSpace(registered) && File.Exists(registered))
            {
                string existing = Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(registered)));
                if (Complete(machine, existing))
                {
                    log(Lang.T("keepTlx", existing));
                    using (RegistryKey classes = machine.CreateSubKey(Classes))
                        InstallClassDefaults(classes, Path.Combine(src, "com-defaults.tsv"));
                    string oldCom = Path.Combine(existing, Com), oldPts = Path.Combine(existing, "PTS");
                    Shortcut("TLXClientDemo", Path.Combine(oldCom, "TLXClientDemo.exe"), oldCom);
                    if (File.Exists(Path.Combine(oldPts, "PTS-x86.exe")))
                        Shortcut("Pakon PTS", Path.Combine(oldPts, "PTS-x86.exe"), oldPts);
                    return;
                }
                if (!String.Equals(existing, dest, StringComparison.OrdinalIgnoreCase))
                    throw new IOException(Lang.T("partialTlx", existing));
            }
            bool virgin = BufferVirgin(machine);
            DriveInfo buffer = virgin ? ChooseBuffer() : null;
            foreach (string file in entries) CopyMissing(Under(src, file), Under(dest, file));
            string com = Path.Combine(dest, Com);
            GrantOperators(Path.Combine(com, "Logs"));
            GrantOperators(Path.Combine(com, "anselinstalldir", "anselCacheDir"));
            if (virgin) NewBuffer(machine, buffer, log);
            else log(Lang.T("keepBuffer"));
            InstallMachineDefaults(machine, dest);
            for (int i = 0; i < Servers.GetLength(0); i++) RegisterDll(Path.Combine(dest, Servers[i,0]),com);
            using (RegistryKey classes = machine.CreateSubKey(Classes))
            {
                InstallClassDefaults(classes, Path.Combine(src, "com-defaults.tsv"));
                for (int i = 0; i < Servers.GetLength(0); i++)
                {
                    SetMissing(classes, Servers[i,2] + @"\CLSID", "", Servers[i,1]);
                    SetMissing(classes, Servers[i,3] + @"\CLSID", "", Servers[i,1]);
                    SetMissing(classes, Servers[i,2] + @"\CurVer", "", Servers[i,3]);
                }
            }
            if (!Complete(machine, dest)) throw new IOException(Lang.T("comVerify"));
            string pts = Path.Combine(dest, "PTS"), demoExe = Path.Combine(com, "TLXClientDemo.exe");
            Shortcut("TLXClientDemo",demoExe,com);
            Shortcut("Pakon PTS",Path.Combine(pts,"PTS-x86.exe"),pts);
            log(Lang.T("oemDone"));
        }
    }
}

