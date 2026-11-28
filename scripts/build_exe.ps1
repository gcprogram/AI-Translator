param([switch]$Clean)
# Baut dist\AI-Translator.exe (eine Datei, ohne Konsolenfenster). Voraussetzung: .venv mit den Paketen aus requirements.txt.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$python = ".venv\Scripts\python.exe"
& $python -m pip install --quiet pyinstaller
if ($Clean) { Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue }
& $python -m PyInstaller --noconfirm --onefile --windowed --name AI-Translator --collect-all pymupdf --collect-submodules lxml main.py
Write-Host "Fertig: dist\AI-Translator.exe"
