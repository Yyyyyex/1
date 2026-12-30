# 一键打包成单文件 EXE：dist\TransBubble.exe
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File build.ps1
#   powershell -ExecutionPolicy Bypass -File build.ps1 -Clean          # 先清掉 build/ 和旧 EXE
#   powershell -ExecutionPolicy Bypass -File build.ps1 -SkipSelftest   # 打包后不跑自检
#   powershell -ExecutionPolicy Bypass -File build.ps1 -Python C:\Python312\python.exe
#
# 依赖：python -m pip install -r requirements.txt -r requirements-build.txt
# 任何一步失败都会以非零退出码结束（方便接 CI）。

[CmdletBinding()]
param(
    [switch]$Clean,
    [switch]$SkipSelftest,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Fail([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Run([string]$Step, [scriptblock]$Action) {
    & $Action
    if ($LASTEXITCODE -ne 0) {
        Fail "$Step 失败（退出码 $LASTEXITCODE）"
    }
}

# 1) 解释器
try {
    $version = & $Python -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
} catch {
    Fail "找不到可用的 Python：$Python（用 -Python 指定路径）"
}
if ($LASTEXITCODE -ne 0) {
    Fail "找不到可用的 Python：$Python（用 -Python 指定路径）"
}
Write-Host "Python $version"

# 2) 依赖
& $Python -c "import PIL, comtypes, winsdk, PyInstaller, resvg_py" 2>$null
if ($LASTEXITCODE -ne 0) {
    Fail "缺少依赖，先执行：$Python -m pip install -r requirements.txt -r requirements-build.txt"
}

# 3) 不能有正在运行的实例：EXE 被占用时 PyInstaller 写不进去
$running = @(Get-Process -Name TransBubble -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
    Fail "TransBubble 正在运行（PID $($running.Id -join ', ')），先退出再打包"
}

# 4) 清理旧产物
if ($Clean) {
    foreach ($path in @("build\TransBubble", "dist\TransBubble.exe")) {
        if (Test-Path $path) {
            Remove-Item -Recurse -Force $path
            Write-Host "已清理 $path"
        }
    }
}

# 5) 图标
Run "生成图标" { & $Python make_icon.py }

# 6) 打包：统一走 TransBubble.spec（图标、datas、hidden-imports、windowed、onefile 都在 spec 里）
Run "PyInstaller 打包" { & $Python -m PyInstaller --noconfirm --clean TransBubble.spec }

$exe = Join-Path $PSScriptRoot "dist\TransBubble.exe"
if (-not (Test-Path $exe)) {
    Fail "没有生成 $exe"
}
$item = Get-Item $exe
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
Write-Host ""
Write-Host "OK: dist\TransBubble.exe"
Write-Host "size: $($item.Length) bytes"
Write-Host "sha256: $hash"

# 7) 窗口版 EXE 没有标准输出。用独立配置和日志核对本次离线自检。
if ($SkipSelftest) {
    Write-Host "selftest: 已跳过（-SkipSelftest）"
    exit 0
}
$checkDir = Join-Path $PSScriptRoot ("build\check-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $checkDir | Out-Null
$configPath = Join-Path $checkDir 'settings.json'
$logPath = Join-Path $checkDir 'trans_bubble.log'
$process = Start-Process -FilePath $exe -ArgumentList @('--selftest', '--mock', '--config', ('"' + $configPath + '"')) -WindowStyle Hidden -PassThru
if (-not $process.WaitForExit(60000)) {
    Fail "自检超时，请检查 $logPath"
}
if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $logPath) -or
    -not (Select-String -LiteralPath $logPath -SimpleMatch 'SELFTEST OK' -Quiet)) {
    Fail "自检未通过，请退出运行中的实例并检查 $logPath"
}
Write-Host "selftest: SELFTEST OK"
