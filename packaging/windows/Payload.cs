using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;

internal static class Payload
{
    // One digest for every entry, including installation metadata and drivers.
    internal static int Read(string destination, bool onlyApplication = false)
    {
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Pakon.Payload"))
        using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read))
        {
            ZipArchiveEntry inventory = zip.GetEntry("SHA256SUMS");
            if (inventory == null) throw new InvalidDataException(Lang.T("noIndex"));
            var files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            using (var reader = new StreamReader(inventory.Open(), Encoding.UTF8, true))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    if (line.Length < 67 || line.Substring(64, 2) != "  ")
                        throw new InvalidDataException(Lang.T("badIndex"));
                    string name = line.Substring(66);
                    foreach (string part in name.Split('/'))
                        if (part.Length == 0 || part == "." || part == ".." ||
                            part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
                            part.EndsWith(" ") || part.EndsWith("."))
                            throw new InvalidDataException(Lang.T("badName"));
                    files.Add(name, line.Substring(0, 64));
                }
            }
            int count = files.Count;
            byte[] buffer = new byte[128 * 1024];
            foreach (ZipArchiveEntry entry in zip.Entries)
            {
                if (Object.ReferenceEquals(entry, inventory)) continue;
                string checksum;
                if (!files.TryGetValue(entry.FullName, out checksum))
                    throw new InvalidDataException(Lang.T("unexpected", entry.FullName));
                files.Remove(entry.FullName);
                bool write = destination != null && (!onlyApplication || entry.FullName == "app/Pracownia.msi");
                string target = write ? Path.Combine(destination, entry.FullName.Replace('/', Path.DirectorySeparatorChar)) : null;
                if (target != null) Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (Stream output = target == null ? Stream.Null : new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                using (Stream input = entry.Open())
                using (SHA256 hash = SHA256.Create())
                {
                    int n;
                    while ((n = input.Read(buffer, 0, buffer.Length)) != 0)
                    {
                        output.Write(buffer, 0, n);
                        hash.TransformBlock(buffer, 0, n, buffer, 0);
                    }
                    hash.TransformFinalBlock(buffer, 0, 0);
                    if (!String.Equals(BitConverter.ToString(hash.Hash).Replace("-", ""), checksum, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException(Lang.T("badHash", entry.FullName));
                }
            }
            if (files.Count != 0 || count == 0) throw new InvalidDataException(Lang.T("incomplete"));
            return count;
        }
    }
}
