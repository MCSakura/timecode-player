# 构建并部署到工作区外的安装目录
# 注意：程序必须装在工作区（E:\Traecode\...）之外，否则启动后会被降为 Low 完整性，无法写桌面。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$target = "C:\Users\Administrator\AppData\Local\Programs\LTCPlayer"
$targetExe = Join-Path $target "LTCPlayer.exe"

& $py -m PyInstaller --noconfirm (Join-Path $root "LTCPlayer.spec")

$running = [bool](Get-Process LTCPlayer -ErrorAction SilentlyContinue)
if ($running) {
    # 运行中的 exe 不能覆盖，但可以改名；其余文件（_internal）两个版本一致，无需替换
    if (Test-Path $targetExe) {
        Rename-Item $targetExe "LTCPlayer_old.exe" -Force -ErrorAction SilentlyContinue
    }
    Copy-Item (Join-Path $root "dist\LTCPlayer\LTCPlayer.exe") $targetExe -Force
    Write-Host "程序正在运行：已就地替换 exe，请关闭后重新打开生效。"
} else {
    robocopy (Join-Path $root "dist\LTCPlayer") $target /E /NFL /NDL /NJH /NJS /NP | Out-Null
    Remove-Item (Join-Path $target "LTCPlayer_old.exe") -Force -ErrorAction SilentlyContinue
    Write-Host "已部署到 $target"
}

# 单文件版：额外打包并复制到工作区外（放在 E:\Traecode 内的 exe 启动后会被降权，无法写临时目录）
& $py -m PyInstaller --noconfirm (Join-Path $root "LTCPlayer_onefile.spec")
$onefileDir = "C:\Users\Administrator\AppData\Local\Programs\LTCPlayerOnefile"
if (-not (Test-Path $onefileDir)) { New-Item -ItemType Directory -Path $onefileDir | Out-Null }
Copy-Item (Join-Path $root "dist\LTCPlayer.exe") (Join-Path $onefileDir "LTCPlayer.exe") -Force
Write-Host "单文件版已部署到 $onefileDir"

# 全部构建完成后统一签名，消除 Windows「无法验证发布者」提示（证书不存在时会自动生成）
& (Join-Path $PSScriptRoot "sign.ps1")

# robocopy 的成功返回码（1-7）会残留成脚本退出码，这里显式归零
exit 0
