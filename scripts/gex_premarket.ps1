# gex_premarket.ps1 - print + archive dealer-gamma levels before the open.
#
#   .\scripts\gex_premarket.ps1                 # QQQ, next expiry
#   .\scripts\gex_premarket.ps1 -Root SPY -Expiry all -Scale 6540
#
# Register once (runs 08:30 local, Mon-Fri):
#   schtasks /Create /TN "GEX premarket" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 08:30 `
#     /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\path\to\Treading\scripts\gex_premarket.ps1"
param(
    [string]$Root   = "QQQ",
    [string]$Expiry = "next",
    [double]$Scale  = 0,
    [string]$Python = ""          # override interpreter (default: repo .venv, then py launcher)
)

$repo = Split-Path -Parent $PSScriptRoot

# Interpreter: -Python, then $env:AGENTRT_PYTHON, then the nearest .venv walking
# up from the repo (a git worktree lives under the main checkout, whose .venv
# is the one that has the deps), then the py launcher.
$candidates = @()
if ($Python)             { $candidates += $Python }
if ($env:AGENTRT_PYTHON) { $candidates += $env:AGENTRT_PYTHON }
$dir = $repo
while ($dir) {
    $candidates += (Join-Path $dir ".venv\Scripts\python.exe")
    $parent = Split-Path -Parent $dir
    if ($parent -eq $dir) { break }
    $dir = $parent
}
$py = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $py) {
    $launcher = Get-Command py, python -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) { $py = $launcher.Source } else { throw "No Python found: create .venv, set AGENTRT_PYTHON, or pass -Python <path>" }
}

$outDir = Join-Path $repo "data\gex"
New-Item -ItemType Directory -Force $outDir | Out-Null
$file = Join-Path $outDir ("{0}_{1}.txt" -f $Root, (Get-Date -Format "yyyy-MM-dd_HHmm"))

$cliArgs = @("-m", "src.app", "gex", $Root, "--expiry", $Expiry)
if ($Scale -gt 0) { $cliArgs += @("--scale", $Scale) }

Set-Location $repo
& $py @cliArgs | Tee-Object -FilePath $file
Write-Host "`nsaved $file"
