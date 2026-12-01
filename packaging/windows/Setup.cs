using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Pracownia Pakon Setup")]
[assembly: AssemblyProduct("Pracownia Pakon")]
[assembly: AssemblyVersion("1.5.2.0")]
[assembly: AssemblyFileVersion("1.5.2.0")]

internal static class Setup
{
    internal const string Title = "Pracownia Pakon";
    private const int Cancelled = 1602;
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool IsWow64Process2(IntPtr process, out ushort emulated, out ushort native);
    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    private static extern int MsiQueryProductState(string product);
    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    private static extern uint MsiGetProductInfo(string product, string property, StringBuilder value, ref uint length);

    internal static string ElevationArguments(bool appOnly)
    {
        return "--install " + (appOnly ? "--app-only" : "--full") + " --lang " + Lang.Code;
    }

    internal static bool Mode(string[] args, bool installed)
    {
        bool appOnly = args.Length < 2 ? installed : args[1] == "--app-only";
        if (appOnly && !installed) throw new InvalidOperationException(Lang.T("needInstalled"));
        return appOnly;
    }

    internal static bool ParseLanguage(ref string[] args)
    {
        int index = Array.IndexOf(args, "--lang");
        if (index < 0) return Lang.Select(Lang.Code);
        if (index + 2 != args.Length || !Lang.Select(args[index + 1])) return false;
        Array.Resize(ref args, index);
        return true;
    }

    private static Version InstalledVersion()
    {
        if (MsiQueryProductState(AppProduct.Code) != 5) return null;
        uint length = 256;
        var buffer = new StringBuilder((int)length);
        Version version;
        uint result = MsiGetProductInfo(AppProduct.Code, "VersionString", buffer, ref length);
        if (result != 0 || !Version.TryParse(buffer.ToString(), out version))
            throw new InvalidOperationException(Lang.T("versionUnknown", result != 0 ? result : 13U));
        return version;
    }

    internal static string ReinstallArguments(Version found)
    {
        if (found == null) return "";
        if (found > new Version(AppProduct.Version)) throw new InvalidOperationException(Lang.T("newer", found));
        // v recaches the MSI; a replaces every app-owned file, including unversioned documentation.
        return " REINSTALL=ALL REINSTALLMODE=vamus";
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (!ParseLanguage(ref args)) return 87;
        bool verify = args.Length == 1 && args[0] == "--verify";
        bool layout = args.Length == 2 && args[0] == "--layout";
        try
        {
            if (verify) { Payload.Read(null); return 0; }
            if (layout)
            {
                string dest = Path.GetFullPath(args[1]);
                if (Directory.Exists(dest) || File.Exists(dest))
                    throw new IOException(Lang.T("newFolder"));
                Directory.CreateDirectory(dest);
                Payload.Read(dest);
                return 0;
            }
            bool install = (args.Length == 1 || (args.Length == 2 && (args[1] == "--app-only" || args[1] == "--full")))
                           && args[0] == "--install";
            if (!install && args.Length != 0) return 87;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            bool installed = MsiQueryProductState(AppProduct.Code) == 5;
            bool appOnly = Mode(args, installed);
            if (!install)
            {
                using (var welcome = new Welcome(installed))
                {
                    if (welcome.ShowDialog() != DialogResult.OK) return Cancelled;
                    appOnly = welcome.AppOnly;
                }
            }
            ushort native, emulated;
            if (Environment.OSVersion.Version.Build < 19041 ||
                !IsWow64Process2(Process.GetCurrentProcess().Handle, out emulated, out native) || native != 0x8664)
                throw new PlatformNotSupportedException(Lang.T("platform"));
            if (!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator))
            {
                var start = new ProcessStartInfo(Application.ExecutablePath, ElevationArguments(appOnly));
                start.UseShellExecute = true;
                start.Verb = "runas";
                try { using (Process child = Process.Start(start)) { child.WaitForExit(); return child.ExitCode; } }
                catch (Win32Exception error) { if (error.NativeErrorCode == 1223) return Cancelled; throw; }
            }
            bool acquired;
            using (var gate = new Mutex(true, @"Global\PracowniaPakon-Installer-169D7C2C", out acquired))
            {
                if (!acquired) throw new InvalidOperationException(Lang.T("busy"));
                using (var form = new InstallationWindow(appOnly)) { Application.Run(form); return form.Result; }
            }
        }
        catch (Exception error)
        {
            if (!verify && !layout) MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            else Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    internal static bool RunTool(string name, string args, Action<string> log, bool stagedDrivers = false)
    {
        string exe = Path.Combine(Environment.SystemDirectory, name);
        var info = new ProcessStartInfo(exe, args);
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        using (var proc = new Process())
        {
            proc.StartInfo = info;
            proc.Start();
            var stderr = proc.StandardError.ReadToEndAsync();
            string stdout = proc.StandardOutput.ReadToEnd();
            proc.WaitForExit();
            if (stdout.Trim().Length != 0) log(stdout.Trim());
            if (stderr.Result.Trim().Length != 0) log(stderr.Result.Trim());
            if (proc.ExitCode == 3010 || proc.ExitCode == 1641) return true;
            if (stagedDrivers && proc.ExitCode == 259)
            {
                log(Lang.T("staged"));
                return false;
            }
            if (proc.ExitCode != 0) throw new InvalidOperationException(Lang.T("toolExit", name, proc.ExitCode));
            return false;
        }
    }

    internal static string[] ClientsToClose(bool appOnly)
    {
        if (appOnly) return new string[] { "Pracownia Pakon" };
        return new string[] { "TLXClientDemo", "scanner_tlx", "PTS", "PTS-x86", "Pracownia Pakon" };
    }

    internal static bool Install(Action<string> log, string store, string logPrefix, bool appOnly)
    {
        Version found = InstalledVersion();
        if (appOnly && found == null) throw new InvalidOperationException(Lang.T("needInstalled"));
        string repair = ReinstallArguments(found);
        foreach (string client in ClientsToClose(appOnly))
            if (Process.GetProcessesByName(client).Length != 0)
                throw new InvalidOperationException(Lang.T("closeClient", client));
        return InstallMedia(log, store, logPrefix, appOnly, repair, InstallScanner,
                            delegate(string args, Action<string> write) { return RunTool("msiexec.exe", args, write); });
    }

    private static bool InstallScanner(string work, Action<string> log)
    {
        log(Lang.T("prepareTlx"));
        Oem.Install(work, log);
        string usb = Path.Combine(work, "usb");
        bool restart = false;
        foreach (string model in new string[] { "F135", "F235", "F335" })
        {
            log(Lang.T("addDriver", model));
            string inf = Path.Combine(usb, model, model + ".inf");
            restart |= RunTool("pnputil.exe", "/add-driver \"" + inf + "\"", log);
        }
        // Let Plug and Play select the driver for the shared cold USB ID.
        return RunTool("pnputil.exe", "/add-driver \"" + Path.Combine(usb, "*.inf") + "\" /subdirs /install", log, true) || restart;
    }

    internal static bool InstallMedia(Action<string> log, string store, string logPrefix, bool appOnly, string repair,
                                      Func<string, Action<string>, bool> scanner, Func<string, Action<string>, bool> runMsi)
    {
        string work = Path.Combine(store, "tmp-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(work);
        try
        {
            log(Lang.T("hashing"));
            int files = Payload.Read(work, appOnly);
            log(Lang.T("checked", files));
            bool restart = !appOnly && scanner(work, log);
            log(Lang.T("appInstall"));
            string incoming = Path.Combine(work, @"app\Pracownia.msi");
            string versionFolder = Path.Combine(store, AppProduct.Version);
            Directory.CreateDirectory(versionFolder);
            string saved = Path.Combine(versionFolder, "Pracownia.msi");
            if (File.Exists(saved)) File.Replace(incoming, saved, null);
            else File.Move(incoming, saved);
            restart |= runMsi("/i \"" + saved + "\" /qn /norestart" + repair + " /L*v \"" + logPrefix + "-MSI.log\"", log);
            return restart;
        }
        finally
        {
            try { Directory.Delete(work, true); }
            catch (IOException) { log(Lang.T("keptTemp", work)); }
            catch (UnauthorizedAccessException) { log(Lang.T("keptTemp", work)); }
        }
    }
}

internal sealed class Welcome : Form
{
    private readonly Label heading = new Label();
    private readonly Label language = new Label();
    private readonly ComboBox languages = new ComboBox();
    private readonly Label includes = new Label();
    private readonly Label connect = new Label();
    private readonly LinkLabel terms = new LinkLabel();
    private readonly Button start = new Button();
    private readonly Button cancel = new Button();
    private readonly RadioButton application = new RadioButton();
    private readonly RadioButton full = new RadioButton();
    internal bool AppOnly { get { return application.Checked; } }

    internal Welcome(bool installed)
    {
        Font = new Font("Segoe UI", 10);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96, 96);
        int extra = installed ? 72 : 0;
        ClientSize = new Size(620, 327 + extra);
        heading.Font = new Font(Font.FontFamily, 16, FontStyle.Bold);
        heading.SetBounds(20, 15, 580, 40);
        language.SetBounds(22, 65, 260, 26);
        languages.SetBounds(290, 59, 207, 34);
        languages.DropDownStyle = ComboBoxStyle.DropDownList;
        languages.Items.AddRange(Lang.Names);
        languages.SelectedIndex = Array.IndexOf(Lang.Codes, Lang.Code);
        languages.SelectedIndexChanged += delegate {
            Lang.Select(Lang.Codes[languages.SelectedIndex]);
            ApplyTexts();
        };
        if (installed)
        {
            application.SetBounds(22, 101, 572, 29);
            full.SetBounds(22, 132, 572, 29);
            Controls.AddRange(new Control[] { application, full });
            application.Checked = true;
            application.CheckedChanged += delegate { ApplyTexts(); };
        }
        includes.SetBounds(22, 110 + extra, 572, 48);
        connect.SetBounds(22, 168 + extra, 572, 62);
        terms.SetBounds(22, 237 + extra, 572, 30);
        terms.LinkClicked += delegate { ShowLicense(); };
        start.SetBounds(357, 276 + extra, 115, 34);
        cancel.SetBounds(481, 276 + extra, 115, 34);
        start.DialogResult = DialogResult.OK;
        cancel.DialogResult = DialogResult.Cancel;
        Controls.AddRange(new Control[] { heading, language, languages, includes, connect, terms, start, cancel });
        AcceptButton = start;
        CancelButton = cancel;
        ApplyTexts();
    }

    private void ApplyTexts()
    {
        Text = Lang.T("title");
        heading.Text = Lang.T("welcome");
        language.Text = Lang.T("language");
        languages.AccessibleName = language.Text;
        application.Text = Lang.T("appOnly");
        full.Text = Lang.T("full");
        includes.Text = Lang.T(AppOnly ? "appScope" : "includes");
        connect.Text = Lang.T(AppOnly ? "updateHint" : "connectLater");
        terms.Text = Lang.T("licenseLink");
        start.Text = Lang.T(AppOnly ? "update" : "install");
        cancel.Text = Lang.T("cancel");
    }

    private void ShowLicense()
    {
        using (var dialog = new Form { Text = Lang.T("licenseTitle"), StartPosition = FormStartPosition.CenterParent, Size = new Size(650, 540) })
        using (var box = new RichTextBox { ReadOnly = true, Dock = DockStyle.Fill, DetectUrls = false })
        using (Stream data = Assembly.GetExecutingAssembly().GetManifestResourceStream("Pakon.License"))
        {
            try { box.LoadFile(data, RichTextBoxStreamType.RichText); }
            catch (ArgumentException) { data.Position = 0; using (var reader = new StreamReader(data)) box.Text = reader.ReadToEnd(); }
            dialog.Controls.Add(box); dialog.ShowDialog(this);
        }
    }
}

internal sealed class InstallationWindow : Form
{
    internal int Result = 1;
    private readonly TextBox details;
    private readonly Label heading;
    private readonly Button close;
    private bool finished;

    private readonly bool appOnly;
    internal InstallationWindow(bool applicationOnly)
    {
        appOnly = applicationOnly;
        Text = Lang.T("title");
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 10);
        ClientSize = new Size(610, 375);
        MinimumSize = new Size(570, 360);
        heading = new Label { Text = Lang.T(appOnly ? "updating" : "installing"), Location = new Point(17, 15), Size = new Size(575, 42),
                              Font = new Font(Font.FontFamily, 13, FontStyle.Bold),
                              Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
        details = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Location = new Point(18, 60),
                                Size = new Size(574, 245), Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom };
        close = new Button { Text = Lang.T("close"), Enabled = false, Location = new Point(480, 325), Size = new Size(110, 31),
                             Anchor = AnchorStyles.Right | AnchorStyles.Bottom };
        close.Click += delegate { Close(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { if (!finished && e.CloseReason == CloseReason.UserClosing) e.Cancel = true; };
        Controls.Add(heading); Controls.Add(details); Controls.Add(close);
        Shown += delegate { new Thread(DoInstall) { IsBackground = true }.Start(); };
    }

    private void DoInstall()
    {
        string status;
        string logfile = null;
        try
        {
            string store = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Instalator Pracowni Pakon");
            Directory.CreateDirectory(store);
            string prefix = Path.Combine(store, "Instalacja-" + DateTime.Now.ToString("yyyyMMdd-HHmmss"));
            logfile = prefix + ".log";
            using (var journal = new StreamWriter(logfile, true, System.Text.Encoding.UTF8))
            {
                Action<string> log = delegate(string s) {
                    journal.WriteLine(DateTime.Now.ToString("HH:mm:ss") + " " + s); journal.Flush();
                    BeginInvoke(new Action(delegate { details.AppendText(s + Environment.NewLine); }));
                };
                try
                {
                    bool reboot = Setup.Install(log, store, prefix, appOnly);
                    if (appOnly) log(Lang.T(reboot ? "doneRestart" : "appReady"));
                    else log(Lang.T(reboot ? "rebootTip" : "launchTip"));
                    status = reboot ? Lang.T("doneRestart") : Lang.T("done");
                    Result = reboot ? 3010 : 0;
                }
                catch (Exception e) { log(e.ToString()); throw; }
            }
        }
        catch (Exception e) { status = Lang.T("failed"); BeginInvoke(new Action(delegate { details.AppendText(e.Message + Environment.NewLine); })); }
        BeginInvoke(new Action(delegate {
            if (logfile != null) details.AppendText(Lang.T("log", logfile) + Environment.NewLine);
            heading.Text = status; finished = true; close.Enabled = true; close.Focus();
        }));
    }
}
