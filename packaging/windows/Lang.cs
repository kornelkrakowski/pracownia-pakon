using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;

internal static class Lang
{
    internal static readonly string[] Codes = { "pl", "en", "de", "es", "nl", "fr" };
    internal static readonly string[] Names = { "Polski", "English", "Deutsch", "Español", "Nederlands", "Français" };
    private static readonly Dictionary<string,string[]> Catalog = Load();
    private static int selected = OSIndex(CultureInfo.CurrentUICulture);

    internal static int OSIndex(CultureInfo culture)
    {
        int index = Array.IndexOf(Codes, culture.TwoLetterISOLanguageName);
        return index < 0 ? Array.IndexOf(Codes, "en") : index;
    }

    private static Dictionary<string,string[]> Load()
    {
        var result = new Dictionary<string,string[]>(StringComparer.Ordinal);
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Pakon.Languages"))
        using (var reader = new StreamReader(stream, Encoding.UTF8, true))
        {
            if (reader.ReadLine() != "key\t" + String.Join("\t", Codes)) throw new InvalidDataException("Invalid language catalog.");
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                if (line.Length == 0) continue;
                string[] fields = line.Split('\t');
                if (fields.Length != Codes.Length + 1 || Array.IndexOf(fields, "") >= 0)
                    throw new InvalidDataException("Invalid language catalog row.");
                result.Add(fields[0], fields);
            }
        }
        return result;
    }

    internal static string Code { get { return Codes[selected]; } }

    internal static bool Select(string code)
    {
        int index = Array.IndexOf(Codes, code);
        if (index < 0) return false;
        selected = index;
        CultureInfo ui = CultureInfo.GetCultureInfo(code);
        Thread.CurrentThread.CurrentUICulture = ui;
        CultureInfo.DefaultThreadCurrentUICulture = ui;
        return true;
    }

    internal static string T(string key, params object[] args)
    {
        return String.Format(CultureInfo.CurrentCulture, Catalog[key][selected + 1], args);
    }
}

