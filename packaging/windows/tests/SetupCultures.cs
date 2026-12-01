// Loads the built setup without entering Main or starting installation.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal static class SetupCultures
{
    const BindingFlags Internal = BindingFlags.Static | BindingFlags.NonPublic;
    static void Check(bool success, string reason) { if (!success) throw new Exception(reason); }
    static Form Window(Assembly a, string type, bool flag)
    {
        return (Form)Activator.CreateInstance(a.GetType(type, true), BindingFlags.Instance | BindingFlags.NonPublic,
            null, new object[] { flag }, CultureInfo.InvariantCulture);
    }
    static string Slots(string text)
    {
        return String.Join(",", Regex.Matches(text, @"\{[0-9]+\}").Cast<Match>().Select(m => m.Value).OrderBy(s => s));
    }

    [STAThread]
    internal static int Main(string[] args)
    {
        Assembly a = Assembly.LoadFrom(Path.GetFullPath(args[0]));
        var lang = a.GetType("Lang", true);
        var setup = a.GetType("Setup", true);
        var product = a.GetType("AppProduct", true);
        Check(a.GetName().Version == new Version("1.5.4.0"), "assembly version");
        Check((string)product.GetField("Version", Internal).GetRawConstantValue() == "1.5.4", "ProductVersion");
        var columns = new Dictionary<string, string[]>();
        using (var stream = a.GetManifestResourceStream("Pakon.Languages"))
        using (var reader = new StreamReader(stream, Encoding.UTF8, true))
        {
            Check(reader.ReadLine() == "key\tpl\ten\tde\tes\tnl\tfr", "language header");
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                var cells = line.Split('\t');
                Check(cells.Length == 7 && cells.All(s => s.Trim() != ""), line);
                Check(cells.Skip(1).All(s => Slots(s) == Slots(cells[1])), "placeholders: " + cells[0]);
                columns.Add(cells[0], cells);
            }
        }
        string[] locales = { "pl-PL", "en-CA", "de-AT", "es-MX", "nl-BE", "fr-CA" };
        string[] names = { "Polski", "English", "Deutsch", "Español", "Nederlands", "Français" };
        string[] install = { "Instaluj", "Install", "Installieren", "Instalar", "Installeren", "Installer" };
        string[] cancel = { "Anuluj", "Cancel", "Abbrechen", "Cancelar", "Annuleren", "Annuler" };
        Func<string,object[],string> trans = (key, values) => (string)lang.GetMethod("T", Internal).Invoke(null, new object[] { key, values });
        var detect = lang.GetMethod("OSIndex", Internal);
        Check((int)detect.Invoke(null, new object[] { new CultureInfo("ja-JP") }) == 1, "unsupported OS language");
        using (var welcome = Window(a, "Welcome", false))
        {
            var combo = welcome.Controls.OfType<ComboBox>().Single();
            Check(combo.Items.Cast<string>().SequenceEqual(names), "endonyms");
            for (int i = 0; i < locales.Length; i++)
            {
                var culture = new CultureInfo(locales[i]);
                string code = culture.TwoLetterISOLanguageName;
                Check((int)detect.Invoke(null, new object[] { culture }) == i, locales[i]);
                combo.SelectedIndex = i;
                Check((string)lang.GetProperty("Code", Internal).GetValue(null, null) == code, "selection");
                Check(welcome.Text == columns["title"][i+1], "title");
                Check(((Button)welcome.AcceptButton).Text == install[i], "install");
                Check(((Button)welcome.CancelButton).Text == cancel[i], "cancel");
                foreach (var label in welcome.Controls.OfType<Label>())
                {
                    var size = TextRenderer.MeasureText(label.Text, label.Font,
                        new Size(label.Width, 400), TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
                    Check(size.Height <= label.Height && size.Width <= label.Width, "clipped text: " + label.Text);
                }
                foreach (string key in new string[] { "language", "includes", "connectLater", "welcome", "licenseLink" })
                    Check(welcome.Controls.Cast<Control>().Any(c => c.Text == columns[key][i+1]), key);
                foreach (var line in columns)
                {
                    object[] values = { "F-235", 1603 };
                    Check(trans(line.Key, values) == String.Format(line.Value[i+1], values), line.Key);
                }
                // Construct only: showing the progress form would begin installation.
                using (var progress = Window(a, "InstallationWindow", false))
                {
                    Check(progress.Text == welcome.Text, "progress title");
                    Check(progress.Controls.OfType<Button>().Single().Text == columns["close"][i+1], "close");
                    Check(progress.Controls.OfType<Label>().Single().Text == columns["installing"][i+1], "progress caption");
                }
                using (var existing = Window(a, "Welcome", true))
                {
                    var choices = existing.Controls.OfType<RadioButton>().ToArray();
                    var update = choices.Single(b => b.Text == columns["appOnly"][i+1]);
                    var full = choices.Single(b => b.Text == columns["full"][i+1]);
                    Check(update.Checked && !full.Checked, "existing machine must default to app only");
                    foreach (var choice in choices)
                        Check(TextRenderer.MeasureText(choice.Text, choice.Font).Width + 26 <= choice.Width, "clipped mode " + choice.Text);
                    Check(((Button)existing.AcceptButton).Text == columns["update"][i+1], "update button");
                    full.Checked = true;
                    Check(!update.Checked && ((Button)existing.AcceptButton).Text == install[i], "explicit full install");
                    update.Checked = true;
                    Check(existing.Controls.OfType<Label>().Any(l => l.Text == columns["updateHint"][i+1]), "OEM may stay open");
                }
                foreach (bool appOnly in new[] { true, false })
                {
                    using (var progress = Window(a, "InstallationWindow", appOnly))
                        Check(progress.Controls.OfType<Label>().Single().Text == columns[appOnly ? "updating" : "installing"][i+1], "progress caption");
                    string mode = appOnly ? "--app-only" : "--full";
                    string elevation = (string)setup.GetMethod("ElevationArguments", Internal).Invoke(null, new object[] { appOnly });
                    Check(elevation == "--install " + mode + " --lang " + code, "elevation");
                    object[] command = { elevation.Split(' ') };
                    lang.GetMethod("Select", Internal).Invoke(null, new object[] { i == 0 ? "en" : "pl" });
                    Check((bool)setup.GetMethod("ParseLanguage", Internal).Invoke(null, command)
                        && ((string[])command[0]).SequenceEqual(new[] { "--install", mode })
                        && (string)lang.GetProperty("Code", Internal).GetValue(null, null) == code, "elevated language");
                    Check((bool)setup.GetMethod("Mode", Internal).Invoke(null, new object[] { command[0], true }) == appOnly, "elevated mode");
                }
                var repair = setup.GetMethod("ReinstallArguments", Internal);
                Check((string)repair.Invoke(null, new object[] { null }) == "", "new install");
                foreach (string old in new[] { "1.3.0", "1.4.0", "1.5.0", "1.5.1", "1.5.2", "1.5.3", "1.5.4" })
                    Check((string)repair.Invoke(null, new object[] { new Version(old) }) == " REINSTALL=ALL REINSTALLMODE=vamus", "minor update/repair");
                try { repair.Invoke(null, new object[] { new Version("1.6.0") }); throw new Exception("downgrade allowed"); }
                catch (TargetInvocationException e) { Check(e.InnerException.Message == String.Format(columns["newer"][i+1], "1.6.0"), "downgrade"); }
                Console.WriteLine("{0}: welcome, geometry, UAC, driver/OEM errors, {1} entries, MSI upgrade [OK]", locales[i], columns.Count);
            }
        }
        var clients = setup.GetMethod("ClientsToClose", Internal);
        Check(((string[])clients.Invoke(null, new object[] { true })).SequenceEqual(new[] { "Pracownia Pakon" }), "app-only process guard");
        Check(((string[])clients.Invoke(null, new object[] { false })).Contains("TLXClientDemo"), "full install process guard");
        foreach (bool wasInstalled in new[] { true, false })
            Check((bool)setup.GetMethod("Mode", Internal).Invoke(null, new object[] { new string[0], wasInstalled }) == wasInstalled, "default mode");
        try { setup.GetMethod("Mode", Internal).Invoke(null, new object[] { new[] { "--install", "--app-only" }, false }); throw new Exception("missing installation accepted"); }
        catch (TargetInvocationException e) { Check(e.InnerException.Message == trans("needInstalled", new object[0]), "guard: no existing MSI"); }
        foreach (bool appOnly in new[] { true, false })
        {
            string scratch = Path.Combine(args[1], appOnly ? "update" : "full");
            string saved = Path.Combine(scratch, "1.5.4", "Pracownia.msi");
            string prefix = Path.Combine(scratch, "journal");
            string repair = " REINSTALL=ALL REINSTALLMODE=vamus";
            bool scannerCalled = false, msiCalled = false;
            Action<string> log = delegate {};
            Func<string,Action<string>,bool> scanner = delegate(string media, Action<string> output) {
                Check(!appOnly && File.Exists(Path.Combine(media, @"usb\F235\F235.inf")), "driver installation during application update");
                scannerCalled = true;
                return true;
            };
            Func<string,Action<string>,bool> msi = delegate(string arguments, Action<string> output) {
                Check(File.Exists(saved), "durable source");
                Check(arguments == "/i \"" + saved + "\" /qn /norestart" + repair + " /L*v \"" + prefix + "-MSI.log\"", "MSI arguments");
                string work = Directory.GetDirectories(scratch, "tmp-*").Single();
                Check(Directory.Exists(Path.Combine(work, "oem")) == !appOnly && Directory.Exists(Path.Combine(work, "usb")) == !appOnly, "component extraction scope");
                msiCalled = true;
                return false;
            };
            bool reboot = (bool)setup.GetMethod("InstallMedia", Internal).Invoke(null,
                new object[] { log, scratch, prefix, appOnly, repair, scanner, msi });
            Check(scannerCalled == !appOnly && msiCalled && reboot == !appOnly, "driver / MSI dispatch");
            Check(Directory.GetDirectories(scratch, "tmp-*").Length == 0 && File.Exists(saved), "persistent MSI");
        }
        Console.WriteLine("Real full and app-only extraction; MSI command captured; scanner/COM/driver callback skipped for update; cache retained [OK]");
        return 0;
    }
}
