using System;
using System.IO;
using System.Runtime.InteropServices;
using TLXLib;

// Exercise the same export dispatcher that Device.Save uses, without constructing
// TLX or touching a scan group. Indices 0 and 1 belong to one synthetic roll.
internal class DirectBufferedSaveProbe
{
    const string Logged117 = "[INT_IID_ISavePictures, 117] CN_CiPicture FN_bSaveToFile EC_CreateDirectoryInvalidForm (117) 0 n001";
    private static void Assert(bool value, string what) { if (!value) throw new Exception(what); }

    static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        try { Run(args[0]); Console.WriteLine("Buffered save verified"); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }

    private static void Run(string folder)
    {
        int disks = 0, memories = 0, notices = 0;
        var path = Path.Combine(folder, "n001");
        var save = new BufferedLabSave();
        Action<int, string> disk = delegate(int index, string actual) {
            disks++;
            Assert(index == 0 && actual == path && Path.IsPathRooted(actual) && Path.GetExtension(actual) == "",
                   "Disk path must be absolute, without extension");
            throw new WorkerFailure((int)WORKER_THREAD_OPERATION_000.WTO_SaveError, 3000);
        };
        Action<int, string> memory = delegate(int index, string actual) {
            Assert(index == memories && actual == Path.Combine(folder, "n00" + (index + 1) + ".tif"), "Buffered index or output path changed");
            memories++;
        };
        Action<string> retry = delegate(string diagnostic) { notices++; Assert(diagnostic == Logged117, "Lost diagnostic"); };
        save.Write(folder, "n001", 0, disk, memory, e => Logged117, retry);
        save.Write(folder, "n002", 1, disk, memory, e => Logged117, retry);
        Assert(disks == 1 && memories == 2 && notices == 1, "Repeated rejected disk save or duplicated a frame");

        foreach (var diag in new[] { "EC_WIN_FileRead", "EC_CreateDirectoryInvalidForm (7)", Logged117 + " EC_WIN_WriteFile" })
        {
            bool refused = false;
            try { new BufferedLabSave().Write(folder, "n001", 0, disk, memory, e => diag, retry); }
            catch (BufferedSaveFailure ex) { refused = ex.Message == diag; }
            Assert(refused, "Unrelated driver error swallowed");
        }
        try {
            new BufferedLabSave().Write(folder, "n001", 0, (i, p) => { throw new IOException("disk full"); }, memory, e => Logged117, retry);
            throw new Exception("Managed disk error swallowed");
        } catch (IOException ex) { Assert(ex.Message == "disk full", "Wrong I/O error"); }

        try {
            new BufferedLabSave().Write(folder, "n001", 0, (i, p) => { throw new OperationCanceledException(); }, memory, e => Logged117, retry);
            throw new Exception("Cancelled export swallowed");
        } catch (OperationCanceledException) { }
        try {
            new BufferedLabSave().Write(folder, "n001", 0,
                (i,p) => { File.WriteAllText(p + ".tif", "partial"); throw new COMException(); },
                memory, e => Logged117, retry);
            throw new Exception("Attempted to overwrite a file created by TLX during failure");
        } catch (BufferedSaveFailure) { Assert(File.ReadAllText(path + ".tif") == "partial", "Existing output overwritten"); }
        Assert(memories == 2 && notices == 1, "Unexpected recovery of an unrelated failure");
    }
}
