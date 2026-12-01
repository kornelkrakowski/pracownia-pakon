# Windows PowerShell 5.1+; read-only against an unpacked installer payload.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string] $UsbRoot
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
# Use the host's built-in modules when launched from portable PowerShell or Python.
foreach ($module in 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Security') {
    Import-Module -Name (Join-Path $PSHOME ("Modules\" + $module + "\" + $module + ".psd1"))
}
$root = (Get-Item -LiteralPath $UsbRoot).FullName
$catalogHashes = [ordered]@{
    F135 = '081833FADBE81CF7309C52B6DFB0BFEC688523241D6D7A56D4AE402167770DF4'
    F235 = 'AE2A968881CA89985B041790F20C4C5CEEED49301220387817DE5B8C08430EA6'
    F335 = 'A13EA7BC046B1ABDCA52C3E31092F7EDFF734BCA0E1DCDAB43409F8EA8273B70'
}
if (-not ('PracowniaPakon.DriverAudit' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace PracowniaPakon {
    public static class DriverAudit {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct Attribute {
            public uint Size;
            public string Tag;
            public uint Flags, Length;
            public IntPtr Value;
            public uint Reserved;
        }

        [DllImport("wintrust.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CryptCATAdminAcquireContext2(out IntPtr ctx, IntPtr system, string alg,
                                                               IntPtr policy, uint flags);
        [DllImport("wintrust.dll", SetLastError = true)]
        private static extern bool CryptCATAdminCalcHashFromFileHandle2(IntPtr ctx, SafeFileHandle file,
                                                                       ref uint size, [Out] byte[] digest, uint flags);
        [DllImport("wintrust.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        private static extern IntPtr CryptCATOpen(string path, uint flags, IntPtr provider, uint version, uint encoding);
        [DllImport("wintrust.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        private static extern IntPtr CryptCATGetMemberInfo(IntPtr catalog, string tag);
        [DllImport("wintrust.dll", SetLastError = true)]
        private static extern IntPtr CryptCATEnumerateAttr(IntPtr catalog, IntPtr member, IntPtr previous);
        [DllImport("wintrust.dll")]
        private static extern bool CryptCATClose(IntPtr cat);
        [DllImport("wintrust.dll")]
        private static extern bool CryptCATAdminReleaseContext(IntPtr ctx, uint flags);

        private static void VerifyMember(IntPtr ctx, IntPtr catalog, string path) {
            byte[] digest;
            using (var stream = File.OpenRead(path)) {
                if (Path.GetExtension(path).Equals(".sys", StringComparison.OrdinalIgnoreCase)) {
                    using (var reader = new BinaryReader(stream, Encoding.ASCII, true)) {
                        if (reader.ReadUInt16() != 0x5a4d)
                            throw new InvalidDataException("Invalid MZ header: " + path);
                        stream.Position = 0x3c;
                        stream.Position = reader.ReadUInt32();
                        if (reader.ReadUInt32() != 0x4550 || reader.ReadUInt16() != 0x8664)
                            throw new InvalidDataException("SYS image is not AMD64: " + path);
                        stream.Position = 0;
                    }
                }
                uint size = 0;
                if (!CryptCATAdminCalcHashFromFileHandle2(ctx, stream.SafeFileHandle, ref size, null, 0) || size != 32)
                    throw new InvalidDataException("Cannot obtain Windows catalog hash size: " + path);
                digest = new byte[size];
                if (!CryptCATAdminCalcHashFromFileHandle2(ctx, stream.SafeFileHandle, ref size, digest, 0))
                    throw new InvalidDataException("Cannot calculate Windows SIP hash: " + path);
            }

            IntPtr member = CryptCATGetMemberInfo(catalog, BitConverter.ToString(digest).Replace("-", ""));
            if (member == IntPtr.Zero)
                throw new InvalidDataException("Payload hash is absent from signed catalog: " + path);
            IntPtr attr = IntPtr.Zero;
            while ((attr = CryptCATEnumerateAttr(catalog, member, attr)) != IntPtr.Zero) {
                var value = (Attribute)Marshal.PtrToStructure(attr, typeof(Attribute));
                if (value.Tag == "File" && value.Value != IntPtr.Zero && value.Length > 0 && value.Length < 4096) {
                    var name = Marshal.PtrToStringUni(value.Value, (int)value.Length / 2).TrimEnd('\0');
                    if (String.Equals(name, Path.GetFileName(path), StringComparison.OrdinalIgnoreCase))
                        return;
                }
            }
            throw new InvalidDataException("Payload name differs from the name in the signed catalog: " + path);
        }

        public static void Check(string catalogPath, string[] members) {
            IntPtr ctx, cat = IntPtr.Zero;
            if (!CryptCATAdminAcquireContext2(out ctx, IntPtr.Zero, "SHA256", IntPtr.Zero, 0))
                throw new InvalidOperationException("Windows catalog API is unavailable.");
            try {
                cat = CryptCATOpen(catalogPath, 2, IntPtr.Zero, 0, 0x10001); // OPEN_EXISTING
                if (cat == IntPtr.Zero || cat == new IntPtr(-1))
                    throw new InvalidDataException("Cannot open catalog: " + catalogPath);
                foreach (string path in members) VerifyMember(ctx, cat, path);
            } finally {
                if (cat != IntPtr.Zero && cat != new IntPtr(-1)) CryptCATClose(cat);
                CryptCATAdminReleaseContext(ctx, 0);
            }
        }
    }
}
'@
}

# Reject additional installable INFs under the wildcard consumed by PnPUtil.
$allInf = @(Get-ChildItem -LiteralPath $root -File -Recurse -Filter '*.inf')
if ($allInf.Count -ne $catalogHashes.Count) { throw "Nieoczekiwana liczba pakietow INF w $root." }
foreach ($model in $catalogHashes.Keys) {
    $dir = Join-Path $root $model
    $cat = Join-Path $dir ($model + 'USB.cat')
    $inf = Join-Path $dir ($model + '.inf')
    if ((Get-FileHash -LiteralPath $cat -Algorithm SHA256).Hash -ne $catalogHashes[$model]) {
        throw "Nieznany katalog CAT dla $model."
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $cat
    if ($signature.Status -ne 'Valid' -or
        $signature.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -ne 'Microsoft Windows Hardware Compatibility Publisher') {
        throw "Niepotwierdzony podpis katalogu $model ($($signature.Status))."
    }
    $firmware = if ($model -eq 'F235') { 'Pakon.hex','Pakon1.hex','Pakon2.hex','Pakon5.hex','PknInit.hex' }
                else { 'Pakon5.hex','Pakon7.hex','Pakon8.hex','PknInit.hex' }
    $names = @($model + '.inf'; $model + 'USB3.sys'; 'FX35Loader.sys') + $firmware
    $files = @(Get-ChildItem -LiteralPath $dir -File)
    if ($files.Count -ne $names.Count + 1) { throw "Nieoczekiwana liczba plikow w katalogu $model." }
    $paths = [string[]] @($names | ForEach-Object { (Get-Item -LiteralPath (Join-Path $dir $_)).FullName })
    [PracowniaPakon.DriverAudit]::Check($cat, $paths)
    if ((Get-Content -LiteralPath $inf -Raw) -notmatch '(?im)^\[KNMfg\.NTAMD64\]\s*$') {
        throw "Brak sekcji sprzetu NTAMD64 w $model.inf."
    }
    [pscustomobject]@{ Model = $model; SignedCatalog = (Split-Path -Leaf $cat); VerifiedMembers = $names.Count; Architecture = 'AMD64'; Result = 'OK' }
}
