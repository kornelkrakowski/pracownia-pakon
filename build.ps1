param([string]$PythonPath, [switch]$UseInstalledDependencies)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (!$PythonPath -and !(Test-Path '.venv\Scripts\python.exe')) {
        py -3 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie utworzyc srodowiska Python.' }
    }
    $python = if ($PythonPath) { $PythonPath } else { Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
    if (!$UseInstalledDependencies) {
        & $python -m pip install -r requirements.txt 'pyinstaller>=6.11,<7'
        if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie zainstalowac bibliotek.' }
    }
    & $python -m PyInstaller --noconfirm --onefile --windowed --noupx --name 'Pracownia Pakon' --icon app.ico --workpath .build\work --specpath . --distpath dist --add-data 'web:web' --add-data 'app.ico:.' --add-data 'scanner_tlx.cs:.' --add-data 'file_dialog.ps1:.' --copy-metadata numpy --copy-metadata Pillow --copy-metadata tifffile --collect-all imagecodecs app.py
    if ($LASTEXITCODE -ne 0) { throw 'Blad kompilacji aplikacji.' }
    Copy-Item -LiteralPath 'Skaner dla Maca.cmd' -Destination 'dist\Skaner dla Maca.cmd' -Force
    Compress-Archive -LiteralPath 'dist\Pracownia Pakon.exe', 'dist\Skaner dla Maca.cmd', 'README.md', 'HARDWARE.md', 'ICE.md' -DestinationPath 'dist\Pracownia-Pakon-Windows-x64.zip' -Force
} finally {
    Pop-Location
}
