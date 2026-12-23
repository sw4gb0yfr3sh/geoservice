# Run from Windows PowerShell against a new disposable WSL checkout, with a verified pack.
param(
    [Parameter(Mandatory=$true)][string]$Launcher,
    [Parameter(Mandatory=$true)][string]$Pack,
    [Parameter(Mandatory=$true)][string]$ExportDirectory
)
$ErrorActionPreference = 'Stop'
# Keep external writes under the explicitly supplied calibration pack's parent directory.
$parent = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Pack)).TrimEnd('\') + '\'
$destination = [IO.Path]::GetFullPath($ExportDirectory)
if (!$destination.StartsWith($parent, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'The export directory must be a child of the calibration pack location.'
}
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$project = Split-Path $Launcher
if ((Test-Path (Join-Path $project '.env')) -or !(Test-Path (Join-Path $project '.launcher-drill'))) {
    throw 'Select the new disposable launcher drill directory.'
}
# Explicit menu mode accepts scripted lines even when standard input is redirected.
$answers = @(
    '8', 'y', 'r', $Pack, 'RESTORE', '',
    '13', 'me', 'y', '',
    '20', 'transfer', $ExportDirectory, 'y', 'y', '',
    '17', '', 'n', 'y', '',
    '16', '',
    '18', $Pack, '',
    '19', $Pack, 'cancel', '',
    '12', '',
    '14', 'n', '',
    '15', '',
    'q'
)
# Windows PowerShell wraps native stderr (including Compose progress) in error records.
$ErrorActionPreference = 'Continue'
$transcript = $answers | python $Launcher menu --plain 2>&1
$code = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
$transcript | ForEach-Object { Write-Output "$_" }
if ($code -ne 0) { throw "Windows launcher returned $code" }
$text = $transcript -join "`n"
foreach ($expected in @('Restore verified', 'Activated pack_', 'Balkans', 'Previous settings',
                         'raw sources off', 'compatible', 'files,', 'current installation is still active',
                         'free:', 'Start this detached import', 'No launcher import')) {
    if (!$text.Contains($expected)) { throw "Missing menu observation: $expected" }
}
