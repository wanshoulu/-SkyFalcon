# SkyFalcon 3D 态势视图：拉取 CesiumJS 官方发行包（board.md §7.4）
# vendor 目录不进 git（~65MB 解包资产）；本脚本幂等，按需执行。
# 版本钉死在 CESIUM_VERSION；换版本时同步改 3d.html 底部版本注释。
param(
    [string]$Version = "1.148"
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$Zip = "data\tmp\Cesium-$Version.zip"
$Vendor = "cloud\board\static\vendor\cesium"

if (Test-Path "$Vendor\Cesium.js") {
    Write-Host "vendor 已存在: $Vendor（如需强制重装先删除该目录）"
    exit 0
}

New-Item -ItemType Directory -Force -Path "data\tmp" | Out-Null
if (-not (Test-Path $Zip)) {
    $url = "https://github.com/CesiumGS/cesium/releases/download/$Version/Cesium-$Version.zip"
    Write-Host "下载 $url（约 130MB，含双 Build）"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest $url -OutFile $Zip -UseBasicParsing -TimeoutSec 1200
}

# 只解 Build/Cesium（minified 生产构建）到 vendor/cesium/
Expand-Archive -Path $Zip -DestinationPath "data\tmp\cesium_extract" -Force
New-Item -ItemType Directory -Force -Path "cloud\board\static\vendor" | Out-Null
if (Test-Path $Vendor) { Remove-Item $Vendor -Recurse -Force }
Move-Item "data\tmp\cesium_extract\Build\Cesium" $Vendor

# 清理解包残渣（zip 保留作缓存，避免重复下载）
Remove-Item "data\tmp\cesium_extract" -Recurse -Force

$size = [math]::Round((Get-ChildItem $Vendor -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host "vendor 就绪: $Vendor ($size MB)"
Write-Host "校验: 应存在 $Vendor\Cesium.js 与 $Vendor\Widgets\widgets.css"
