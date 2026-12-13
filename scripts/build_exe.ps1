param(
    [switch]$Clean,   # build\ und die alte Exe vorher löschen (Benutzerdateien in dist\ bleiben)
    [switch]$Test,    # vorher alle Python-Tests ausführen, bei Fehlern abbrechen
    [switch]$NoTessdata  # Sprachdateien der Texterkennung nicht neben die Exe kopieren
)
# Baut dist\AI-Translator.exe (eine Datei, ohne Konsolenfenster).
# Voraussetzung: .venv (python -m venv .venv); die Pakete aus requirements.txt und PyInstaller werden hier installiert.
# In dist\ liegen neben der Exe Benutzerdateien (config.json, dictionary.txt, ocr_woerter.txt, tessdata\, engine\, models\):
# die werden nie gelöscht.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$python = ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Keine .venv gefunden: zuerst 'python -m venv .venv' ausführen." }

function Invoke-Checked([string]$what, [scriptblock]$command) {
    & $command
    if ($LASTEXITCODE -ne 0) { throw "$what fehlgeschlagen (Exit-Code $LASTEXITCODE)." }
}

Invoke-Checked "Pakete installieren" { & $python -m pip install --quiet --disable-pip-version-check -r requirements.txt pyinstaller }

if ($Test) {
    $env:PYTHONPATH = "."
    Invoke-Checked "Tests" { & $python -m unittest discover -s tests }
}

$exe = "dist\AI-Translator.exe"
if ($Clean) {
    Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue
    Remove-Item -Force $exe -ErrorAction SilentlyContinue
}
if (Get-Process -Name "AI-Translator" -ErrorAction SilentlyContinue) {
    throw "AI-Translator.exe läuft noch: bitte zuerst schließen."
}

# numpy (OCR) und bs4 findet PyInstaller selbst; PyMuPDF bringt Tesseract mit, lxml lädt Teile dynamisch.
Invoke-Checked "PyInstaller" {
    & $python -m PyInstaller --noconfirm --onefile --windowed --name AI-Translator `
        --collect-all pymupdf --collect-submodules lxml main.py
}

# Sprachdateien und Wörterlisten der Texterkennung (tessdata\, gitignored) neben die Exe: nur fehlende oder neuere Dateien
if (-not $NoTessdata -and (Test-Path tessdata)) {
    New-Item -ItemType Directory -Force "dist\tessdata" | Out-Null
    foreach ($file in Get-ChildItem tessdata -File) {
        $target = Join-Path "dist\tessdata" $file.Name
        if (-not (Test-Path $target) -or (Get-Item $target).LastWriteTime -lt $file.LastWriteTime) {
            Copy-Item $file.FullName $target
            Write-Host "tessdata: $($file.Name) kopiert"
        }
    }
}

$size = [math]::Round((Get-Item $exe).Length / 1MB)
Write-Host "Fertig: $exe ($size MB)"
