<# Run from an interactive Windows desktop. Requires Windows PowerShell 5.1+ and the NetTCPIP module. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)][string]$Executable,
    [ValidateRange(5, 600)][int]$TimeoutSeconds = 90,
    [ValidateSet('pl','en','de','es','nl','fr')][string]$Language = 'pl'
)
$ErrorActionPreference = 'Stop'
if (-not ('PakonQa.Window' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
namespace PakonQa {
    public static class Window {
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder cls, int size);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder text, int size);
        [DllImport("user32.dll", SetLastError=true)] public static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr wp, IntPtr lp);
        public static bool IsMain(IntPtr hwnd, int owner, string title) {
            uint pid;
            if (hwnd == IntPtr.Zero || !IsWindowVisible(hwnd) || GetWindowThreadProcessId(hwnd, out pid) == 0 || pid != owner)
                return false;
            var cls = new StringBuilder(128);
            var text = new StringBuilder(256);
            return GetClassName(hwnd, cls, cls.Capacity) > 0 && cls.ToString() == "TkTopLevel" &&
                GetWindowText(hwnd, text, text.Capacity) > 0 && text.ToString() == title;
        }
    }
}
'@
}
$exe = Get-Item -LiteralPath $Executable
if ($exe.PSIsContainer -or $exe.Extension -ine '.exe') { throw 'Specify a packaged one-file Windows EXE.' }
$null = Get-Command Get-NetTCPConnection -ErrorAction Stop
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$leaf = 'pakon-exe-qa-' + [guid]::NewGuid().ToString('N')
$storage = Join-Path $tempRoot $leaf
$null = New-Item -Path $storage -ItemType Directory
$names = @{pl='Nowy projekt'; en='New project'; de='Neues Projekt'; es='Nuevo proyecto'; nl='Nieuw project'; fr='Nouveau projet'}
[IO.File]::WriteAllText((Join-Path $storage 'language.json'), ('{"language":"' + $Language + '"}'))
$title = $names[$Language] + ' ' + [char]0x2014 + ' Pracownia Pakon'
$launcher = $null
$child = $null
$hwnd = [IntPtr]::Zero
try {
    $launcher = Start-Process -FilePath $exe.FullName -WorkingDirectory $storage -ArgumentList @('--storage', ('"{0}"' -f $storage)) -PassThru
    $null = $launcher.Handle
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        if ($launcher.HasExited) { throw "Launcher exited before the native window was ready (exit $($launcher.ExitCode))." }
        if (-not $child) {
            $rows = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $($launcher.Id)")
            foreach ($row in $rows) {
                if ($row.ExecutablePath -ine $exe.FullName) { continue }
                $candidate = Get-Process -Id $row.ProcessId -ErrorAction SilentlyContinue
                if (!$candidate) { continue }
                if ($candidate.StartTime -lt $launcher.StartTime -or $candidate.Path -ine $exe.FullName) {
                    $candidate.Dispose()
                    continue
                }
                $null = $candidate.Handle
                $child = $candidate
                break
            }
        }
        if ($child) {
            if ($child.HasExited) { throw "Packaged child exited before showing its window (exit $($child.ExitCode))." }
            $child.Refresh()
            $hwnd = $child.MainWindowHandle
            if ([PakonQa.Window]::IsMain($hwnd, $child.Id, $title)) { break }
        }
        Start-Sleep -Milliseconds 250
    }
    if (!$child -or ![PakonQa.Window]::IsMain($hwnd, $child.Id, $title)) {
        throw "Timed out waiting for the visible native window '$title' in the packaged child."
    }
    $testPids = @($child.Id, $launcher.Id)
    foreach ($sample in 1, 2) {
        $listeners = @(Get-NetTCPConnection -State Listen | Where-Object { $testPids -contains $_.OwningProcess })
        if ($listeners) { throw "A QA process opened a TCP listener: $($listeners.LocalPort -join ', ')." }
        if ($sample -eq 1) { Start-Sleep -Milliseconds 750 }
    }
    if ($child.HasExited -or ![PakonQa.Window]::IsMain($hwnd, $child.Id, $title)) { throw 'Native window changed before close.' }
    if (![PakonQa.Window]::PostMessage($hwnd, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)) { throw 'WM_CLOSE failed.' }
    foreach ($proc in @($child, $launcher)) {
        if (!$proc.WaitForExit($TimeoutSeconds * 1000)) { throw "Process $($proc.Id) did not exit after WM_CLOSE." }
        if ($proc.ExitCode -ne 0) { throw "Process $($proc.Id) exited with code $($proc.ExitCode)." }
    }
    Write-Output "PASS: Tk window '$title'; zero TCP listeners in both samples; WM_CLOSE; child and launcher exit 0."
}
finally {
    foreach ($proc in @($child, $launcher)) {
        if ($proc) {
            try {
                if (!$proc.HasExited) {
                    $proc.Kill()
                    $null = $proc.WaitForExit(5000)
                }
            } finally { $proc.Dispose() }
        }
    }
    $resolved = [IO.Path]::GetFullPath($storage)
    if ([IO.Path]::GetDirectoryName($resolved) -ieq $tempRoot -and [IO.Path]::GetFileName($resolved) -ceq $leaf) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
