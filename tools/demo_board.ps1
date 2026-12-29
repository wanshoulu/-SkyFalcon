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

# 2. cloud + 大屏
$env:SF_BROKER_PORT = "$BrokerPort"
$env:SF_BOARD_PORT = "$BoardPort"
$env:SF_REPLAY_SPEED = "1.0"
$env:SF_AUTH = "off"                 # 演示旁路登录; 生产/容器栈默认 on
$env:SF_OTA_HARD_MIN = "999"         # 演示不触发 OTA 重训
$env:SF_MIN_CONFIRM_SPEED_PX = "0.8" # v1.3 静态杂波抑制(au410 校准;真实 IR 段必开)
$env:SF_DATA_PREFIX = $Prefix
$env:PYTHONIOENCODING = "utf-8"
Start-Process -FilePath $PY -ArgumentList "-X","utf8","-m","cloud.main" -WindowStyle Hidden
Start-Sleep -Seconds 3
Write-Host "cloud + 大屏起在 :$BoardPort"

# 3. edge 循环回放（一轮完毕 0.5s 后自动重启）
$loop = @'
while ($true) {
    & ".venv64\Scripts\python.exe" -X utf8 -m edge.main --data $env:SF_DATA_PREFIX --port $env:SF_BROKER_PORT --speed 1.0 | Out-Null
    Start-Sleep -Milliseconds 500
}
'@
Set-Content -Path "data\edge_loop.ps1" -Value $loop -Encoding UTF8
Start-Process -FilePath "powershell.exe" -ArgumentList "-ExecutionPolicy","Bypass","-File","data\edge_loop.ps1" -WindowStyle Hidden
Write-Host "edge 循环回放中 (每轮 $Segment)"

Start-Process "http://127.0.0.1:$BoardPort/"
Write-Host ""
Write-Host "大屏已打开: http://127.0.0.1:$BoardPort/  (Ctrl+C 或跑 demo_board_stop.ps1 停)"