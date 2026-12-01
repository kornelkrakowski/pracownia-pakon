// Hardware-independent smoke test. Never creates a scanner instance or registers a class.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

internal static class TlxRuntimeProbe
{
    private const uint SearchUserAndSystem = 0x400 | 0x800;
    private static readonly Guid ClassFactory = new Guid("00000001-0000-0000-C000-000000000046");
    private static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;

    [DllImport("kernel32", SetLastError = true)]
    private static extern bool SetDefaultDllDirectories(uint flags);

    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr AddDllDirectory(string directory);

    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr reserved, uint flags);

    [DllImport("kernel32", CharSet = CharSet.Ansi, ExactSpelling = true, SetLastError = true)]
    private static extern IntPtr GetProcAddress(IntPtr module, string name);

    [DllImport("oleaut32", CharSet = CharSet.Unicode)]
    private static extern int LoadTypeLibEx(string path, int registrationKind, out ITypeLib library);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetClassFactory(ref Guid classId, ref Guid interfaceId, out IntPtr factory);

    private static void Require(bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException(detail);
    }

    private static IntPtr Load(string file)
    {
        IntPtr module = LoadLibraryEx(file, IntPtr.Zero, SearchUserAndSystem | 0x100);
        if (module == IntPtr.Zero)
            throw new Win32Exception(Marshal.GetLastWin32Error(), "LoadLibraryEx: " + file);
        return module;
    }

    private static void CheckFactory(string file, IntPtr module)
    {
        string moduleName = Path.GetFileName(file);
        IntPtr method = GetProcAddress(module, "DllGetClassObject");
        Require(method != IntPtr.Zero, "DllGetClassObject not found in " + moduleName);
        GetClassFactory factoryFor = (GetClassFactory)Marshal.GetDelegateForFunctionPointer(method, typeof(GetClassFactory));
        ITypeLib library;
        Marshal.ThrowExceptionForHR(LoadTypeLibEx(file, 2, out library)); // REGKIND_NONE
        int entries = 0;
        try
        {
            for (int i = 0; i < library.GetTypeInfoCount(); i++)
            {
                System.Runtime.InteropServices.ComTypes.TYPEKIND kind;
                library.GetTypeInfoType(i, out kind);
                if (kind != System.Runtime.InteropServices.ComTypes.TYPEKIND.TKIND_COCLASS) continue;
                ITypeInfo info;
                library.GetTypeInfo(i, out info);
                try
                {
                    IntPtr attr;
                    info.GetTypeAttr(out attr);
                    Guid classId;
                    try
                    {
                        classId = ((System.Runtime.InteropServices.ComTypes.TYPEATTR)
                            Marshal.PtrToStructure(attr, typeof(System.Runtime.InteropServices.ComTypes.TYPEATTR))).guid;
                    }
                    finally { info.ReleaseTypeAttr(attr); }
                    Guid iid = ClassFactory;
                    IntPtr factory;
                    int hr = factoryFor(ref classId, ref iid, out factory);
                    string name = Marshal.GetTypeInfoName(info);
                    Require(hr >= 0 && factory != IntPtr.Zero,
                        moduleName + " factory " + name + " returned 0x" + hr.ToString("X8"));
                    Marshal.Release(factory);
                    entries++;
                    Console.WriteLine("Factory\t{0}\t{1}\t{2}", moduleName, name, classId);
                }
                finally { Marshal.ReleaseComObject(info); }
            }
        }
        finally { Marshal.ReleaseComObject(library); }
        Require(entries > 0, "No COM class factory in " + moduleName);
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            Require(args.Length == 1 && IntPtr.Size == 4, "Expected a 32-bit process and one OEM root.");
            string root = Path.GetFullPath(args[0]).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string engine = Path.Combine(root, "F-X35 COM SERVER");
            string interop = Path.Combine(root, "PTS", "Interop.TLXLib.dll");
            var vendorNames = new HashSet<string>(Paths);
            foreach (string file in Directory.GetFiles(root, "*.dll", SearchOption.AllDirectories))
                vendorNames.Add(Path.GetFileName(file));
            Require(SetDefaultDllDirectories(SearchUserAndSystem), "Cannot restrict DLL search path.");
            foreach (string folder in new[]{root, engine, Path.GetDirectoryName(interop)})
                Require(AddDllDirectory(folder) != IntPtr.Zero, "Cannot add DLL directory " + folder);
            var assembly = Assembly.ReflectionOnlyLoadFrom(interop);
            Require(Paths.Equals(assembly.Location, interop), "Interop resolved to " + assembly.Location);
            Type[] types = assembly.GetTypes();
            Require(types.Length > 0 && assembly.GetType("TLXLib.ITLXMain") != null, "Missing ITLXMain interop type.");
            Console.WriteLine("Interop\t{0}\t{1}\t{2}", assembly.Location, assembly.FullName, types.Length);
            foreach (string name in new[]{"AIDToolkit.dll", "DMLDICELib.dll", "PakonIMAu.dll"})
                Load(Path.Combine(engine, name));
            foreach (string name in new[]{"tlx.dll", "TLA.dll", "TLB.dll", "TLC.dll"})
            {
                string file = Path.Combine(engine, name);
                CheckFactory(file, Load(file));
            }
            string ptsHost = Path.Combine(root, "PTS", "PTS-x86.exe");
            Assembly launcher = Assembly.ReflectionOnlyLoadFrom(ptsHost);
            PortableExecutableKinds peKind;
            ImageFileMachine machine;
            launcher.ManifestModule.GetPEKind(out peKind, out machine);
            Require(Paths.Equals(launcher.Location, ptsHost) && machine == ImageFileMachine.I386 &&
                    (peKind & PortableExecutableKinds.Required32Bit) != 0, "PTS launcher must require a 32-bit process.");
            Console.WriteLine("Launcher\t{0}\t{1}\t{2}", launcher.Location, peKind, machine);
            foreach (ProcessModule module in Process.GetCurrentProcess().Modules)
            {
                string file = Path.GetFullPath(module.FileName);
                if (vendorNames.Contains(module.ModuleName))
                {
                    Require(file.StartsWith(root, StringComparison.OrdinalIgnoreCase), "External OEM dependency " + file);
                    Console.WriteLine("Module\t" + file);
                }
                else
                {
                    string system = Environment.GetFolderPath(Environment.SpecialFolder.Windows) + Path.DirectorySeparatorChar;
                    if (!(file.StartsWith(system, StringComparison.OrdinalIgnoreCase) || file.StartsWith(root, StringComparison.OrdinalIgnoreCase) ||
                        Paths.Equals(file, Assembly.GetExecutingAssembly().Location)))
                        Console.WriteLine("OtherModule\t" + file);
                }
            }
            return 0;
        }
        catch (Exception ex) { Console.Error.WriteLine(ex.ToString()); return 1; }
    }
}
