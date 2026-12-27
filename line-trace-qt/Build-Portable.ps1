param([string]$Python = "python")
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $target = Join-Path $PSScriptRoot "release\LineTraceQt"
    if (Test-Path -LiteralPath $target) {
        throw "Existing release preserved. Move it aside, including any data, before packaging."
    }
    $stamp = Join-Path $PSScriptRoot "..\toolver\toolver.py"
    if (-not (Test-Path -LiteralPath $stamp)) { throw "Missing toolver.py" }
    & $Python -m PyInstaller --windowed --onedir --name LineTraceQt --distpath release --workpath build main.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    & $Python -B -X utf8 package_assets.py prepare
    if ($LASTEXITCODE -ne 0) { throw "Package notices failed" }
    & $Python -X utf8 $stamp stamp line-trace-qt
    if ($LASTEXITCODE -ne 0) { throw "Version stamp failed" }
    & $Python -X utf8 $stamp verify line-trace-qt
    if ($LASTEXITCODE -ne 0) { throw "Package verification failed" }
    & $Python -B -X utf8 package_assets.py zip
    if ($LASTEXITCODE -ne 0) { throw "ZIP verification failed" }
    Write-Host $target
} finally {
    Pop-Location
}
