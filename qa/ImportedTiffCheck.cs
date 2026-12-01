// Attended optical-bench test. Import one generated file, then use the production Device.Save.
// This entry point has no scan, feed, movement, or eject operation.
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using TLXLib;

internal static class ImportedTiffCheck {
    const BindingFlags Internal = BindingFlags.Instance | BindingFlags.NonPublic;
    static object Call(Device d, string name, params object[] args) {
        return typeof(Device).GetMethod(name, Internal).Invoke(d,args);
    }
    [STAThread] static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        if(args.Length == 1 && args[0] == "--check-api")
            return typeof(Device).GetMethod("Save",Internal) != null && typeof(Device).GetMethod("WaitFor",Internal) != null &&
                   typeof(Device).GetMethod("SaveLabToMemory",Internal) != null ? 0 : 1;
        bool compareMemory = args.Length == 4 && args[3] == "--compare-lab-memory";
        if ((args.Length != 3 && !compareMemory) || args[0] != "--import-only") return 87;
        string scratch=Path.GetFullPath(args[1]), oem=Path.GetFullPath(args[2]);
        string file=Path.Combine(scratch,"source.tif"), dest=Path.Combine(scratch,"output");
        if(!File.Exists(file) || Directory.Exists(dest) || Path.GetFileName(scratch).IndexOf("pakon-import-qa-")!=0) return 87;
        Directory.CreateDirectory(dest);
        using(var mutex=new Mutex(false,@"Local\PakonStudio.OemAcquisition")) {
            try { if(!mutex.WaitOne(0)) throw new InvalidOperationException("Acquisition session in use."); }
            catch(AbandonedMutexException) {}
            try {
                using(var runtime=new ImagingRuntime(oem))
                using(var d=new Device()) {
                    string stage="initialize";
                    try {
                        var request=new ScanRequest {folder=dest, cancel=Path.Combine(scratch,"stop"),
                            film_type="positive",film_format="35mm",resolution=16,ice=false,output="lab"};
                        typeof(Device).GetField("active", Internal).SetValue(d,request);
                        d.Initialize();
                        var tlx=(TLXMainClass)typeof(Device).GetField("tlx", Internal).GetValue(d);
                        stage="verify empty groups";
                        int queued=0; tlx.GetRollCountScanGroup(ref queued);
                        if(queued!=0) throw new InvalidOperationException("The scan group is not empty.");
                        Call(d,"RequireEmptySaveGroup");
                        tlx.PutSaveInfo(0,0,dest+Path.DirectorySeparatorChar);
                        stage="ImportFromFile"; Program.Write("log",stage+" "+file);
                        tlx.ImportFromFile(file,0,"Pakon synthetic QA");  // bDeleteImportOnRelease = false
                        Call(d,"WaitFor",(int)WORKER_THREAD_OPERATION_000.WTO_ImportFromFileProgress,3,null);
                        tlx.GetRollCountScanGroup(ref queued);
                        if(queued!=1) throw new InvalidOperationException("Expected one imported roll.");
                        int strips=0,pictures=0,warnings=0;
                        tlx.GetPictureCountScanGroup(0,ref strips,ref pictures,ref warnings);
                        if(pictures!=1) throw new InvalidOperationException("Expected one imported picture, got "+pictures);
                        stage="move imported group";
                        tlx.MoveOldestRollToSaveGroup();
                        stage="production Device.Save"; Program.Write("log",stage);
                        Call(d,"Save",1,new List<int>{warnings});
                        SavedTiff.Verify(Path.Combine(dest,"n001.tif"));
                        if (compareMemory) {
                            stage="production SaveLabToMemory from same imported frame";
                            Program.Write("log",stage);
                            string alternate = Path.Combine(dest,"memory.tif");
                            Call(d,"SaveLabToMemory",0,alternate);
                            SavedTiff.Verify(alternate);
                        }
                        if(!File.Exists(file)) throw new InvalidDataException("Source no longer present.");
                        tlx.ReleaseSaveGroup();
                        Program.Write("done",dest);
                        return 0;
                    } catch(Exception error) {
                        Program.Write("error",stage+" — "+d.Diagnostic(error.GetBaseException())); return 1;
                    }
                }
            } finally { mutex.ReleaseMutex(); }
        }
    }
}
