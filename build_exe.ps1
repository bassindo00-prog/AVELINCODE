# Build AVELIN CODE standalone Windows desktop app (PyInstaller)
$ErrorActionPreference = "Stop"

.\.venv\Scripts\python.exe -m PyInstaller `
  --noconfirm `
  --windowed `
  --name "AvelinCode" `
  --icon "avelin\assets\avelin_icon.ico" `
  --add-data "avelin\ui\web;avelin\ui\web" `
  --add-data "avelin\assets;avelin\assets" `
  --add-data "avelin\updater\apply_update.ps1;avelin\updater" `
  --add-data "version.json;avelin" `
  --collect-all "winpty" `
  --hidden-import "winpty" `
  --hidden-import "keyring.backends.Windows" `
  run.py

Write-Host "Build complete: dist\AvelinCode\AvelinCode.exe"
