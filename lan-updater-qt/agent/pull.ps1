#Requires -Version 5.1
<#
    LAN Updater - device side puller
    Runs on the TARGET machine, downloads the assigned files over HTTP
    and verifies SHA256 before replacing the existing file.

    Example:
      powershell -ExecutionPolicy Bypass -File .\pull.ps1 `
          -Server http://192.168.1.10:8787 -Job 1a2b3c4d5e `
          -Token 5f6a... -Ip 192.168.1.21 -Target "D:\App"
#>
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$Job,
    [Parameter(Mandatory = $true)][string]$Token,
    [string]$Ip = "",
    [string]$Target = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$base = $Server.TrimEnd('/')
$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

function Write-Log {
    param([string]$Msg, [string]$Level = "INFO")
    Write-Host ("[{0}] [{1}] {2}" -f (Get-Date -Format "HH:mm:ss"), $Level, $Msg)
}

Write-Log "LAN Updater puller"
Write-Log "server = $base"
Write-Log "job    = $Job"

# ---- 1. fetch manifest ----
$url = "$base/api/agent/job/$Job"
if ($Ip) { $url += "?ip=$Ip" }
Write-Log "GET $url"
$headers = @{ Authorization = "Bearer $Token" }
$resp = Invoke-RestMethod -Uri $url -Headers $headers -Method Get -TimeoutSec 60
if (-not $resp.ok) { throw "fetch job failed: $($resp.error)" }
$data = $resp.data
$files = @($data.files)
if ($files.Count -eq 0) {
    Write-Log "no files assigned to this device, nothing to do" "WARN"
    exit 0
}
if (-not $Target) { $Target = $files[0].target_root }
if (-not $Target -or $Target -notmatch '^[A-Za-z]:[\\/]') { throw "target must be a local absolute path" }
$Target = [IO.Path]::GetFullPath($Target)
$rootPrefix = $Target.TrimEnd('\') + '\'
Write-Log ("{0} file(s) -> {1}" -f $files.Count, $Target)

# ---- 2. download loop ----
$results = New-Object System.Collections.ArrayList
$okCount = 0; $skipCount = 0; $failCount = 0
$index = 0

foreach ($f in $files) {
    $index++
    $rel = $f.rel
    $dst = [IO.Path]::GetFullPath((Join-Path $Target ($rel -replace '/', '\')))
    if (-not $dst.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "invalid target path" }
    $dstDir = Split-Path -Parent $dst
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $status = "failed"
    $errMsg = ""
    $sent = 0
    $tmp = $null

    try {
        $null = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 60
        if (-not (Test-Path -LiteralPath $dstDir)) {
            New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
        }

        $needDownload = $true
        if ((-not $Force) -and ($data.skip_same -ne $false) -and (Test-Path -LiteralPath $dst)) {
            $localSize = (Get-Item -LiteralPath $dst).Length
            if ($localSize -eq $f.size) {
                $localHash = (Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash.ToLower()
                if ($localHash -eq $f.sha256) {
                    $needDownload = $false
                    $status = "skipped"
                    $skipCount++
                    Write-Log ("[{0}/{1}] {2} - up to date, skip" -f $index, $files.Count, $rel)
                }
            }
        }

        if ($needDownload) {
            Write-Log ("[{0}/{1}] {2} ({3:N0} bytes) downloading..." -f $index, $files.Count, $rel, $f.size)
            $tmp = "$dst.lanupd.$([Guid]::NewGuid().ToString('N')).downloading"
            for ($attempt = 1; $attempt -le 3; $attempt++) {
                try {
                    Invoke-WebRequest -Uri $f.url -Headers $headers -OutFile $tmp -UseBasicParsing -TimeoutSec 900
                    break
                } catch {
                    if ($attempt -eq 3) { throw }
                    Start-Sleep -Seconds $attempt
                }
            }
            $sent = (Get-Item -LiteralPath $tmp).Length
            $got = (Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash.ToLower()
            if ($got -ne $f.sha256) {
                Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
                throw "hash mismatch: expected $($f.sha256) got $got"
            }

            if (Test-Path -LiteralPath $dst) {
                if ($data.backup -ne $false) {
                    $backup = "$dst.lanupd.bak.$([Guid]::NewGuid().ToString('N'))"
                    Copy-Item -LiteralPath $dst -Destination $backup
                    if ((Get-FileHash -LiteralPath $backup).Hash -ne (Get-FileHash -LiteralPath $dst).Hash) {
                        throw "backup verification failed"
                    }
                }
                $null = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 60
                [IO.File]::Replace($tmp, $dst, $null)
            } else {
                $null = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 60
                [IO.File]::Move($tmp, $dst)
            }
            $status = "done"
            $okCount++
            Write-Log ("[{0}/{1}] {2} - OK" -f $index, $files.Count, $rel)
        }
    }
    catch {
        $errMsg = $_.Exception.Message
        $failCount++
        Write-Log ("[{0}/{1}] {2} - FAILED: {3}" -f $index, $files.Count, $rel, $errMsg) "ERROR"
    }
    finally {
        $sw.Stop()
        if ($tmp -and (Test-Path -LiteralPath $tmp)) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
        [void]$results.Add([pscustomobject]@{
            device_id = $f.device_id
            rel       = $rel
            status    = $status
            error     = $errMsg
            sent      = $sent
            ms        = [int]$sw.ElapsedMilliseconds
        })
    }
    # 每项完成即回报，避免整批结束前中心机完全无进度。
    $body = @{ job_id = $Job; token = $Token; ip = $Ip; results = @($results[$results.Count - 1]) } | ConvertTo-Json -Depth 6 -Compress
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            $reply = Invoke-RestMethod -Uri "$base/api/agent/report" -Headers $headers -Method Post -Body $body -ContentType "application/json; charset=utf-8" -TimeoutSec 60
            if (-not $reply.ok) { throw "report rejected" }
            break
        } catch {
            if ($attempt -eq 3) {
                Write-Log ("report failed; stop and verify target: {0}" -f $_.Exception.Message) "ERROR"
                exit 2
            }
            Start-Sleep -Seconds $attempt
        }
    }
}

# ---- 3. report back ----
Write-Log ("summary: {0} done, {1} skipped, {2} failed" -f $okCount, $skipCount, $failCount)
Write-Log "file results reported"

if ($failCount -gt 0) { exit 1 }
exit 0
