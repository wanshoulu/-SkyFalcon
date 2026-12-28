# 停止 demo_board.ps1 起的演示栈（broker 留给 compose/复用,不强杀）
$ErrorActionPreference = "SilentlyContinue"
Set-Location (Join-Path $PSScriptRoot "..")

# 1. 杀 edge 循环壳及其 python
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match "edge_loop" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "edge\.main" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

# 2. 杀 cloud（大屏）
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "cloud\.main" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Write-Host "演示栈已停 (broker 18890 若为演示所起请手动停)"