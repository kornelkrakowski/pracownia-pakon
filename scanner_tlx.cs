// x86 helper for the installed TLX type library. Do not distribute OEM binaries.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using TLXLib;

internal static class Program
{
    internal static readonly JavaScriptSerializer Json = new JavaScriptSerializer();

    [STAThread]
    private static int Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            var interop = Assembly.LoadFrom(args[0]);
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs requested) {
                return new AssemblyName(requested.Name).Name == interop.GetName().Name ? interop : null;
            };
            if (args.Length > 1 && args[1] == "--check")
            {
                CheckAssembly();
                return 0;
            }
            if (args.Length == 3 && args[1] == "--verify-tiff")
            {
                SavedTiff.Verify(args[2]);
                return 0;
            }
            if (args.Length > 2 && args[1] == "--test-tiff")
            {
                LinearTiff.Test(args[2]);
                return 0;
            }
            if (args.Length > 1 && (args[1] == "--check-profile" || args[1] == "--check-clean-profile"))
            {
                CheckAssembly();
                using (var profile = OemProfile.Open(args[1] != "--check-clean-profile")) {
                    Program.Write("log", profile.Verify());
                    CallbackProbe.Check("Pakon SDK");
                }
                return 0;
            }
            if (args.Length == 4 && args[1] == "--check-event")
            {
                int value = unchecked((int)Convert.ToUInt32(args[3], 16));
                if (args[2] == "scan") Signals.ScanWarnings(value);
                else Signals.Hardware(Int32.Parse(args[2]), value);
                return 0;
            }
            if (args.Length > 1 && args[1] == "--check-marshal")
            {
                CheckAssembly();
                CallbackProbe.Check("Profil Windows");
                using (var profile = OemProfile.Open()) CallbackProbe.Check("Profil sterownika");
                return 0;
            }
            if (args.Length == 4 && args[1] == "--check-ice")
            {
                bool enabled = Boolean.Parse(args[3]);
                Console.WriteLine(Json.Serialize(new { scan = Device.ScanFlags(enabled, false),
                                                       save = Device.SaveFlags(args[2] == "raw16", enabled) }));
                return 0;
            }
            if (args.Length > 1 && args[1] == "--check-interfaces")
            {
                CheckAssembly();
                using (var device = new Device())
                {
                    try { device.ConnectInterfaces(); Write("log", "Rejestracja callback TLX zakończona."); }
                    catch (Exception error) { Write("error", device.Diagnostic(error)); return 1; }
                    foreach (string clsid in new[] { "8DDDFE2E-EF6D-46A6-821B-4D3EE6380B3B",
                        "52B5538B-7926-40AD-9DBE-810228E147AD", "6449DE65-60A9-4A45-A3A1-337F5E6B41E0" })
                    {
                        object engine = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid(clsid)));
                        Marshal.FinalReleaseComObject(engine);
                        Write("log", "COM: " + clsid);
                    }
                }
                return 0;
            }
            // The frozen 64-bit GUI supplies its own DLL directory to child processes.
            // TLX and its imaging dependencies must resolve in the 32-bit OEM installation.
            string oem = args.Length == 3 && (args[1] == "--serve" || args[1] == "--check-runtime" || args[1] == "--initialize-only")
                ? Path.GetFullPath(args[2])
                : Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(args[0]))), "F-X35 COM SERVER");
            using (var runtime = new ImagingRuntime(oem))
            {
                if (args.Length >= 2 && args[1] == "--check-runtime")
                {
                    Write("log", runtime.FileName);
                    return 0;
                }
                return Serve(args.Length == 3 && args[1] == "--initialize-only");
            }
        }
        catch (Exception exc)
        {
            Write("error", exc.GetBaseException().Message);
            return 1;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void CheckAssembly()
    {
        Write("log", typeof(ITLXMain).Assembly.FullName + " / x" + (IntPtr.Size * 8));
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int Serve(bool initializeOnly)
    {
        // TLX supports exactly one acquisition session.
        using (var guard = new Mutex(false, @"Local\PakonStudio.OemAcquisition"))
        {
            try
            {
                if (!guard.WaitOne(0))
                    throw new InvalidOperationException("Skaner jest używany przez inną sesję aplikacji.");
            }
            catch (AbandonedMutexException) { }
            try
            {
                using (var device = new Device())
                {
                    if (initializeOnly)
                    {
                        try { device.Initialize(); return 0; }
                        catch (Exception error) { Write("error", device.Diagnostic(error)); return 1; }
                    }
                    var commands = new BlockingCollection<string>();
                    var input = new Thread(delegate() {
                        try {
                            string command;
                            while ((command = Console.ReadLine()) != null) commands.Add(command);
                        } finally { commands.CompleteAdding(); }
                    });
                    input.IsBackground = true;
                    input.Start();
                    while (!commands.IsCompleted)
                    {
                        Apartment.Pump();
                        if (!device.IdleLamp()) return 0;
                        string line;
                        if (!commands.TryTake(out line, 35)) continue;
                        var request = Json.Deserialize<ScanRequest>(line);
                        try
                        {
                            device.Capture(request);
                            Write("done", "");
                        }
                        catch (Exception exc)
                        {
                            Write("error", device.Diagnostic(exc));
                            return 1;
                        }
                    }
                }
            }
            finally { guard.ReleaseMutex(); }
        }
        return 0;
    }

    internal static void Status(string phase, string message, bool notice, string code = null)
    {
        Console.WriteLine(Json.Serialize(new { type = "status", message = message, phase = phase, notice = notice, code = code }));
    }

    internal static void Write(string type, string message)
    {
        Console.WriteLine(Json.Serialize(new { type = type, message = message }));
    }
}

internal sealed class ImagingRuntime : IDisposable
{
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool SetDllDirectory(string path);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr reserved, uint flags);
    [DllImport("kernel32")]
    private static extern bool FreeLibrary(IntPtr module);

    internal readonly string FileName;
    private readonly IntPtr module;

    internal ImagingRuntime(string directory)
    {
        FileName = Path.Combine(directory, "PakonIMAu.dll");
        if (!SetDllDirectory(directory)) throw new Win32Exception(Marshal.GetLastWin32Error());
        const uint LOAD_WITH_ALTERED_SEARCH_PATH = 8;
        module = LoadLibraryEx(FileName, IntPtr.Zero, LOAD_WITH_ALTERED_SEARCH_PATH);
        if (module == IntPtr.Zero)
        {
            int code = Marshal.GetLastWin32Error();
            throw new InvalidOperationException(String.Format(
                "Nie można załadować biblioteki obrazu Pakona lub jej zależności (Windows {0}): {1}", code, FileName));
        }
    }

    public void Dispose() { if (module != IntPtr.Zero) FreeLibrary(module); }
}

public class ScanRequest
{
    public string folder { get; set; }
    public string cancel { get; set; }
    public string film_type { get; set; }
    public string film_format { get; set; }
    public string output { get; set; }
    public int resolution { get; set; }
    public bool ice { get; set; }
    public bool gap_framing { get; set; }
    public bool keep_warm { get; set; }
}

[ComVisible(true), ClassInterface(ClassInterfaceType.None)]
public sealed class ProgressSink : ICallBackClient
{
    internal readonly BlockingCollection<Tuple<int, int>> Events = new BlockingCollection<Tuple<int, int>>();
    private int lampWarningCount;
    internal int LampWarningCount { get { return Volatile.Read(ref lampWarningCount); } }

    public void Awake(int operation, int status)
    {
        if (LampHold.IsLampWarning(operation, status)) Interlocked.Increment(ref lampWarningCount);
        // A callback can arrive before the asynchronous method returns. Queue it,
        // then make all further TLX calls on the main thread, outside the callback.
        Events.Add(Tuple.Create(operation, status));
    }
}

internal static class Apartment
{
    [StructLayout(LayoutKind.Sequential)] private struct Message
    {
        public IntPtr hwnd;
        public uint message;
        public UIntPtr wparam;
        public IntPtr lparam;
        public uint time;
        public int x, y;
        public uint privateValue;
    }
    [DllImport("user32", CharSet=CharSet.Unicode)] private static extern bool PeekMessage(out Message msg, IntPtr hwnd, uint from, uint to, uint remove);
    [DllImport("user32")] private static extern bool TranslateMessage(ref Message msg);
    [DllImport("user32", CharSet=CharSet.Unicode)] private static extern IntPtr DispatchMessage(ref Message msg);
    internal static void Pump()
    {
        Message message;
        while (PeekMessage(out message, IntPtr.Zero, 0, 0, 1)) {
            TranslateMessage(ref message); DispatchMessage(ref message);
        }
    }
}

internal static class CallbackProbe
{
    [DllImport("ole32.dll")] private static extern int CoMarshalInterThreadInterfaceInStream(ref Guid iid, IntPtr unk, out IntPtr stream);
    [DllImport("ole32.dll")] private static extern int CoGetInterfaceAndReleaseStream(IntPtr stream, ref Guid iid, out IntPtr client);
    [DllImport("ole32.dll")] private static extern int CoInitializeEx(IntPtr reserved, int mode);
    [DllImport("ole32.dll")] private static extern void CoUninitialize();

    internal static void Check(string label)
    {
        var callback = new ProgressSink();
        var iid = typeof(ICallBackClient).GUID;
        IntPtr ptr = Marshal.GetComInterfaceForObject(callback, typeof(ICallBackClient));
        try {
            IntPtr stream;
            int result = CoMarshalInterThreadInterfaceInStream(ref iid, ptr, out stream);
            Marshal.ThrowExceptionForHR(result);
            Exception failure = null;
            var worker = new Thread(delegate() {
                int init = CoInitializeEx(IntPtr.Zero, 0);
                try {
                    Marshal.ThrowExceptionForHR(init);
                    IntPtr retrieved;
                    Marshal.ThrowExceptionForHR(CoGetInterfaceAndReleaseStream(stream, ref iid, out retrieved));
                    try {
                        var proxy = (ICallBackClient)Marshal.GetObjectForIUnknown(retrieved);
                        proxy.Awake(2001, 2002);
                    } finally { Marshal.Release(retrieved); }
                } catch (Exception ex) { failure = ex; }
                finally { if (init >= 0) CoUninitialize(); }
            });
            worker.IsBackground = true;
            worker.SetApartmentState(ApartmentState.MTA);
            worker.Start();
            var timer = Stopwatch.StartNew();
            while (!worker.Join(25)) {
                Apartment.Pump();
                if (timer.Elapsed.TotalSeconds > 12) throw new TimeoutException("ICallBackClient / COM timeout");
            }
            if (failure != null) throw failure;
            Tuple<int,int> received;
            if (!callback.Events.TryTake(out received) || received.Item1 != 2001 || received.Item2 != 2002)
                throw new InvalidDataException("ICallBackClient.Awake");
            Program.Write("log", label + " / ICallBackClient.Awake STA/MTA OK / " + iid);
        } finally { Marshal.Release(ptr); GC.KeepAlive(callback); }
    }

}

// Hardware callbacks combine information, warnings and faults in one 32-bit mask.
// The enum values here are those of the installed OEM type library (§4.3–4.4).
internal static class Signals
{
    internal static string Hex(int bits) { return "0x" + unchecked((uint)bits).ToString("X8"); }
    internal static string Names(Type enumeration, int value)
    {
        uint bits = unchecked((uint)value);
        var names = new List<string>();
        foreach (var name in Enum.GetNames(enumeration))
        {
            uint bit = unchecked((uint)Convert.ToInt32(Enum.Parse(enumeration, name)));
            if (bit == 0 || (bit & (bit - 1)) != 0 || (bits & bit) == 0) continue;
            names.Add(name);
            bits &= ~bit;
        }
        if (bits != 0) names.Add("0x" + bits.ToString("X8"));
        return String.Join(", ", names);
    }

    internal static void Hardware(int op, int status)
    {
        bool aps = op == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareAPSProgress ||
                   op == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareAPSError;
        int info = aps ? (int)HARDWARE_CB_APS_000.HARDWARE_CB_APS_CARTRIDGE_LOADED :
            (int)(HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_ENTRY | HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_EXIT);
        int warnings = aps ? 0 : (int)(HARDWARE_CB_000.HARDWARE_CB_LAMP_WARNING | HARDWARE_CB_000.HARDWARE_CB_TEMP_WARNING |
            HARDWARE_CB_000.HARDWARE_CB_LAMP_FAN_WARNING | HARDWARE_CB_000.HARDWARE_CB_POWER_WARNING |
            HARDWARE_CB_000.HARDWARE_CB_BLOWER_WARNING | HARDWARE_CB_000.HARDWARE_CB_CLEANING_REQUIRED |
            HARDWARE_CB_000.HARDWARE_CB_FILM_EMULSION_DOWN | HARDWARE_CB_000.HARDWARE_CB_FILM_TAIL_FIRST);
        if (status == 0 && (op & 1) == 0) return;
        string details = Hex(status) + " " + Names(aps ? typeof(HARDWARE_CB_APS_000) : typeof(HARDWARE_CB_000), status);
        if ((status & ~(info | warnings)) != 0 || (status == 0 && (op & 1) != 0))
            throw new InvalidOperationException("Status sprzętu Pakon: " + details);
        if (!aps && (status & (int)HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_ENTRY) != 0)
            Program.Status("scanning", "Skanowanie", false, Hex(status));
        if ((status & warnings) != 0)
            Program.Status(null, "Ostrzeżenie skanera: " + details, true, Hex(status));
    }

    internal static void ScanWarnings(int bits)
    {
        if (bits != 0)
            Program.Status(null, "Ostrzeżenie skanera: " + Hex(bits) + " " + Names(typeof(SCAN_WARNINGS_000), bits), true, Hex(bits));
    }
}

// SDK #124580-I §3.4.16: NEGATIVE selects normal scan illumination for all
// emulsions; STANDBY dims the halogen lamp. Neither command reports temperature.
internal sealed class LampHold
{
    internal const long MaxIdleMs = 180000;
    private readonly Action<int> setLevel;
    private readonly Action<string, string, bool> report;
    private readonly Func<long> milliseconds;
    private bool ownsLevel;
    private bool scanRunning;
    private long deadline;

    internal LampHold(Action<int> setLevel, Action<string, string, bool> report, Func<long> milliseconds)
    {
        this.setLevel = setLevel;
        this.report = report;
        this.milliseconds = milliseconds;
    }

    internal static bool IsLampWarning(int operation, int mask)
    {
        // Treat unknown faults as a reason not to request bright illumination.
        // Leave genuine callback errors in the normal queue for WaitFor to report.
        int harmless;
        if (operation == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareAPSProgress ||
            operation == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareAPSError)
            harmless = (int)HARDWARE_CB_APS_000.HARDWARE_CB_APS_CARTRIDGE_LOADED;
        else if (operation == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareProgress ||
                 operation == (int)WORKER_THREAD_OPERATION_000.WTO_HardwareError)
            harmless = (int)(HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_ENTRY | HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_EXIT |
                HARDWARE_CB_000.HARDWARE_CB_CLEANING_REQUIRED | HARDWARE_CB_000.HARDWARE_CB_FILM_EMULSION_DOWN |
                HARDWARE_CB_000.HARDWARE_CB_FILM_TAIL_FIRST);
        else return false;
        return (mask & ~harmless) != 0 || (mask == 0 && (operation & 1) != 0);
    }

    internal void StartingScan() { scanRunning = true; }
    internal void ScanEnded() { scanRunning = false; }

    internal void AfterSave(bool requested, int modelId, bool lampWarning)
    {
        if (scanRunning) return; // No manual control with an unconfirmed transport state.
        bool supported = modelId == (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235 ||
                         modelId == (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235C;
        if (!requested || !supported || lampWarning)
        {
            if (requested && !supported)
                report("lamp_hold_failed", "Podtrzymanie lampy wymaga skanera F-235 lub F-235C.", true);
            else if (requested && lampWarning)
                report("lamp_hold_failed", "Pominięto podtrzymanie lampy po ostrzeżeniu sprzętowym.", true);
            Standby();
            return;
        }
        try { setLevel((int)FILM_COLOR_000.FILM_COLOR_NEGATIVE); }
        catch (Exception ex) {
            report("lamp_hold_failed", "Nie udało się podtrzymać lampy: " + ex.Message, true);
            Standby();
            return;
        }
        ownsLevel = true;
        deadline = milliseconds() + MaxIdleMs;
        report("lamp_hold", "Sterownik przyjął żądanie podtrzymania lampy do 3 minut.", false);
    }

    internal bool Idle(bool lampWarning)
    {
        if (!ownsLevel || scanRunning || (!lampWarning && milliseconds() < deadline)) return true;
        return Standby();
    }

    internal bool Standby()
    {
        if (!ownsLevel || scanRunning) return true;
        try { setLevel((int)FILM_COLOR_000.FILM_COLOR_LAMP_STANDBY); }
        catch (Exception ex) {
            // End an idle worker rather than retrying hardware in a tight loop.
            // Normal disposal can make one final attempt while COM is still valid.
            deadline = 0;
            report("lamp_standby_failed", "Nie udało się przyciemnić lampy: " + ex.Message, true);
            return false;
        }
        ownsLevel = false;
        report("lamp_standby", "Sterownik przyjął żądanie przyciemnienia lampy.", false);
        return true;
    }
}

internal sealed class Device : IDisposable
{
    private readonly ProgressSink sink = new ProgressSink();
    private readonly LampHold lamp;
    private int lampWarningsAtScanStart;
    private TLXMainClass tlx;
    private int? cookie;
    private string model;
    private int modelId;
    private OemProfile profile;
    private ScanRequest active;
    private string stage = "TLX";
    private bool initializing;
    private static readonly Dictionary<string, int> Films = new Dictionary<string, int> {
        {"c41", (int)FILM_COLOR_000.FILM_COLOR_NEGATIVE}, {"ecn2", (int)FILM_COLOR_000.FILM_COLOR_NEGATIVE},
        {"positive", (int)FILM_COLOR_000.FILM_COLOR_POSITIVE}, {"bw", (int)FILM_COLOR_000.FILM_COLOR_BnW_NORMAL},
        {"bw_c41", (int)FILM_COLOR_000.FILM_COLOR_BnW_C41}
    };

    internal Device()
    {
        var clock = Stopwatch.StartNew();
        lamp = new LampHold(SetLamp, delegate(string code, string message, bool notice) {
            try { Program.Status(null, message, notice, code); }
            catch (IOException) { /* The parent closed its pipe; still finish releasing the lamp. */ }
        }, delegate { return clock.ElapsedMilliseconds; });
    }

    private void SetLamp(int value)
    {
        var previous = stage;
        stage = "LampManualControl";
        try { tlx.LampManualControl(value); }
        catch (COMException ex) { throw new InvalidOperationException(Diagnostic(ex, false), ex); }
        finally { stage = previous; }
    }

    internal bool IdleLamp()
    {
        return lamp.Idle(sink.LampWarningCount != lampWarningsAtScanStart);
    }

    internal void Capture(ScanRequest request)
    {
        active = request;
        lampWarningsAtScanStart = sink.LampWarningCount;
        CheckCancel();
        if (tlx == null) Initialize();
        CheckCancel();
        bool aps = request.film_format != "35mm";
        bool loader = request.film_format == "aps_cartridge";
        if (aps && modelId != (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235 && modelId != (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235C)
            throw new InvalidOperationException("Sterownik rozpoznał " + model + ", który nie obsługuje wybranego formatu APS.");
        if (loader && modelId != (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235C)
            throw new InvalidOperationException("Podajnik kaset APS wymaga modelu F-235C. Wybierz taśmę APS, aby podać ją ręcznie.");
        int resolution = request.resolution == 16 ? (int)RESOLUTION_000.RESOLUTION_BASE_16 :
                         request.resolution == 8 ? (int)RESOLUTION_000.RESOLUTION_BASE_8 : (int)RESOLUTION_000.RESOLUTION_BASE_4;
        int flags = ScanFlags(request.ice, loader);
        if (request.gap_framing && !aps)
            flags |= (int)SCAN_CONTROL_000.SCAN_AggressiveFraming;
        int queued = 0;
        tlx.GetRollCountScanGroup(ref queued);
        if (queued != 0)
            throw new InvalidOperationException("W buforze skanowania są wcześniejsze rolki. Zakończ ich obsługę przed nowym skanem.");
        RequireEmptySaveGroup();
        // PutSaveInfo applies to pictures scanned AFTER this call (§3.5.32). Set the
        // directory here so SaveToDisk can name each TIFF without changing any DX.
        stage = "PutSaveInfo";
        tlx.PutSaveInfo(0, 0, request.folder + Path.DirectorySeparatorChar);
        Program.Status("preparing", "Przygotowanie skanera. Poczekaj na sygnał gotowości.", false);
        stage = "ScanPictures";
        // The OEM controls the lamp and film path throughout ScanPictures.
        lamp.StartingScan();
        tlx.ScanPictures(resolution, Films[request.film_type],
                         aps ? (int)FILM_FORMAT_000.FILM_FORMAT_24MM : (int)FILM_FORMAT_000.FILM_FORMAT_35MM,
                         (int)STRIP_MODE_000.STRIP_MODE_FULL_ROLL, flags, Path.GetFileName(request.folder));
        WaitFor((int)WORKER_THREAD_OPERATION_000.WTO_ScanProgress, 30, tlx.ScanCancel);
        CheckCancel();
        stage = "MoveOldestRollToSaveGroup";
        tlx.GetRollCountScanGroup(ref queued);
        if (queued < 1)
            throw new InvalidOperationException("Sterownik zakończył przebieg bez rolki w buforze.");
        RequireEmptySaveGroup();
        var scanWarnings = new List<int>();
        int segmentCount = queued;
        while (queued > 0) {
            CheckCancel();
            int strips = 0, pictures = 0, warnings = 0;
            tlx.GetPictureCountScanGroup(0, ref strips, ref pictures, ref warnings);
            scanWarnings.Add(warnings);
            Signals.ScanWarnings(warnings);
            tlx.MoveOldestRollToSaveGroup();
            int remaining = 0;
            tlx.GetRollCountScanGroup(ref remaining);
            if (remaining != queued - 1)
                throw new InvalidOperationException("Kolejka Pakona zmieniła się podczas odbioru odcinków filmu.");
            queued = remaining;
        }
        Program.Status("saving", "Zapisywanie zdjęć.", false);
        Save(segmentCount, scanWarnings);
        tlx.ReleaseSaveGroup();
        lamp.AfterSave(request.keep_warm && !File.Exists(request.cancel), modelId,
                       sink.LampWarningCount != lampWarningsAtScanStart);
    }

    internal static int ScanFlags(bool ice, bool cartridge)
    {
        int flags = ice ? (int)SCAN_CONTROL_000.SCAN_UseScratchRemoval : 0;
        if (cartridge) flags |= (int)SCAN_CONTROL_000.SCAN_Use24mmAutoLoader;
        return flags;
    }

    internal static int SaveFlags(bool raw, bool ice)
    {
        var flags = SAVE_CONTROL_000.SAV_UseCurrentRotation;
        if (raw) return (int)(flags | SAVE_CONTROL_000.SAV_FileHeader);
        flags |= SAVE_CONTROL_000.SAV_UseColorCorrection | SAVE_CONTROL_000.SAV_UseColorSceneBalance |
                 SAVE_CONTROL_000.SAV_UseColorAdjustments;
        if (ice) flags |= SAVE_CONTROL_000.SAV_UseScratchRemovalIfAvailable;
        return (int)flags;
    }

    internal void ConnectInterfaces()
    {
        stage = "Konfiguracja lokalna TLX";
        profile = OemProfile.Open();
        Program.Write("log", profile.Verify());
        stage = "Utworzenie klasy TLX";
        tlx = new TLXMainClass();
        stage = "CBAdvise";
        cookie = tlx.CBAdvise(sink);
    }

    internal void Initialize()
    {
        initializing = true;
        Program.Status("preparing", "Inicjalizacja skanera przez lokalny sterownik Pakon.", false);
        ConnectInterfaces();
        stage = "InitializeScanner";
        tlx.InitializeScanner((int)INITIALIZE_CONTROL_000.INITIALIZE_CSharpClient, 20000);
        WaitFor((int)WORKER_THREAD_OPERATION_000.WTO_InitializeProgress, 6, null);
        int warnings = 0;
        stage = "GetInitializeWarnings";
        tlx.GetInitializeWarnings(ref warnings);
        if (warnings != 0) Program.Status(null, "Ostrzeżenie inicjalizacji Pakon: " + Signals.Names(typeof(INITIALIZE_WARNINGS_000), warnings), true, Signals.Hex(warnings));
        string rom = "", reported = "", engine = "", version = "";
        int serial = 0, hw = 0, dark = 0, portrait = 0, ready = 0, noFilm = 0, lampSaver = 0;
        stage = "GetScannerInfo000";
        tlx.GetScannerInfo000(ref modelId, ref rom, ref reported, ref serial, ref hw, ref engine, ref dark,
                              ref portrait, ref ready, ref noFilm, ref lampSaver, ref version);
        string exact = Enum.GetName(typeof(SCANNER_TYPE_000), modelId);
        model = String.IsNullOrWhiteSpace(reported) ? (exact ?? "Pakon") : reported;
        profile.Calibration(modelId, serial);
        Program.Write("log", model + " • TLX " + version);
        initializing = false;
    }

    private void CheckCancel()
    {
        if (File.Exists(active.cancel))
            throw new OperationCanceledException("Anulowano skanowanie.");
    }

    private void WaitFor(int target, int minutes, Action stop)
    {
        var timer = Stopwatch.StartNew();
        bool cancelled = false;
        bool timedOut = false;
        TimeSpan deadline = TimeSpan.FromMinutes(minutes);
        while (true)
        {
            if (cancelled && timer.Elapsed >= deadline)
                throw new TimeoutException("Sterownik nie potwierdził zakończenia operacji. Sprawdź stan skanera.");
            if (!cancelled && ((active != null && File.Exists(active.cancel)) || timer.Elapsed >= deadline))
            {
                timedOut = timer.Elapsed >= deadline;
                if (stop != null) stop();
                cancelled = true;
                Program.Write("log", "Oczekiwanie na zakończenie operacji sterownika.");
                deadline = timer.Elapsed + TimeSpan.FromSeconds(60);
            }
            Apartment.Pump();
            Tuple<int, int> item;
            if (!sink.Events.TryTake(out item, 35)) continue;
            int op = item.Item1, value = item.Item2;
            if (target == (int)WORKER_THREAD_OPERATION_000.WTO_ScanProgress &&
                value == (int)WORKER_THREAD_PROGRESS_000.WTP_ProgressComplete &&
                (op == target || op == (int)WORKER_THREAD_OPERATION_000.WTO_ScanError))
                lamp.ScanEnded();
            if (op >= 12 && op <= 15)
            {
                Signals.Hardware(op, value);
                continue;
            }
            if ((op & 1) != 0) {
                if (cancelled) throw new OperationCanceledException("Anulowano skanowanie.");
                throw new WorkerFailure(op, value);
            }
            if (op == target && value == (int)WORKER_THREAD_PROGRESS_000.WTP_ProgressComplete)
            {
                if (timedOut) throw new TimeoutException("Upłynął czas oczekiwania na sterownik Pakon.");
                if (cancelled) throw new OperationCanceledException("Anulowano skanowanie.");
                return;
            }
            if (value == (int)WORKER_THREAD_PROGRESS_000.WTP_ProgressStart)
            {
                if (op == 24) Program.Status("warming", "Rozgrzewanie lampy.", false);
                if (op == 20) Program.Status("preparing", "Kalibracja skanera.", false);
                if (op == 34) Program.Status("ready", "Skaner gotowy. Podaj film zgodnie z sygnalizacją skanera.", false);
                if (op == 38) Program.Status("saving", "Zapis klatek w kolorze Pakon.", false);
            }
        }
    }

    private static string CleanEdgeName(string value)
    {
        if (String.IsNullOrWhiteSpace(value)) return null;
        string label = Regex.Replace(value.Normalize(NormalizationForm.FormKC).Trim(), @"\s+", " ");
        if (label.Length > 160 || !Regex.IsMatch(label, @"[\p{L}\p{Nd}]")) return null;
        if (Regex.IsMatch(label, @"^(?:(?:\d+[\s_.-]+|klatka[\s_.-]+))*dx[\s_.-]*(?:read[\s_.-]*)?err(?:or)?(?:[\s._()#-]*\d+[\s)]*)*$|^[-−]\s*\d",
                          RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)) return null;
        string token = Regex.Replace(label.ToLowerInvariant(), @"[\W_]", "");
        if (Regex.IsMatch(token, @"^(?:error|unknown|none|null|na|nodx|dxunknown|unreadable)$")) return null;
        int n;
        if (Regex.IsMatch(label, @"^\d+$") && (!Int32.TryParse(label, out n) || label.Length > 4 || n > 1999)) return null;
        return label;
    }

    private void RequireEmptySaveGroup()
    {
        int rolls = 0, strips = 0, frames = 0, selected = 0, hidden = 0;
        stage = "GetPictureCountSaveGroup";
        try { tlx.GetPictureCountSaveGroup(ref rolls, ref strips, ref frames, ref selected, ref hidden); }
        catch (Exception error) {
            // OEM returns EC_NoPicturesOrStrips on some versions for an empty group.
            if (error.Message.Trim() == ((int)ERROR_CODES_000.EC_NoPicturesOrStrips).ToString()) return;
            throw;
        }
        if (rolls != 0 || strips != 0 || frames != 0 || selected != 0 || hidden != 0)
            throw new InvalidOperationException("W panelu Pakon są klatki lub rolki. Odbierz bufor przed nowym skanem.");
    }

    private void Save(int segmentCount, List<int> scanWarnings)
    {
        stage = "GetPictureCountSaveGroup";
        int rolls = 0, strips = 0, count = 0, marked = 0, hidden = 0;
        tlx.GetPictureCountSaveGroup(ref rolls, ref strips, ref count, ref marked, ref hidden);
        if (rolls != segmentCount || count < 1)
            throw new InvalidOperationException("Nie udało się rozpoznać klatek tej rolki. Liczba klatek: " + count);
        bool raw = active.output == "raw16";
        var frames = new List<object>();
        var labSave = new BufferedLabSave();
        for (int i = 0; i < count; i++)
        {
            CheckCancel();
            string edge = "", previousName = "", previousDir = "";
            int roll = 0, strip = 0, product = -1, specifier = -1, number = -1, aspect = 0, rotation = 0, selected = 0;
            stage = "GetPictureInfo (" + (i + 1) + ")";
            tlx.GetPictureInfo(i, ref roll, ref strip, ref product, ref specifier, ref edge,
                               ref number, ref aspect, ref previousName, ref previousDir, ref rotation, ref selected);
            var name = "n" + (i + 1).ToString("D3");
            string irFile = null;
            if (raw)
            {
                Program.Write("log", "Zapis liniowej klatki " + (i + 1) + " / " + count + ".");
                stage = "SaveToClientMemory (" + (i + 1) + ")";
                irFile = SaveRaw(i, name);
            }
            else
            {
                labSave.Write(active.folder, name, i, SaveLabToDisk, SaveLabToMemory,
                    delegate(Exception error) { return Diagnostic(error, false); },
                    delegate(string diagnostic) {
                        Program.Status("saving", "TLX 117: zapis tej samej klatki z pamięci.", true, "117");
                        Program.Write("log", diagnostic);
                        CheckCancel();
                    });
            }
            SavedTiff.Verify(Path.Combine(active.folder, name + ".tif"));
            if (irFile != null) SavedTiff.Verify(Path.Combine(active.folder, irFile));
            frames.Add(new {
                file = name + ".tif",
                edge_name = CleanEdgeName(edge),
                edge_number = number >= -6 && number <= 1999 ? (int?)number : null,
                product = product < 0 ? (int?)null : product,
                specifier = specifier < 0 ? (int?)null : specifier,
                infrared = irFile
            });
        }
        var metadata = new { model = model, model_id = modelId, film_type = active.film_type,
            film_format = active.film_format, resolution = active.resolution, ice_requested = active.ice,
            output = active.output, scan_warning_masks = scanWarnings, frames = frames };
        File.WriteAllText(Path.Combine(active.folder, "roll.json"), Program.Json.Serialize(metadata), new UTF8Encoding(false));
    }

    private void SaveLabToDisk(int index, string absoluteBaseName)
    {
        stage = "SaveToDisk (" + (index + 1) + ")";
        tlx.SaveToDisk(index, absoluteBaseName, SaveFlags(false, active.ice), 0, 0, 0,
            (int)SCALING_METHOD_000.SCALING_METHOD_BICUBIC, (int)FILE_FORMAT_000.iFILE_FORMAT_TIF, 0, 300, 24);
        WaitFor((int)WORKER_THREAD_OPERATION_000.WTO_SaveProgress, 15, tlx.SaveCancel);
    }

    private void SaveLabToMemory(int index, string path)
    {
        stage = "SaveToClientMemory RGB (" + (index + 1) + ")";
        ReadFrameMemory(index, false, delegate(IntPtr buffer, long bytes) { LabDibTiff.Convert(buffer, bytes, path); });
    }

    private string SaveRaw(int index, string name)
    {
        string ir = null;
        ReadFrameMemory(index, true, delegate(IntPtr buffer, long bytes) {
            ir = LinearTiff.Convert(buffer, bytes, Path.Combine(active.folder, name + ".tif"));
        });
        return ir;
    }

    private void ReadFrameMemory(int index, bool raw, Action<IntPtr, long> consume)
    {
        int left = 0, top = 0, right = 0, bottom = 0;
        tlx.GetPictureFramingUserInfo(index, ref left, ref top, ref right, ref bottom);
        long pixels = (Math.Abs((long)right - left) + 2) * (Math.Abs((long)bottom - top) + 2);
        // Allow all four 16-bit planes and the header. Some OEM builds express
        // framing offsets rather than absolute bounds. For lab DIBs the actual
        // framing dimensions allow fewer bytes and room for DWORD row alignment.
        long bytes = raw ? Math.Max(96L * 1024 * 1024, checked(pixels * 8 + 16))
                         : Math.Max(8L * 1024 * 1024, checked(pixels * 4 + 4096));
        if (bytes > 512L * 1024 * 1024)
            throw new InvalidDataException("Nieprawidłowe wymiary klatki podane przez TLX.");
        IntPtr buffer = Marshal.AllocHGlobal((int)bytes);
        try
        {
            Marshal.WriteInt32(buffer, 0);
            tlx.ClientMemoryBufferAdd(buffer.ToInt32(), (int)bytes);
            int flags = SaveFlags(raw, active.ice) | (int)SAVE_CONTROL_000.SAV_FileHeader;
            var format = raw ? FILE_FORMAT_SAVE_TO_MEMORY_000.iFILE_FORMAT_SAVE_TO_MEMORY_PLANAR_16
                             : FILE_FORMAT_SAVE_TO_MEMORY_000.iFILE_FORMAT_SAVE_TO_MEMORY_DIB_8;
            // A single index with FALSE runs synchronously (§3.5.35).
            tlx.SaveToClientMemory(index, flags, 0, 0, 0, (int)SCALING_METHOD_000.SCALING_METHOD_BICUBIC, (int)format, 0);
            consume(buffer, bytes);
        }
        finally
        {
            tlx.ClientMemoryBufferDismissAll();
            Marshal.FreeHGlobal(buffer);
        }
    }

    internal string Diagnostic(Exception error, bool includeLogs = true)
    {
        if (error is BufferedSaveFailure) return error.Message + (includeLogs && profile != null ? profile.RecentErrors() : "");
        string message = stage + " — " + error.GetType().Name + " 0x" + error.HResult.ToString("X8") + " " + error.Message;
        if (tlx == null || error is OperationCanceledException) return message;
        foreach (var iid in new[] {INT_IID_000.INT_IID_ITLXMain, INT_IID_000.INT_IID_ITLAMain,
                                    INT_IID_000.INT_IID_IScanPictures, INT_IID_000.INT_IID_ISavePictures})
        {
            try
            {
                for (int i = 0; i < 12; i++)
                {
                    string detail = "", numbers = "";
                    int code = tlx.GetAndClearLastError((int)iid, ref detail, ref numbers);
                    if (code == 0) break;
                    message += " [" + iid + ", " + code + "] " + detail + " " + numbers;
                    if (code != (int)ERROR_CODES_000.EC_PreviousError) break;
                }
            }
            catch (Exception readError)
            {
                message += " [" + iid + ": 0x" + readError.HResult.ToString("X8") + "]";
            }
        }
        if (error is UnauthorizedAccessException || error.HResult == unchecked((int)0x80070005))
            message += " Sprawdź uprawnienia sterownika Pakon oraz katalogu buforów OEM.";
        if (includeLogs && profile != null) message += profile.RecentErrors();
        return message.Trim();
    }

    public void Dispose()
    {
        if (tlx == null) return;
        // A failed native initialization can leave the callback cookie invalid.
        // This worker terminates after reporting the error. Restore its private registry
        // mapping without calling back into a partially initialized scanner.
        if (initializing)
        {
            if (profile != null) profile.Dispose();
            return;
        }
        try {
            lamp.Standby();
            if (cookie.HasValue) tlx.CBUnadvise(cookie.Value);
        }
        finally {
            try { Marshal.FinalReleaseComObject(tlx); tlx = null; }
            finally { if (profile != null) profile.Dispose(); }
        }
    }
}

// Read the same 32-bit Windows configuration as the legacy OEM process.
// Keep the real HKLM and HKCR namespace available to COM, USB and the OEM
// calibration code. Redirecting all of HKLM breaks unrelated driver lookups.
internal sealed class OemProfile : IDisposable
{
    private readonly string program;
    private readonly List<KeyValuePair<string, long>> logs = new List<KeyValuePair<string, long>>();
    private readonly string view;
    private PrivateConfig compatibility;
    private const string TlxKey = @"SOFTWARE\Pakon\TLX";
    [DllImport("advapi32", SetLastError=true)] private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32", SetLastError=true)] private static extern bool GetTokenInformation(IntPtr token, int kind, out int value, int size, out int bytes);
    [DllImport("advapi32", SetLastError=true)] private static extern bool SetTokenInformation(IntPtr token, int kind, ref int value, int size);
    [DllImport("kernel32")] private static extern bool CloseHandle(IntPtr handle);

    private static string LegacyToken()
    {
        IntPtr token;
        using (var self = Process.GetCurrentProcess()) {
            if (!OpenProcessToken(self.Handle, 0x8 | 0x80, out token)) return "unavailable";
        }
        try {
            int allowed, enabled, bytes;
            if (!GetTokenInformation(token, 23, out allowed, 4, out bytes) ||
                !GetTokenInformation(token, 24, out enabled, 4, out bytes)) return "unavailable";
            if (allowed == 0) return "not permitted";
            if (enabled == 0) {
                int on = 1;
                if (!SetTokenInformation(token, 24, ref on, 4)) return "disabled";
            }
            return "enabled";
        } finally { CloseHandle(token); }
    }

    private OemProfile(bool includeUserSettings)
    {
        string virtualization = LegacyToken();
        using (var key = Registry.LocalMachine.OpenSubKey(TlxKey))
        {
            if (key == null) throw new InvalidDataException("Brak konfiguracji OEM Pakon TLX.");
            program = key.GetValue("ProgramPath") as string;
            if (String.IsNullOrEmpty(program) || !File.Exists(Path.Combine(program, "tlx.dll")))
                throw new InvalidDataException("Brak katalogu z zarejestrowanym modułem TLX.");
            string value = Convert.ToString(key.GetValue("SimulatorPresent", "(missing)"));
            string writable;
            try { using (var test = Registry.LocalMachine.OpenSubKey(TlxKey, true)) writable = test == null ? "missing" : "yes"; }
            catch (UnauthorizedAccessException) { writable = "denied"; }
            catch (System.Security.SecurityException) { writable = "denied"; }
            bool localCopy = !includeUserSettings || value == "(missing)" || writable != "yes";
            if (localCopy) compatibility = PrivateConfig.Create(program, includeUserSettings);
            view = "OEM x86: " + program + " / VirtualStore=" + virtualization + " / SimulatorPresent=" + value +
                   " / write=" + writable + " / profile=" + (localCopy ? "private + system COM" : "Windows");
        }
        string relative = program.Substring(Path.GetPathRoot(program).Length);
        string virtualRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VirtualStore", relative);
        foreach (var dir in new[] { program, virtualRoot, compatibility != null ? compatibility.files : program })
            foreach (var name in new[] { "PakonErrorLogMain.txt", "PakonErrorLogTLX.txt", "PakonErrorLogScan.txt", "PakonErrorLogSave.txt" }) {
                string path = Path.Combine(dir, "Logs", name);
                try { logs.Add(new KeyValuePair<string,long>(path, File.Exists(path) ? new FileInfo(path).Length : 0L)); }
                catch (IOException) { }
            }
    }

    internal static OemProfile Open(bool includeUserSettings = true) { return new OemProfile(includeUserSettings); }
    internal string Verify()
    {
        if (compatibility == null) return view;
        using (var vendor = Registry.LocalMachine.OpenSubKey(TlxKey, true)) {
            if (vendor == null || vendor.GetValue("SimulatorPresent") == null ||
                !String.Equals(Convert.ToString(vendor.GetValue("ProgramPath")), compatibility.files, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Windows nie udostępnił lokalnej kopii ustawień Pakon.");
        }
        if (!Directory.Exists(Path.Combine(compatibility.files, "Config", "ColorCorrection")))
            throw new DirectoryNotFoundException("Config/ColorCorrection");
        return view + " / ProgramPath+SimulatorPresent+ColorCorrection OK";
    }
    internal string RecentErrors()
    {
        var result = new StringBuilder();
        var seen = new HashSet<string>();
        foreach (var item in logs)
        {
            try {
                using (var f = new FileStream(item.Key, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                    if (f.Length == item.Value) continue;
                    f.Seek(Math.Max(f.Length < item.Value ? 0L : item.Value, f.Length - 3200), SeekOrigin.Begin);
                    using (var r = new StreamReader(f)) {
                        string detail = r.ReadToEnd().Replace("\0", "").Trim();
                        if (detail.Length != 0 && seen.Add(detail)) result.Append("\n" + Path.GetFileName(item.Key) + "\n" + detail);
                    }
                }
            } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
        return result.ToString();
    }
    internal void Calibration(int model, int serial)
    {
        if (compatibility == null) return;
        try { compatibility.AttachCalibration(model, serial); }
        catch (IOException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
        catch (UnauthorizedAccessException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
        catch (System.Security.SecurityException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
    }

    public void Dispose()
    {
        if (compatibility == null) return;
        try { compatibility.SaveCalibration(); }
        catch (IOException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
        catch (UnauthorizedAccessException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
        catch (System.Security.SecurityException ex) { Program.Status(null, "Profil sterownika: " + ex.Message, true); }
        finally { compatibility.Dispose(); }
    }
}

// Mapping is local to this helper. The original, merged HKCR stays open for
// native COM proxies and type libraries throughout initialization and capture.
internal sealed class PrivateConfig : IDisposable
{
    private readonly string keyName = @"Software\PakonStudio\TLX-" + Guid.NewGuid().ToString("N");
    internal readonly string files = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "OEM");
    private RegistryKey root;
    private IntPtr classes;
    private bool classMapped, machineMapped;
    private static readonly IntPtr HKLM = new IntPtr(unchecked((int)0x80000002));
    private static readonly IntPtr HKCR = new IntPtr(unchecked((int)0x80000000));
    [DllImport("advapi32")] private static extern int RegOverridePredefKey(IntPtr predefined, IntPtr replacement);
    [DllImport("advapi32")] private static extern int RegOpenUserClassesRoot(IntPtr token, int options, int access, out IntPtr key);
    [DllImport("advapi32")] private static extern int RegCloseKey(IntPtr key);

    internal static PrivateConfig Create(string installed, bool includeUserSettings)
    {
        var config = new PrivateConfig();
        try { config.Prepare(installed, includeUserSettings); return config; }
        catch { config.Dispose(); throw; }
    }

    private static void CopyKey(RegistryKey from, RegistryKey to, bool children)
    {
        foreach (string value in from.GetValueNames())
            to.SetValue(value, from.GetValue(value, null, RegistryValueOptions.DoNotExpandEnvironmentNames), from.GetValueKind(value));
        if (!children) return;
        foreach (string name in from.GetSubKeyNames())
            using (var child = from.OpenSubKey(name))
            using (var dest = to.CreateSubKey(name))
                if (child != null) CopyKey(child, dest, true);
    }
    private void Seed(RegistryKey source, string path, string target, bool children = true)
    {
        using (var key = source.OpenSubKey(path))
            if (key != null)
                using (var dest = root.CreateSubKey(target)) CopyKey(key, dest, children);
    }
    private static void RequireSuccess(int code)
    {
        if (code != 0) throw new Win32Exception(code);
    }
    private void Prepare(string installed, bool includeUserSettings)
    {
        using (var identity = System.Security.Principal.WindowsIdentity.GetCurrent())
            RequireSuccess(RegOpenUserClassesRoot(identity.Token, 0, 0x20019 | 0x200, out classes));
        root = Registry.CurrentUser.CreateSubKey(keyName);
        foreach (string vendor in new[] { @"Pakon", @"Kodak\Minilab" })
        {
            string target = @"SOFTWARE\" + vendor;
            Seed(Registry.LocalMachine, target, target);
            if (includeUserSettings) Seed(Registry.CurrentUser, @"Software\Classes\VirtualStore\MACHINE\SOFTWARE\WOW6432Node\" + vendor, target);
        }
        foreach (string path in new[] { @"SOFTWARE\Microsoft\Ole", @"SOFTWARE\Microsoft\Rpc",
                @"SOFTWARE\Microsoft\COM3", @"SOFTWARE\Microsoft\Cryptography\Defaults\Provider",
                @"SOFTWARE\Microsoft\Cryptography\Defaults\Provider Types" })
            Seed(Registry.LocalMachine, path, path);
        string nt = @"SOFTWARE\Microsoft\Windows NT\CurrentVersion";
        Seed(Registry.LocalMachine, nt, nt, false);
        foreach (string service in new[] { "F235USB", "F135USB", "F335USB", "FX35USB", "F235USB2" }) {
            string path = @"SYSTEM\CurrentControlSet\Services\" + service;
            Seed(Registry.LocalMachine, path, path);
        }
        using (var usb = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Enum\USB"))
            if (usb != null) foreach (string key in usb.GetSubKeyNames()) {
                if (!key.StartsWith("VID_0F05", StringComparison.OrdinalIgnoreCase)) continue;
                // The device properties subtree is system-only. USB I/O itself stays in the kernel.
                using (var device = usb.OpenSubKey(key))
                    if (device != null) foreach (string id in device.GetSubKeyNames()) {
                        string path = @"SYSTEM\CurrentControlSet\Enum\USB\" + key + "\\" + id;
                        Seed(Registry.LocalMachine, path, path, false);
                    }
            }
        MirrorFiles(installed, files);
        string relative = installed.Substring(Path.GetPathRoot(installed).Length);
        if (includeUserSettings) MirrorFiles(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VirtualStore", relative), files);
        Directory.CreateDirectory(Path.Combine(files, "Logs"));
        foreach (string engine in new[] { "TLX", "TLA", "TLB", "TLC" })
            using (var key = root.OpenSubKey(@"SOFTWARE\Pakon\" + engine, true)) {
                if (key == null) continue;
                key.SetValue("ProgramPath", files);
                if (engine == "TLX" && key.GetValue("SimulatorPresent") == null)
                    key.SetValue("SimulatorPresent", 0, RegistryValueKind.DWord);
            }
        RequireSuccess(RegOverridePredefKey(HKCR, classes));
        classMapped = true;
        RequireSuccess(RegOverridePredefKey(HKLM, root.Handle.DangerousGetHandle()));
        machineMapped = true;
    }

    // Never choose a calibration from a USB product ID alone. Select this
    // application's cache only after the hardware reports its model and serial.
    internal void AttachCalibration(int model, int serial)
    {
        if (serial <= 0) return;
        string type = Enum.GetName(typeof(SCANNER_TYPE_000), model) ?? "";
        string engine = type.IndexOf("235", StringComparison.Ordinal) >= 0 ? "TLA" :
                        type.IndexOf("135", StringComparison.Ordinal) >= 0 ? "TLB" :
                        type.IndexOf("335", StringComparison.Ordinal) >= 0 ? "TLC" : null;
        if (engine == null) return;
        string path = @"SOFTWARE\Pakon\" + engine;
        using (var scan = root.OpenSubKey(path + @"\Scan")) {
            int vendorSerial;
            if (scan == null || !Int32.TryParse(Convert.ToString(scan.GetValue("ScannerSerialNumber")), out vendorSerial) ||
                vendorSerial != serial) return;
        }
        calibrationPath = path;
        cachePath = @"Software\PakonStudio\Calibration\" + engine + "\\" + model + "-" + serial;
        using (var previous = Registry.CurrentUser.OpenSubKey(cachePath))
        using (var vendor = root.OpenSubKey(calibrationPath, true))
            if (previous != null && vendor != null) SyncCalibration(previous, vendor, true);
    }

    private string calibrationPath, cachePath;
    private static readonly string[] CalibrationBranches = {
        "ColorKodak", @"Scan\DpiBase4_24", @"Scan\DpiBase4_35", @"Scan\DpiBase8_24",
        @"Scan\DpiBase8_35", @"Scan\DpiBase16_24", @"Scan\DpiBase16_35"
    };
    private void SyncCalibration(RegistryKey from, RegistryKey to, bool missingOnly)
    {
        foreach (string branch in CalibrationBranches)
            using (var input = from.OpenSubKey(branch)) {
                if (input == null) continue;
                using (var output = to.CreateSubKey(branch)) CopyCalibration(input, output, missingOnly);
            }
    }
    private void CopyCalibration(RegistryKey from, RegistryKey to, bool missingOnly)
    {
        foreach (string name in from.GetValueNames()) {
            if (missingOnly && to.GetValue(name) != null) continue;
            object value = from.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
            if (value == null || (value is string && ((string)value).IndexOf(files, StringComparison.OrdinalIgnoreCase) >= 0)) continue;
            to.SetValue(name, value, from.GetValueKind(name));
        }
        foreach (string name in from.GetSubKeyNames())
            using (var input = from.OpenSubKey(name))
            using (var output = to.CreateSubKey(name))
                if (input != null) CopyCalibration(input, output, missingOnly);
    }
    internal void SaveCalibration()
    {
        if (cachePath == null) return;
        using (var vendor = root.OpenSubKey(calibrationPath))
        using (var cache = Registry.CurrentUser.CreateSubKey(cachePath))
            if (vendor != null) SyncCalibration(vendor, cache, false);
    }

    public void Dispose()
    {
        if (machineMapped) { RegOverridePredefKey(HKLM, IntPtr.Zero); machineMapped = false; }
        if (classMapped) { RegOverridePredefKey(HKCR, IntPtr.Zero); classMapped = false; }
        if (classes != IntPtr.Zero) { RegCloseKey(classes); classes = IntPtr.Zero; }
        if (root != null) {
            root.Close();
            Registry.CurrentUser.DeleteSubKeyTree(keyName, false);
            root = null;
        }
    }
    private static void MirrorFiles(string source, string target)
    {
        if (!Directory.Exists(source)) return;
        Directory.CreateDirectory(target);
        foreach (string path in Directory.GetFiles(source))
        {
            string ext = Path.GetExtension(path).ToLowerInvariant();
            if (ext == ".bak" || ext == ".exe" || ext == ".log") continue;
            File.Copy(path, Path.Combine(target, Path.GetFileName(path)), true);
        }
        foreach (string dir in Directory.GetDirectories(source))
        {
            string name = Path.GetFileName(dir);
            if (name.Equals("Logs", StringComparison.OrdinalIgnoreCase) ||
                (File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0) continue;
            MirrorFiles(dir, Path.Combine(target, name));
        }
    }

}

internal static class SavedTiff
{
    private static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException("Klient zapisał plik z nieprawidłowym nagłówkiem TIFF.");
    }

    private static uint Read(Stream input, int bytes, bool little)
    {
        uint result = 0;
        for (int i = 0; i < bytes; i++)
        {
            int b = input.ReadByte();
            Check(b >= 0);
            if (little) result |= (uint)b << (8 * i);
            else result = (result << 8) | (uint)b;
        }
        return result;
    }

    private static uint Scalar(Dictionary<uint, uint[]> tags, uint tag, uint fallback)
    {
        uint[] values;
        if (!tags.TryGetValue(tag, out values)) return fallback;
        Check(values.Length == 1);
        return values[0];
    }

    internal static void Verify(string path)
    {
        using (var file = File.OpenRead(path)) {
            int a = file.ReadByte(), b = file.ReadByte();
            bool little = a == 'I' && b == 'I';
            Check(little || (a == 'M' && b == 'M'));
            Check(Read(file, 2, little) == 42);
            uint ifd = Read(file, 4, little);
            Check(ifd >= 8 && (long)ifd + 2 <= file.Length);
            file.Position = ifd;
            uint entries = Read(file, 2, little);
            Check(entries > 0 && file.Position + entries * 12L + 4 <= file.Length);
            var tags = new Dictionary<uint, uint[]>();
            for (int i = 0; i < entries; i++) {
                uint tag = Read(file, 2, little), type = Read(file, 2, little), count = Read(file, 4, little);
                long next = file.Position + 4;
                if (tag == 256 || tag == 257 || tag == 273 || tag == 277 || tag == 278 || tag == 279 ||
                    tag == 284 || tag == 322 || tag == 323 || tag == 324 || tag == 325) {
                    Check((type == 3 || type == 4) && count > 0 && count <= 1048576 && !tags.ContainsKey(tag));
                    int size = type == 3 ? 2 : 4;
                    if (count * size > 4) {
                        uint location = Read(file, 4, little);
                        Check(location >= 8 && (long)location + count * size <= file.Length);
                        file.Position = location;
                    }
                    var values = new uint[count];
                    for (int j = 0; j < values.Length; j++) values[j] = Read(file, size, little);
                    tags.Add(tag, values);
                }
                file.Position = next;
            }
            uint width = Scalar(tags, 256, 0), height = Scalar(tags, 257, 0), samples = Scalar(tags, 277, 1);
            uint planar = Scalar(tags, 284, 1);
            Check(width > 0 && height > 0 && samples > 0 && (planar == 1 || planar == 2));
            bool tiled = tags.ContainsKey(324);
            uint h = tiled ? Scalar(tags, 323, 0) : Scalar(tags, 278, UInt32.MaxValue);
            uint w = tiled ? Scalar(tags, 322, 0) : width;
            Check(w != 0 && h != 0);
            ulong blocks = ((width - 1UL) / w + 1) * ((height - 1UL) / h + 1);
            if (planar == 2) { Check(blocks <= 1048576); blocks *= samples; }
            uint[] offsets, lengths;
            Check(tags.TryGetValue(tiled ? 324u : 273u, out offsets));
            Check(tags.TryGetValue(tiled ? 325u : 279u, out lengths));
            Check((ulong)offsets.Length == blocks && lengths.Length == offsets.Length);
            for (int i = 0; i < offsets.Length; i++)
                Check(offsets[i] >= 8 && lengths[i] > 0 && (long)offsets[i] + lengths[i] <= file.Length);
        }
    }
}

internal sealed class WorkerFailure : Exception
{
    internal readonly int Operation;
    internal WorkerFailure(int op, int value)
        : base("B\u0142\u0105d sterownika Pakon " + ((WORKER_THREAD_OPERATION_000)op) + " (" + value + ").")
    {
        Operation = op;
    }
}

internal sealed class BufferedSaveFailure : Exception
{
    internal BufferedSaveFailure(string diagnostic, Exception error) : base(diagnostic, error) { }
}

// This class only receives functions which export a frame already held in the save group.
internal sealed class BufferedLabSave
{
    private bool useMemory;

    internal void Write(string folder, string name, int index, Action<int, string> saveDisk,
                        Action<int, string> saveMemory, Func<Exception, string> diagnose, Action<string> retry)
    {
        // \u00a73.5.36: the file extension is supplied by TLX. F-235 requires an absolute
        // directory here even if PutSaveInfo was supplied before scanning.
        string absoluteBaseName = Path.GetFullPath(Path.Combine(folder, name));
        string path = absoluteBaseName + ".tif";
        if (File.Exists(path)) throw new IOException("Plik ju\u017c istnieje: " + path);
        if (!useMemory)
        {
            try { saveDisk(index, absoluteBaseName); return; }
            catch (Exception ex)
            {
                WorkerFailure worker = ex as WorkerFailure;
                if (!(ex is COMException) && (worker == null || worker.Operation != (int)WORKER_THREAD_OPERATION_000.WTO_SaveError)) throw;
                string diagnostic = diagnose(ex);
                if (!IsPathFormError(diagnostic) || File.Exists(path)) throw new BufferedSaveFailure(diagnostic, ex);
                retry(diagnostic);
                useMemory = true;
            }
        }
        saveMemory(index, path);
    }

    private static bool IsPathFormError(string diagnostic)
    {
        if (!Regex.IsMatch(diagnostic, @"\[INT_IID_ISavePictures,\s*117\]|\bEC_CreateDirectoryInvalidForm\s*\(117\)")) return false;
        // Inspect only the failing call's OEM error records. Old log files may
        // contain path errors from an unrelated run or additional disk/USB errors.
        bool found = false;
        foreach (Match m in Regex.Matches(diagnostic, @"\bEC_[A-Za-z0-9_]+"))
        {
            if (m.Value == "EC_CreateDirectoryInvalidForm") found = true;
            else if (m.Value != "EC_PreviousError") return false;
        }
        return found;
    }
}

// DIB_8 with SAV_FileHeader: standard Windows bitmap. The SDK performs its
// laboratory color and rotation operations before it returns this BGR image.
internal static class LabDibTiff
{
    internal static void Convert(IntPtr buffer, long bytes, string path)
    {
        if (bytes < 40) throw InvalidDib();
        bool fileHeader = Marshal.ReadInt16(buffer) == 0x4D42;
        int info = fileHeader ? 14 : 0;
        if (bytes < info + 40) throw InvalidDib();
        int header = Marshal.ReadInt32(buffer, info);
        if (header != 40 && header != 108 && header != 124) throw InvalidDib();
        if (info + header > bytes) throw InvalidDib();
        int width = Marshal.ReadInt32(buffer, info + 4), signedHeight = Marshal.ReadInt32(buffer, info + 8);
        int height = checked((int)Math.Abs((long)signedHeight));
        if (width <= 0 || height <= 0 || Marshal.ReadInt16(buffer, info + 12) != 1 ||
            Marshal.ReadInt16(buffer, info + 14) != 24 || Marshal.ReadInt32(buffer, info + 16) != 0) throw InvalidDib();
        uint palette = unchecked((uint)Marshal.ReadInt32(buffer, info + 32));
        long minimumStart = info + header + 4L * palette;
        long start = fileHeader ? unchecked((uint)Marshal.ReadInt32(buffer, 10)) : minimumStart;
        long stride = ((width * 3L + 3) / 4) * 4;
        if (start < minimumStart || start > bytes || stride > (bytes - start) / height ||
            start + stride * height > Int32.MaxValue) throw InvalidDib();
        long logicalEnd = start + stride * height;
        uint fileSize = fileHeader ? unchecked((uint)Marshal.ReadInt32(buffer, 2)) : 0;
        uint imageSize = unchecked((uint)Marshal.ReadInt32(buffer, info + 20));
        if ((fileSize != 0 && (fileSize < logicalEnd || fileSize > bytes)) ||
            (imageSize != 0 && (imageSize < stride * height || imageSize > bytes - start))) throw InvalidDib();

        int rowBytes = checked(width * 3);
        byte[] row = new byte[rowBytes];
        string partial = path + ".partial";
        using (var w = new BinaryWriter(new FileStream(partial, FileMode.CreateNew, FileAccess.Write)))
        {
            const ushort entries = 13;
            const uint bitsAt = 8 + 2 + entries * 12 + 4, dpiAt = bitsAt + 6, imageAt = dpiAt + 8;
            w.Write((ushort)0x4949); w.Write((ushort)42); w.Write(8u); w.Write(entries);
            LinearTiff.Entry(w, 256, 4, 1, (uint)width);
            LinearTiff.Entry(w, 257, 4, 1, (uint)height);
            LinearTiff.Entry(w, 258, 3, 3, bitsAt);
            LinearTiff.Entry(w, 259, 3, 1, 1);
            LinearTiff.Entry(w, 262, 3, 1, 2);
            LinearTiff.Entry(w, 273, 4, 1, imageAt);
            LinearTiff.Entry(w, 277, 3, 1, 3);
            LinearTiff.Entry(w, 278, 4, 1, (uint)height);
            LinearTiff.Entry(w, 279, 4, 1, (uint)checked(rowBytes * height));
            LinearTiff.Entry(w, 282, 5, 1, dpiAt);
            LinearTiff.Entry(w, 283, 5, 1, dpiAt);
            LinearTiff.Entry(w, 284, 3, 1, 1);
            LinearTiff.Entry(w, 296, 3, 1, 2);
            w.Write(0u); w.Write((ushort)8); w.Write((ushort)8); w.Write((ushort)8);
            w.Write(300u); w.Write(1u);
            for (int y = 0; y < height; y++)
            {
                int sourceY = signedHeight < 0 ? y : height - 1 - y;
                Marshal.Copy(IntPtr.Add(buffer, (int)(start + sourceY * stride)), row, 0, rowBytes);
                for (int x = 0; x < row.Length; x += 3)
                {
                    byte blue = row[x]; row[x] = row[x + 2]; row[x + 2] = blue;
                }
                w.Write(row);
            }
        }
        SavedTiff.Verify(partial);
        File.Move(partial, path);
    }

    private static InvalidDataException InvalidDib()
    {
        return new InvalidDataException("TLX: nieprawid\u0142owy nag\u0142\u00f3wek obrazu RGB 24-bit.");
    }
}

internal static class LinearTiff
{
    // The Pakon client-memory header measures bits per pixel across all planes.
    // Emit a conventional uncompressed chunky TIFF while preserving every sample.
    internal static string Convert(IntPtr buffer, long bytes, string path)
    {
        int header = Marshal.ReadInt32(buffer, 0), width = Marshal.ReadInt32(buffer, 4);
        int height = Marshal.ReadInt32(buffer, 8), bits = Marshal.ReadInt32(buffer, 12);
        if (header != 16 || width <= 0 || height <= 0 || (bits != 16 && bits != 48 && bits != 64) ||
            (long)width * height > (bytes - header) / (bits / 8))
            throw new InvalidDataException("Niepoprawny nagłówek liniowego obrazu TLX.");
        var data = IntPtr.Add(buffer, header);
        Write(path, data, width, height, bits == 16 ? 1 : 3);
        if (bits != 64) return null;
        string ir = Path.ChangeExtension(path, ".ir.tif");
        Write(ir, IntPtr.Add(data, checked(width * height * 6)), width, height, 1);
        return Path.GetFileName(ir);
    }

    internal static void Entry(BinaryWriter w, ushort tag, ushort type, uint count, uint value)
    {
        w.Write(tag); w.Write(type); w.Write(count); w.Write(value);
    }

    private static void Write(string path, IntPtr data, int width, int height, int channels)
    {
        const int entries = 10;
        uint afterIfd = 8 + 2 + entries * 12 + 4;
        uint imageAt = afterIfd + (channels == 3 ? 6u : 0u);
        int rowBytes = checked(width * 2);
        int planeBytes = checked(rowBytes * height);
        byte[] plane = new byte[rowBytes], row = new byte[checked(rowBytes * channels)];
        using (var w = new BinaryWriter(new FileStream(path + ".partial", FileMode.CreateNew, FileAccess.Write)))
        {
            w.Write((ushort)0x4949); w.Write((ushort)42); w.Write(8u); w.Write((ushort)entries);
            Entry(w, 256, 4, 1, (uint)width);
            Entry(w, 257, 4, 1, (uint)height);
            Entry(w, 258, 3, (uint)channels, channels == 3 ? afterIfd : 16u);
            Entry(w, 259, 3, 1, 1);
            Entry(w, 262, 3, 1, channels == 3 ? 2u : 1u);
            Entry(w, 273, 4, 1, imageAt);
            Entry(w, 277, 3, 1, (uint)channels);
            Entry(w, 278, 4, 1, (uint)height);
            Entry(w, 279, 4, 1, (uint)checked(planeBytes * channels));
            Entry(w, 284, 3, 1, 1);
            w.Write(0u);
            if (channels == 3) { w.Write((ushort)16); w.Write((ushort)16); w.Write((ushort)16); }
            for (int y = 0; y < height; y++)
            {
                for (int c = 0; c < channels; c++)
                {
                    Marshal.Copy(IntPtr.Add(data, c * planeBytes + y * rowBytes), plane, 0, rowBytes);
                    for (int x = 0; x < width; x++)
                    {
                        int dest = (x * channels + c) * 2;
                        row[dest] = plane[2*x]; row[dest + 1] = plane[2*x + 1];
                    }
                }
                w.Write(row);
            }
        }
        File.Move(path + ".partial", path);
    }

    internal static void Test(string path)
    {
        int[] header = {16, 2, 2, 64};
        short[] values = {1, 2, 3, 511, 300, 301, 302, 303, 1024, 1025, 1026, 1027, 4092, 4093, 4094, 4095};
        IntPtr b = Marshal.AllocHGlobal(48);
        try { Marshal.Copy(header, 0, b, 4); Marshal.Copy(values, 0, IntPtr.Add(b, 16), 16); Convert(b, 48, path); }
        finally { Marshal.FreeHGlobal(b); }
    }
}
