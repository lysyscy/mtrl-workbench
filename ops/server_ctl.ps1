# ops/server_ctl.ps1 - Service status, logs, direct NSSM restart, and React publish entrypoint.
[CmdletBinding()]
param(
    [ValidateSet('status','start','stop','restart','publish','log','port','pg','all')]
    [string] $Action      = 'status',
    [string] $ServiceName = 'mtrl-workbench-server',
    [string] $RepoRoot    = '',
    [int]    $Tail        = 200,
    [ValidateRange(1,120)] [int] $WaitSec = 20,
    [switch] $CheckOnly,
    [switch] $Restart
)
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($RepoRoot)) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
$LogsDir = Join-Path $RepoRoot 'var/log'
if ($CheckOnly -and $Action -ne 'publish') { throw '-CheckOnly 仅用于 -Action publish' }
if ($Restart -and $Action -ne 'publish') { throw '-Restart 仅用于 -Action publish' }

function Line([string] $m) { Write-Host $m }
function Assert-Admin {
    $ok = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $ok) { Line '起停/重启服务需要管理员权限 —— 请用「以管理员身份运行」的 PowerShell。'; exit 1 }
}
function Require-Service {
    $s = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if (-not $s) { throw "服务 $ServiceName 不存在 —— 先跑 ops\nssm_install.ps1" }
    return $s
}
function Show-Service {
    $s = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($s) { Line ("服务 {0}：{1} / {2}" -f $ServiceName, $s.Status, $s.StartType) } else { Line ("服务 {0}：不存在" -f $ServiceName) }
}
function Show-FrontendDir {
    $envFile = Join-Path $RepoRoot '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { Line '前端目录：.env 不存在'; return }
    $m = Get-Content -LiteralPath $envFile -Encoding UTF8 | Where-Object { $_ -match '^\uFEFF?\s*(?:export\s+)?FRONTEND_APP_DIR\s*=' } | Select-Object -Last 1
    if ($m -and $m -match '^\uFEFF?\s*(?:export\s+)?FRONTEND_APP_DIR\s*=(.*)$') {
        $raw = $matches[1].Trim()
        if ($raw -match '^"((?:[^"\\]|\\.)*)"(?:\s*(?:#.*)?)?$') {
            $v = $matches[1]
        } elseif ($raw -match "^'([^']*)'(?:\s*(?:#.*)?)?$") {
            $v = $matches[1]
        } else {
            $v = ($raw -replace '(?:^|\s+)#.*$', '').Trim()
        }
        Line ("前端目录：{0}" -f $(if ($v) { $v } else { '（未配置）' }))
    } else { Line '前端目录：（.env 未配置 FRONTEND_APP_DIR）' }
}
function Show-Port {
    $c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    if (-not $c) { Line '端口 8000：未取得监听进程，继续核对 HTTP 探活'; return }
    foreach ($p in ($c | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $cmd   = (Get-CimInstance Win32_Process -Filter "ProcessId=$p" -ErrorAction SilentlyContinue).CommandLine
        $start = (Get-Process -Id $p -ErrorAction SilentlyContinue).StartTime
        Line ("端口 8000：PID={0}{1}" -f $p, $(if ($start) { " 启动于 $start" } else { '' }))
        if ($cmd) { Line ("          命令行 = {0}" -f $cmd) }
    }
}
function Show-Probe {
    try {
        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/app' -UseBasicParsing -TimeoutSec 5
        Line ("探活 GET /app = {0} {1}" -f $r.StatusCode, $r.StatusDescription)
    } catch { throw ("探活 GET /app = 失败（{0}）" -f $_.Exception.Message) }
}
function Show-Pg {
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    $pgs = if ($svc) { @($svc.ServicesDependedOn | Where-Object { $_.Name -like 'postgresql-*' }) } else { @() }
    if ($pgs.Count -eq 0) { $pgs = @(Get-Service -Name 'postgresql-*' -ErrorAction SilentlyContinue) }
    if ($pgs.Count -eq 0) { Line 'PG：未找到 postgresql-* 服务'; return }
    foreach ($pg in $pgs) { Line ("PG {0}：{1} / {2}" -f $pg.Name, $pg.Status, $pg.StartType) }
}
function Show-Log {
    foreach ($f in @('server.err.log', 'server.out.log', ('app_{0}.log' -f (Get-Date -Format 'yyyy-MM-dd')))) {
        $p = Join-Path $LogsDir $f
        if (Test-Path -LiteralPath $p) { Line ("--- {0} （尾 {1} 行）---" -f $f, $Tail); Get-Content -LiteralPath $p -Encoding UTF8 -Tail $Tail }
    }
}
function Do-Start {
    Assert-Admin; $s = Require-Service
    if ($s.Status -eq 'Running') { Line '已经是 Running，跳过'; return }
    Start-Service -Name $ServiceName; $s.WaitForStatus('Running', [TimeSpan]::FromSeconds($WaitSec)); Line '已发出启动指令'
}
function Do-Stop {
    Assert-Admin; $s = Require-Service
    Stop-Service -Name $ServiceName; $s.WaitForStatus('Stopped', [TimeSpan]::FromSeconds($WaitSec)); Line '已停'
}
function Do-Restart {
    Assert-Admin; $s = Require-Service
    if ($s.Status -ne 'Stopped') { Stop-Service -Name $ServiceName; $s.WaitForStatus('Stopped', [TimeSpan]::FromSeconds($WaitSec)) }
    Start-Service -Name $ServiceName; $s.WaitForStatus('Running', [TimeSpan]::FromSeconds($WaitSec))
    $deadline = (Get-Date).AddSeconds($WaitSec)
    do {
        try {
            $h = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/healthz' -UseBasicParsing -TimeoutSec 3
            $a = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/app' -UseBasicParsing -TimeoutSec 3
            if ($h.StatusCode -eq 200 -and $a.StatusCode -eq 200) { Line ("已重启 {0}：/healthz=200，/app=200" -f $ServiceName); return }
        } catch { Start-Sleep -Milliseconds 100 }
    } while ((Get-Date) -lt $deadline)
    throw "服务已重启，但 ${WaitSec}s 内探活 /healthz 与 /app 未就绪（查 var\log\server.err.log）"
}
function Do-Publish {
    $py = Join-Path $RepoRoot 'backend/.venv/Scripts/python.exe'
    $argsList = @('-B', '-X', 'utf8', (Join-Path $RepoRoot 'ops/frontend_release.py'), 'publish', '--service-name', $ServiceName, '--wait-sec', "$WaitSec")
    if ($CheckOnly) { $argsList += '--check-only' }
    if ($Restart) { $argsList += '--restart' }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $py @argsList
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    exit $code
}

switch ($Action) {
    'status'  { Show-Service; Show-FrontendDir; Show-Port; Show-Probe }
    'start'   { Do-Start }
    'stop'    { Do-Stop }
    'restart' { Do-Restart }
    'publish' { Do-Publish }
    'log'     { Show-Log }
    'port'    { Show-Port }
    'pg'      { Show-Pg }
    'all'     { Show-Service; Show-FrontendDir; Show-Pg; Show-Port; Show-Probe; Show-Log }
}
