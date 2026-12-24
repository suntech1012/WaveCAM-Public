param([string]$Python = "python", [string]$DistDirectory = "dist")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$build = Join-Path $root "build\wavecam-1.5.0"
$dist = Join-Path $root $DistDirectory
New-Item -ItemType Directory -Path $build,$dist -Force | Out-Null
Push-Location -LiteralPath $root
$saved = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = "offscreen"
    & $Python -B -m PyInstaller --noconfirm --onedir --windowed --noupx --name WaveCAM --icon (Join-Path $root 'gerber_viewer.ico') --version-file (Join-Path $root 'packaging\version.txt') --paths (Join-Path $root 'src') --distpath $dist --workpath (Join-Path $build 'work') --specpath $build --add-data ((Join-Path $root 'src\clearcam\dfm.json')+':clearcam') --add-data ((Join-Path $root 'src\clearcam\help.html')+':clearcam') --collect-binaries shapely --exclude-module pytest --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml (Join-Path $root 'packaging\wavecam_entry.py')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    $exe = Join-Path $dist 'WaveCAM\WaveCAM.exe'
    $sample = Join-Path $root 'samples\dfm_acceptance'
    $report = Join-Path $build 'smoke.txt'
    $run = Start-Process -FilePath $exe -ArgumentList @('--smoke-test',('"'+$sample+'"'),('"'+$report+'"')) -WindowStyle Hidden -PassThru
    if (-not $run.WaitForExit(180000)) { Stop-Process -Id $run.Id; throw "Smoke check timed out." }
    Get-Content $report
    if ($run.ExitCode -ne 0) { throw "Packaged smoke check failed." }
    Get-FileHash -LiteralPath $exe -Algorithm SHA256
} finally {
    $env:QT_QPA_PLATFORM = $saved
    Pop-Location
}

