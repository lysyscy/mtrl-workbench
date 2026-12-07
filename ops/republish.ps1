[CmdletBinding()]
param(
    [string] $FromBranch = '',
    [string] $RepoRoot = '',
    [switch] $NoPush,
    [switch] $SkipStatusCommit
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($RepoRoot)) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
$Python = Join-Path $RepoRoot 'backend\.venv\Scripts\python.exe'
$ServerCtl = Join-Path $RepoRoot 'ops\server_ctl.ps1'
$ReleasePy = Join-Path $RepoRoot 'ops\frontend_release.py'
$StatusDoc = Join-Path $RepoRoot 'docs\status.md'

function Invoke-Git {
    param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $GitArgs)
    & git -C $RepoRoot @GitArgs
    if ($LASTEXITCODE -ne 0) { throw "git $($GitArgs -join ' ') failed ($LASTEXITCODE)" }
}

Push-Location $RepoRoot
try {
    $dirty = (& git -C $RepoRoot status --porcelain)
    if ($dirty) { throw "主仓库工作区有未提交改动，请先清理后再重发布：$RepoRoot" }

    $branch = (& git -C $RepoRoot rev-parse --abbrev-ref HEAD).Trim()
    if ($branch -ne 'master') { throw "主仓库当前在 $branch，请先切回 master 再重发布" }

    if (-not [string]::IsNullOrWhiteSpace($FromBranch)) {
        Write-Host "==> 快进合入 $FromBranch 到 master"
        Invoke-Git merge --ff-only $FromBranch
        if (-not $NoPush) { Invoke-Git push origin master }
    } elseif (-not $NoPush) {
        $ahead = (& git -C $RepoRoot rev-list --count '@{u}..HEAD' 2>$null)
        if ($LASTEXITCODE -eq 0 -and [int]$ahead -gt 0) {
            Write-Host "==> 推送 master 新增提交到 origin"
            Invoke-Git push origin master
        }
    }

    Write-Host '==> 构建并重启正式服务'
    $raw = (& $ServerCtl -Action publish | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw "server_ctl.ps1 publish 失败 ($LASTEXITCODE)`n$raw" }
    $jsonLine = ($raw -split "`r?`n" | Where-Object { $_.Trim().StartsWith('{') } | Select-Object -Last 1)
    if (-not $jsonLine) { throw "未解析到发布回执 JSON：`n$raw" }
    $receipt = $jsonLine | ConvertFrom-Json
    $doc = $receipt.status_document
    if ($receipt.status -ne 'loaded') { throw "发布状态异常：$jsonLine" }

    if ($doc.state -eq 'needs_update' -and -not $SkipStatusCommit) {
        $utc = [DateTimeOffset]::Parse($doc.release_finished_at)
        $cn = $utc.ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-ddTHH:mm:ss.ffffff+08:00')
        $newRow = "| $cn | ``$($doc.release_run_id)`` | ``$($doc.release_action)`` | ``$($doc.product_commit)`` | $($doc.release_pid) |"
        $lines = [System.Collections.Generic.List[string]]::new([string[]](Get-Content -LiteralPath $StatusDoc -Encoding UTF8))
        $sepIndex = -1
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^\|\s*---\s*\|') { $sepIndex = $i; break }
        }
        if ($sepIndex -lt 0) { throw "无法定位 $StatusDoc 中的运行记录表头" }
        $firstData = $sepIndex + 1
        $lines.Insert($firstData, $newRow)
        if ($firstData + 2 -lt $lines.Count -and $lines[$firstData + 2].StartsWith('|')) {
            $lines.RemoveAt($firstData + 2)
        }
        [System.IO.File]::WriteAllText($StatusDoc, ($lines -join "`r`n") + "`r`n", [System.Text.UTF8Encoding]::new($false))

        & $Python -B -X utf8 $ReleasePy check-status `
            --product-commit $doc.product_commit `
            --run-id $doc.release_run_id `
            --action $doc.release_action `
            --pid $doc.release_pid
        if ($LASTEXITCODE -ne 0) { throw "docs/status.md 核对失败 ($LASTEXITCODE)" }

        $shortSha = $doc.product_commit.Substring(0, 8)
        Invoke-Git add docs/status.md
        Invoke-Git commit -m "docs(status): record publish $shortSha"
        if (-not $NoPush) { Invoke-Git push origin master }
    }

    Write-Host ''
    Write-Host "发布完成：commit=$($doc.product_commit.Substring(0, 8))  run=$($doc.release_run_id)  pid=$($doc.release_pid)"
    Write-Host '访问地址：http://127.0.0.1:8000/app'
} finally {
    Pop-Location
}
