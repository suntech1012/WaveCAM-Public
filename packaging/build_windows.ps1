param([string]$Python = "python", [string]$DistDirectory = "dist", [switch]$Enable3D, [string]$DirectRuntime = "")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$build = Join-Path $root "build\wavecam-1.5.0"
$dist = Join-Path $root $DistDirectory
New-Item -ItemType Directory -Path $build,$dist -Force | Out-Null
Push-Location -LiteralPath $root
$saved = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = "offscreen"
    # 3D candidate explicitly retains Chromium/WebEngine runtime; verify license
    # collection, offline rendering and Windows executable smoke before release.
    $webEngineArgs = @("--exclude-module","PySide6.QtWebEngineCore","--exclude-module","PySide6.QtWebEngineWidgets","--exclude-module","PySide6.QtQuick","--exclude-module","PySide6.QtQml")
    if ($Enable3D) {
        $webEngineArgs = @("--hidden-import","PySide6.QtWebEngineCore","--hidden-import","PySide6.QtWebEngineWidgets")
    }
    $directArgs = @()
    if ($DirectRuntime) {
        if (!$Enable3D) { throw "Direct runtime requires 3D bundle." }
        $directRoot = (Resolve-Path -LiteralPath $DirectRuntime).Path
        $index = Join-Path $root "src\clearcam\_sop\modeling"
        if (!(Test-Path -LiteralPath $index) -or !(Test-Path -LiteralPath (Join-Path $directRoot "OCP"))) { throw "Stage pinned SOP and OCCT first." }
        $directArgs = @("--paths",$directRoot,"--hidden-import","OCP.OCP","--collect-submodules","OCP",
            "--add-binary",((Join-Path $directRoot "cadquery_ocp_novtk.libs\*")+":cadquery_ocp_novtk.libs"),
            "--add-data",($index+":clearcam/_sop/modeling"),
            "--add-data",((Join-Path $directRoot "cadquery_ocp_novtk-8.0.1.2.0.dist-info")+":cadquery_ocp_novtk-8.0.1.2.0.dist-info"),
            "--add-data",((Join-Path $directRoot "cadquery_ocp_proxy-8.0.1.2.0.dist-info")+":cadquery_ocp_proxy-8.0.1.2.0.dist-info"))
    }
    $bundleMode = if ($Enable3D) { "--onedir" } else { "--onefile" }
    & $Python -B -m PyInstaller --noconfirm $bundleMode --windowed --noupx --name WaveCAM --icon (Join-Path $root 'gerber_viewer.ico') --version-file (Join-Path $root 'packaging\version.txt') --paths (Join-Path $root 'src') --distpath $dist --workpath (Join-Path $build 'work') --specpath $build --add-data ((Join-Path $root 'src\clearcam\dfm.json')+':clearcam') --add-data ((Join-Path $root 'src\clearcam\help.html')+':clearcam') --add-data ((Join-Path $root 'src\clearcam\assets\wavecam_3d.html')+':clearcam/assets') --collect-binaries shapely --exclude-module pytest --exclude-module tkinter @webEngineArgs @directArgs (Join-Path $root 'packaging\wavecam_entry.py')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    if ($Enable3D) {
        # Unused optional plugins pulled in by generic Qt hooks. Do not distribute
        # PDF, QML/Quick or the GPL-only Qt Virtual Keyboard with this application.
        $qt = Join-Path $dist "WaveCAM\_internal\PySide6"
        $optional = @("Qt6Pdf.dll","Qt6Qml.dll","Qt6QmlMeta.dll","Qt6QmlModels.dll","Qt6QmlWorkerScript.dll","Qt6Quick.dll","Qt6VirtualKeyboard.dll","plugins\imageformats\qpdf.dll","plugins\platforminputcontexts\qtvirtualkeyboardplugin.dll")
        if ($Enable3D) {
            $optional = @("Qt6VirtualKeyboard.dll","plugins\platforminputcontexts\qtvirtualkeyboardplugin.dll")
        }
        foreach ($name in $optional) {
            $path = Join-Path $qt $name
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        }
        # Windows 10/11 already provide UCRT, and the QPainter UI does not need
        # the optional software OpenGL renderer or Qt translation catalogs.
        $internal = Join-Path $dist "WaveCAM\_internal"
        Get-ChildItem -LiteralPath $internal -File | Where-Object Name -match '^(api-ms-win-.*\.dll|ucrtbase\.dll)$' | ForEach-Object { Remove-Item -LiteralPath $_.FullName }
        $softwareGL = Join-Path $qt "opengl32sw.dll"
        if (!$Enable3D) {
            if (Test-Path -LiteralPath $softwareGL) { Remove-Item -LiteralPath $softwareGL }
            Get-ChildItem (Join-Path $qt "translations") -File -Filter "*.qm" -ErrorAction SilentlyContinue | ForEach-Object { Remove-Item -LiteralPath $_.FullName }
        }
        $exe = Join-Path $dist 'WaveCAM\WaveCAM.exe'
    } else {
        $exe = Join-Path $dist 'WaveCAM.exe'
    }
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
