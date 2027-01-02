# ops/nssm_install.ps1 - Register or recreate mtrl-workbench-server via NSSM (Admin required).
[CmdletBinding()]
param(
    [string] $ServiceName = 'mtrl-workbench-server',
    [string] $RepoRoot    = '',
    [string] $NssmPath    = '',
    [string] $PgService   = '',
    [switch] $DryRun
)
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($RepoRoot)) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
function Say([string] $m) { Write-Host "[nssm] $m" }
function Die([string] $m) { Write-Host "[nssm][错误] $m" -ForegroundColor Red; exit 1 }

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Die '需要管理员权限 —— 请用「以管理员身份运行」的 PowerShell 重跑。' }

$BackendDir = Join-Path $RepoRoot 'backend'
$PythonExe  = Join-Path $BackendDir '.venv\Scripts\python.exe'
$LogsDir    = Join-Path $RepoRoot 'var/log'
$StdOut     = Join-Path $LogsDir 'server.out.log'
$StdErr     = Join-Path $LogsDir 'server.err.log'
$AppParams  = '-B -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port 8000'
if (-not (Test-Path -LiteralPath $PythonExe)) { Die "找不到 venv Python：$PythonExe" }
if (-not (Test-Path -LiteralPath (Join-Path $BackendDir 'app\main.py'))) { Die "找不到 backend\app\main.py：$BackendDir" }

$nssm = ''
if (-not [string]::IsNullOrWhiteSpace($NssmPath)) {
    if (-not (Test-Path -LiteralPath $NssmPath)) { throw "指定的 -NssmPath 不存在：$NssmPath" }
    $nssm = (Resolve-Path -LiteralPath $NssmPath).Path
} else {
    $localNssm = Join-Path $PSScriptRoot 'nssm\nssm.exe'
    if (Test-Path -LiteralPath $localNssm) {
        $nssm = (Resolve-Path -LiteralPath $localNssm).Path
    } else {
        $cmd = Get-Command nssm -ErrorAction SilentlyContinue
        if ($cmd) { $nssm = $cmd.Source }
    }
}
if (-not $nssm) { Die '找不到 nssm.exe：放到 ops\nssm\nssm.exe、加入 PATH 或传 -NssmPath。' }

if ([string]::IsNullOrWhiteSpace($PgService)) {
    $pgs = @(Get-Service -Name 'postgresql-*' -ErrorAction SilentlyContinue)
    if ($pgs.Count -ne 1) {
        $names = ($pgs | ForEach-Object { $_.Name }) -join ', '
        Die "自动发现到 $($pgs.Count) 个 postgresql-* 服务（$names）；请显式传 -PgService <服务名>。"
    }
    $PgService = $pgs[0].Name
} elseif (-not (Get-Service -Name $PgService -ErrorAction SilentlyContinue)) {
    Die "指定的 PostgreSQL 服务不存在：$PgService"
}

Say "nssm=$nssm | service=$ServiceName | pg=$PgService"
Say "cmd=$PythonExe $AppParams (cwd=$BackendDir)"
if ($DryRun) { Say '-DryRun：不修改服务。'; exit 0 }

if (-not (Test-Path -LiteralPath $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null }
$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    if ($svc.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force; Start-Sleep -Seconds 2 }
    & $nssm remove $ServiceName confirm | Out-Null
    Start-Sleep -Seconds 1
}

& $nssm install $ServiceName $PythonExe $AppParams
if ($LASTEXITCODE -ne 0) { Die "nssm install 失败（exit=$LASTEXITCODE）" }
& $nssm set $ServiceName AppDirectory         $BackendDir
& $nssm set $ServiceName DisplayName          '材料报表自动化工作台（后端）'
& $nssm set $ServiceName Description          'FastAPI + uvicorn 单 worker；工作目录 backend/；日志 var\log\server.out.log / server.err.log'
& $nssm set $ServiceName AppStdout            $StdOut
& $nssm set $ServiceName AppStderr            $StdErr
& $nssm set $ServiceName AppRotateFiles       1
& $nssm set $ServiceName AppRotateOnline      1
& $nssm set $ServiceName AppRotateBytes       10485760
& $nssm set $ServiceName AppExit Default      Restart
& $nssm set $ServiceName AppRestartDelay      5000
& $nssm set $ServiceName AppThrottle          5000
& $nssm set $ServiceName AppStopMethodConsole 15000
& $nssm set $ServiceName Start                SERVICE_AUTO_START
& $nssm set $ServiceName ObjectName           LocalSystem
& $nssm set $ServiceName DependOnService      $PgService
# LocalSystem cannot read per-user Playwright cache; keep machine-level path for PDF export.
& $nssm set $ServiceName AppEnvironmentExtra  'PLAYWRIGHT_BROWSERS_PATH=C:\ProgramData\ms-playwright'

Start-Service -Name $ServiceName
$s = Get-Service -Name $ServiceName
$s.WaitForStatus('Running', [TimeSpan]::FromSeconds(15))
Say "服务状态=$($s.Status) / $($s.StartType)"
if ($s.Status -ne 'Running') {
    if (Test-Path -LiteralPath $StdErr) { Get-Content -LiteralPath $StdErr -Tail 40 }
    Die '安装完成但服务未启动。'
}
$ok = $false
$deadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $deadline) {
    try { if ((Invoke-WebRequest -Uri 'http://127.0.0.1:8000/app' -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { $ok = $true; break } }
    catch { Start-Sleep -Milliseconds 200 }
}
Say "GET /app 探活=$(if ($ok) { '200 OK' } else { '失败（查 var\log\server.err.log）' })"
