# 一键打包成单文件 EXE：dist\TransBubble.exe
# 用法：powershell -ExecutionPolicy Bypass -File build.ps1

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python make_icon.py

python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name TransBubble `
    --icon bubble.ico `
    --add-data "bubble.ico;." `
    --hidden-import winsdk.windows.media.ocr `
    --hidden-import winsdk.windows.globalization `
    --hidden-import winsdk.windows.graphics.imaging `
    --hidden-import winsdk.windows.security.cryptography `
    trans_bubble.py

Write-Host ""
Write-Host "OK: dist\TransBubble.exe"
Write-Host "check: dist\TransBubble.exe --selftest  (starts, probes, exits; see trans_bubble.log)"
