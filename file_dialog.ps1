param(
    [Parameter(Mandatory)][ValidateSet('images','ir','flat','directory','project-open','project-save')][string]$Kind,
    [Parameter(Mandatory)][string]$Result,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$owner = New-Object System.Windows.Forms.Form
$owner.ShowInTaskbar = $false
$owner.TopMost = $true
$dialog = $null
try {
    if ($Kind -eq 'directory') {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = 'Wybierz folder'
        $dialog.ShowNewFolderButton = $true
    } elseif ($Kind -eq 'project-save') {
        $dialog = New-Object System.Windows.Forms.SaveFileDialog
        $dialog.Title = 'Zapisz projekt'
        $dialog.Filter = 'Projekt Pracowni Pakon (*.pakon)|*.pakon'
        $dialog.DefaultExt = 'pakon'
        $dialog.AddExtension = $true
        $dialog.OverwritePrompt = $true
    } else {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = 'Wybierz plik'
        $dialog.CheckFileExists = $true
        if ($Kind -eq 'project-open') {
            $dialog.Filter = 'Projekt Pracowni Pakon (*.pakon)|*.pakon'
        } else {
            $dialog.Multiselect = $Kind -eq 'images'
            $dialog.Filter = 'Obrazy i skany|*.tif;*.tiff;*.png;*.jpg;*.jpeg;*.bmp;*.raw;*.pnm;*.pgm;*.ppm|Wszystkie pliki|*.*'
        }
    }
    [string[]]$paths = @()
    if (!$Check -and $dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        if ($Kind -eq 'directory') { $paths = @($dialog.SelectedPath) }
        else { $paths = @($dialog.FileNames) }
    }
    $json = ConvertTo-Json -InputObject $paths -Compress
    [IO.File]::WriteAllText($Result, $json, [Text.UTF8Encoding]::new($false))
} finally {
    if ($dialog) { $dialog.Dispose() }
    $owner.Dispose()
}
