using System;
using System.Collections.Generic;
using TLXLib;

// Exercise the actual timed policy with a fake clock and a recorder instead of an OEM object.
internal static class DirectLampProbe
{
    static int Main()
    {
        try { Verify(); Console.WriteLine("Passed lamp policy without hardware"); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }

    static void Check(bool ok, string meaning) { if (!ok) throw new Exception(meaning); }

    static void Verify()
    {
        long now = 100;
        var levels = new List<int>();
        var status = new List<string>();
        int simulateFailure = 0;
        var lamp = new LampHold(delegate(int level) {
            levels.Add(level);
            if (level == simulateFailure) throw new InvalidOperationException("test driver error");
        }, delegate(string code, string text, bool warn) {
            status.Add(code + (warn ? "!" : ""));
        }, delegate { return now; });
        int lampOn = (int)FILM_COLOR_000.FILM_COLOR_NEGATIVE;
        int standby = (int)FILM_COLOR_000.FILM_COLOR_LAMP_STANDBY;
        int f235 = (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235;
        int f235c = (int)SCANNER_TYPE_000.SCANNER_TYPE_F_235C;
        int f135 = (int)SCANNER_TYPE_000.SCANNER_TYPE_F_135;
        int f335 = (int)SCANNER_TYPE_000.SCANNER_TYPE_F_335;
        lamp.Standby();
        lamp.AfterSave(false, f235, false);
        lamp.AfterSave(true, f135, false);
        lamp.AfterSave(true, f335, false);
        lamp.AfterSave(true, f235, true);
        Check(levels.Count == 0 && status.Count == 3, "Unsupported, inhibited and default must not issue lamp commands");
        lamp.AfterSave(true, f235, false);
        Check(levels.Count == 1 && levels[0] == lampOn && status[3] == "lamp_hold", "F235 manual scan level");
        now += 179999;
        Check(lamp.Idle(false) && levels.Count == 1, "Early dim");
        lamp.StartingScan();
        now += 1000;
        lamp.AfterSave(true, f235, false);  // simulate missing terminal callback
        Check(lamp.Idle(true) && lamp.Standby() && levels.Count == 1, "Command during unconfirmed transport");
        lamp.ScanEnded();
        lamp.AfterSave(true, f235c, false);
        now += 179999;
        Check(lamp.Idle(false) && levels.Count == 2, "Newly completed roll did not reset deadline");
        now++;
        Check(lamp.Idle(false) && levels.Count == 3 && levels[2] == standby, "Missing three-minute standby");
        lamp.Standby();
        Check(levels.Count == 3, "Duplicate dim");
        lamp.AfterSave(true, f235, false);
        Check(lamp.Idle(true) && levels[levels.Count-1] == standby, "Lamp risk while idle");
        lamp.AfterSave(true, f235, false);
        lamp.AfterSave(false, f235, false);
        Check(levels[levels.Count-1] == standby, "Opt-out did not restore standby");
        simulateFailure = lampOn;
        lamp.AfterSave(true, f235, false);
        int n = levels.Count;
        Check(status[status.Count-1] == "lamp_hold_failed!" && lamp.Standby() && levels.Count == n, "Failed acquisition claimed ownership");
        simulateFailure = 0;
        lamp.AfterSave(true, f235, false);
        simulateFailure = standby;
        now += LampHold.MaxIdleMs;
        Check(!lamp.Idle(false) && status[status.Count-1] == "lamp_standby_failed!", "Release failure swallowed");
        simulateFailure = 0;
        Check(lamp.Standby(), "Final close retry");
        int op = (int)WORKER_THREAD_OPERATION_000.WTO_HardwareError;
        int temp = (int)HARDWARE_CB_000.HARDWARE_CB_TEMP_WARNING;
        Check(LampHold.IsLampWarning(op,temp), "Temperature warning missing");
        Check(!LampHold.IsLampWarning(op,(int)HARDWARE_CB_000.HARDWARE_CB_FILM_SENSE_ENTRY), "Film entry inhibited warm hold");
        Check(LampHold.IsLampWarning(15,(int)HARDWARE_CB_APS_000.HARDWARE_CB_APS_FILM_JAM_SCAN), "APS fault ignored");
        Check(!LampHold.IsLampWarning(14,(int)HARDWARE_CB_APS_000.HARDWARE_CB_APS_CARTRIDGE_LOADED), "Loaded APS cartridge considered a fault");
        Check(!LampHold.IsLampWarning(26,temp), "Normal nonhardware progress interpreted as a fault");
        Check(!LampHold.IsLampWarning(op,unchecked((int)0x48000000)), "Real lens notice and film entry treated as a lamp fault");
        var sink = new ProgressSink();
        sink.Awake(op,temp);
        Tuple<int,int> original;
        Check(sink.LampWarningCount == 1 && sink.Events.TryTake(out original) && original.Item2==temp, "Ordinary callback was lost");
        var request = Program.Json.Deserialize<ScanRequest>("{\"keep_warm\":true}");
        Check(request.keep_warm && !Program.Json.Deserialize<ScanRequest>("{}").keep_warm, "Legacy JSON compatibility");
    }
}
