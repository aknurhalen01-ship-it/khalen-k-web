# Windows wrapper for deploy/scripts/update.sh (runs it in Git Bash: ssh + tar are there).
#   .\deploy\scripts\update.ps1 -DryRun
#   .\deploy\scripts\update.ps1                 # backend + web, restart, health check
#   .\deploy\scripts\update.ps1 -WebOnly
#   .\deploy\scripts\update.ps1 -BackendOnly -NoRestart
param(
    [switch]$DryRun,
    [switch]$BackendOnly,
    [switch]$WebOnly,
    [switch]$WithApk,
    [switch]$NoRestart
)
$ErrorActionPreference = 'Stop'
$bash = @(
    "$env:ProgramFiles\Git\bin\bash.exe",
    "${env:ProgramFiles(x86)}\Git\bin\bash.exe",
    "$env:LOCALAPPDATA\Programs\Git\bin\bash.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $bash) { throw 'Git Bash (bash.exe) not found - install Git for Windows.' }

$opts = @()
if ($DryRun)      { $opts += '--dry-run' }
if ($BackendOnly) { $opts += '--backend-only' }
if ($WebOnly)     { $opts += '--web-only' }
if ($WithApk)     { $opts += '--with-apk' }
if ($NoRestart)   { $opts += '--no-restart' }

# SSH key only from a removable drive (USB flash): <drive>:\.ssh\id_ed25519
$key = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=2' |
    ForEach-Object { Join-Path ($_.DeviceID + '\') '.ssh\id_ed25519' } |
    Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $key) {
    Write-Host 'Вставьте флешку с SSH-ключом для доступа к серверу' -ForegroundColor Yellow
    Write-Host '(на съёмном диске нужен файл <буква>:\.ssh\id_ed25519)'
    exit 3
}
# Git Bash path form: F:\.ssh\id_ed25519 -> /f/.ssh/id_ed25519
$env:KHALEN_SSH_KEY = '/' + $key.Substring(0, 1).ToLower() + ($key.Substring(2) -replace '\\', '/')

$script = Join-Path $PSScriptRoot 'update.sh'
& $bash $script @opts
exit $LASTEXITCODE
