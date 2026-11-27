# 给 exe 打自签名证书，消除 Windows「无法验证发布者」提示
# 用法：powershell -ExecutionPolicy Bypass -File tools\sign.ps1
# 证书与信任导入均作用于"当前用户"，无需管理员权限。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$subject = "CN=MCSakura LTC Player"
$signDir = Join-Path $PSScriptRoot "signing"
$cerPath = Join-Path $signDir "ltcplayer-sign.cer"

if (-not (Test-Path $signDir)) { New-Item -ItemType Directory -Path $signDir | Out-Null }

# 1) 生成（或复用）自签名代码签名证书，私钥保存在当前用户个人证书存储
$cert = Get-ChildItem Cert:\CurrentUser\My |
    Where-Object { $_.Subject -eq $subject -and $_.HasPrivateKey } |
    Select-Object -First 1
if (-not $cert) {
    $cert = New-SelfSignedCertificate `
        -Type CodeSigningCert `
        -Subject $subject `
        -KeyUsage DigitalSignature `
        -FriendlyName "LTC Player 自签名" `
        -CertStoreLocation Cert:\CurrentUser\My `
        -NotAfter (Get-Date).AddYears(10)
    Write-Host "已生成自签名证书：$($cert.Thumbprint)"
} else {
    Write-Host "复用已有证书：$($cert.Thumbprint)"
}

# 2) 导出公钥证书（只含公钥，可安全分发）
Export-Certificate -Cert $cert -FilePath $cerPath -Force | Out-Null
Write-Host "已导出证书：$cerPath"

# 3) 导入当前用户的「受信任的根证书颁发机构」与「受信任的发布者」
foreach ($store in @("Root", "TrustedPublisher")) {
    $path = "Cert:\CurrentUser\$store"
    if (-not (Test-Path (Join-Path $path $cert.Thumbprint))) {
        Import-Certificate -FilePath $cerPath -CertStoreLocation $path | Out-Null
        Write-Host "已导入 $path"
    } else {
        Write-Host "$path 已存在，跳过"
    }
}

# 4) 给 exe 签名
$targets = @(
    (Join-Path $root "dist\LTCPlayer.exe"),
    (Join-Path $root "dist\LTCPlayer\LTCPlayer.exe"),
    "C:\Users\Administrator\AppData\Local\Programs\LTCPlayer\LTCPlayer.exe",
    "C:\Users\Administrator\AppData\Local\Programs\LTCPlayerOnefile\LTCPlayer.exe"
)
foreach ($t in $targets) {
    if (Test-Path $t) {
        $r = Set-AuthenticodeSignature -FilePath $t -Certificate $cert -HashAlgorithm SHA256
        Write-Host ("签名 {0}`n    状态: {1}" -f $t, $r.Status)
    } else {
        Write-Host "跳过（不存在）：$t"
    }
}

Write-Host "`n完成。首次运行 exe 时 Windows 已可识别发布者为「$subject」。"
