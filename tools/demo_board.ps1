# SkyFalcon 大屏一键演示（Windows PowerShell）
# 用法: powershell -ExecutionPolicy Bypass -File tools\demo_board.ps1
#       （可选参数 -Segment 指定 au410 段名，默认 20190926_103046_1_8）
# 停止: tools\demo_board_stop.ps1 或手动杀掉脚本起的 python 进程
param(
    [string]$Segment = "20190926_103046_1_8",
    [int]$BrokerPort = 18890,
    [int]$BoardPort = 8300
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$PY = ".venv64\Scripts\python.exe"
$Prefix = "data\scenario_au410_$Segment"

if (-not (Test-Path "${Prefix}_meta.json")) {
    Write-Host "场景不存在: $Prefix (先跑 tools\dataset_convert.py)" -ForegroundColor Red
    exit 1
}

# 1. broker（若端口已监听则复用）
$needBroker = $true
try {
    $c = New-Object Net.Sockets.TcpClient("127.0.0.1", $BrokerPort)
    $c.Close(); $needBroker = $false
    Write-Host "broker 已在 $BrokerPort 监听, 复用"
} catch { }
if ($needBroker) {
    Start-Process -FilePath $PY -ArgumentList "-X","utf8","tools\broker_standalone.py","$BrokerPort" -WindowStyle Hidden
    Start-Sleep -Seconds 2
    Write-Host "broker 起在 :$BrokerPort"
}

# 1.5 清理孤儿演示进程（Trae 审查现场问题：9:07 栈的 edge_loop 壳
# 逃逸存活，与新栈双实例重复发帧）。demo_board_stop.ps1 同款清理，
# 但保留本栈即将复用的 broker 端口。
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match "edge_loop" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "edge\.main" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "cloud\.main" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host "已清理旧演示进程"

# 2. cloud + 大屏（日志落盘：Trae #18——Hidden 窗口 stdout 全丢）
$env:SF_BROKER_PORT = "$BrokerPort"
$env:SF_BOARD_PORT = "$BoardPort"
$env:SF_REPLAY_SPEED = "1.0"
$env:SF_AUTH = "off"                 # 演示旁路登录; 生产/容器栈默认 on
$env:SF_OTA_HARD_MIN = "999"         # 演示不触发 OTA 重训
$env:SF_MIN_CONFIRM_SPEED_PX = "0.8" # v1.3 静态杂波抑制(au410 校准;真实 IR 段必开)
$env:SF_DATA_PREFIX = $Prefix
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force -Path "data\logs" | Out-Null
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
Start-Process -FilePath $PY -ArgumentList "-X","utf8","-u","-m","cloud.main" `
    -WindowStyle Hidden -RedirectStandardOutput "data\logs\cloud_$ts.log" `
    -RedirectStandardError "data\logs\cloud_$ts.err.log"
Start-Sleep -Seconds 3
Write-Host "cloud + 大屏起在 :$BoardPort"

# 3. edge 循环回放（一轮完毕 0.5s 后自动重启）
$loop = @'
while ($true) {
    & ".venv64\Scripts\python.exe" -X utf8 -m edge.main --data $env:SF_DATA_PREFIX --port $env:SF_BROKER_PORT --speed 1.0 *>> "data\logs\edge_loop.log"
    Start-Sleep -Milliseconds 500
}
'@
Set-Content -Path "data\edge_loop.ps1" -Value $loop -Encoding UTF8
Start-Process -FilePath "powershell.exe" -ArgumentList "-ExecutionPolicy","Bypass","-File","data\edge_loop.ps1" -WindowStyle Hidden
Write-Host "edge 循环回放中 (每轮 $Segment)"

Start-Process "http://127.0.0.1:$BoardPort/"
Write-Host ""
Write-Host "大屏已打开: http://127.0.0.1:$BoardPort/  (Ctrl+C 或跑 demo_board_stop.ps1 停)"
