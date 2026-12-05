param(
    [switch]$Install,      # danach per adb installieren
    [string]$Serial = "",  # Gerät für -Install (adb devices); leer = das einzige angeschlossene Gerät
    [switch]$AllAbis,      # zusätzlich x86_64 (Emulator) bauen; Standard nur arm64-v8a (Handy)
    [switch]$NoNative,     # ohne llama.cpp (Modell auf dem Gerät) bauen, schneller
    [switch]$Clean
)
# Baut die Android-App (Debug-APK) und installiert sie auf Wunsch.
# Beispiele:  powershell -File scripts\build_apk.ps1
#             powershell -File scripts\build_apk.ps1 -Install -Serial 3B15CW00TA200000
# Voraussetzung: JDK 17 (JAVA_HOME oder im PATH), Android-SDK (ANDROID_HOME). llama.cpp holt scripts/fetch-llama-cpp.sh.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location (Join-Path $root "android")

if (-not $env:ANDROID_HOME) {
    $sdk = Join-Path $env:LOCALAPPDATA "Android\Sdk"
    if (-not (Test-Path $sdk)) { throw "Android-SDK nicht gefunden: ANDROID_HOME setzen." }
    $env:ANDROID_HOME = $sdk
}
$adb = Join-Path $env:ANDROID_HOME "platform-tools\adb.exe"

$tasks = @()
if ($Clean) { $tasks += "clean" }
$tasks += ":app:assembleDebug"
$props = @()
if (-not $AllAbis) { $props += "-Pabis=arm64-v8a" }
if ($NoNative) { $props += "-PnoNative" }

& .\gradlew.bat @tasks @props
if ($LASTEXITCODE -ne 0) { throw "Gradle-Bau fehlgeschlagen (Code $LASTEXITCODE)." }
$apk = Join-Path (Get-Location) "app\build\outputs\apk\debug\app-debug.apk"
Write-Host "Fertig: $apk"

if ($Install) {
    if (-not $Serial) {
        $devices = @(& $adb devices | Select-Object -Skip 1 | Where-Object { $_ -match "\tdevice$" } | ForEach-Object { ($_ -split "\t")[0] })
        if ($devices.Count -ne 1) { throw "Bitte -Serial angeben, angeschlossen: $($devices -join ', ')" }
        $Serial = $devices[0]
    }
    if (-not $AllAbis -and $Serial -like "emulator-*") { Write-Warning "Nur arm64 gebaut: für den Emulator -AllAbis verwenden." }
    & $adb -s $Serial install -r $apk
    if ($LASTEXITCODE -ne 0) { throw "Installation fehlgeschlagen (Code $LASTEXITCODE)." }
    Write-Host "Installiert auf $Serial"
}
