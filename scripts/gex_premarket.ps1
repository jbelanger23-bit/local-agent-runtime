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
$py = $Python
if (-not $py) { $py = Join-Path $repo ".venv\Scripts\python.exe" }
if (-not (Test-Path $py)) {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) { $py = $launcher.Source } else { throw "No Python found: create .venv or pass -Python <path>" }
}

$outDir = Join-Path $repo "data\gex"
New-Item -ItemType Directory -Force $outDir | Out-Null
$file = Join-Path $outDir ("{0}_{1}.txt" -f $Root, (Get-Date -Format "yyyy-MM-dd_HHmm"))

$cliArgs = @("-m", "src.app", "gex", $Root, "--expiry", $Expiry)
if ($Scale -gt 0) { $cliArgs += @("--scale", $Scale) }

Set-Location $repo
& $py @cliArgs | Tee-Object -FilePath $file
Write-Host "`nsaved $file"
