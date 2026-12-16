$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:ProgramFiles 'AreaMarker'
$log = Join-Path $env:RUNNER_TEMP 'areamarker-setup.log'
if (Test-Path $dir) { throw 'Runner is not clean' }
function Invoke-Checked($file, $argv, $cwd) {
  $p = Start-Process -FilePath $file -ArgumentList $argv -WorkingDirectory $cwd -PassThru
  if (-not $p.WaitForExit(120000)) { $p.Kill(); throw "Timed out: $file" }
  if ($p.ExitCode -ne 0) { throw "$file exit $($p.ExitCode)" }
}
$setup = @(Get-ChildItem dist-installer/AreaMarker-Setup-*.exe)
if ($setup.Count -ne 1) { throw 'Expected one installer' }
Invoke-Checked $setup[0].FullName @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=desktopicon',('/LOG="'+$log+'"')) $PWD.Path
$exe = Join-Path $dir 'AreaMarker.exe'
if (-not (Test-Path $exe -PathType Leaf)) { throw 'Installed executable missing' }
$wsh = New-Object -ComObject WScript.Shell
foreach ($folder in @('CommonPrograms','CommonDesktopDirectory')) {
  $lnk = Join-Path ([Environment]::GetFolderPath($folder)) 'AreaMarker.lnk'
  if (-not (Test-Path $lnk -PathType Leaf)) { throw "Missing shortcut: $lnk" }
  $link = $wsh.CreateShortcut($lnk)
  if ($link.TargetPath -ne $exe -or $link.WorkingDirectory -ne $dir -or $link.Arguments -ne '--installed') { throw "Invalid shortcut: $lnk" }
}
$env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'AreaMarker-fresh-profile'
New-Item -ItemType Directory $env:LOCALAPPDATA | Out-Null
Invoke-Checked $exe @('--installed','build') $dir
$fresh = Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker/areamarker-wallpaper.png'
python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG"; im.verify()' $fresh
if ($LASTEXITCODE -ne 0) { throw 'Fresh output invalid' }
if (Test-Path (Join-Path $dir 'areamarker-wallpaper.png')) { throw 'Output in install directory' }
# Staged legacy settings, not a real previous-version installation.
$legacy = Join-Path $dir 'areamarker.json'
Set-Content -Path $legacy -Encoding utf8NoBOM -Value '{"width":640,"height":480,"output":"legacy-smoke.png"}'
$old = (Get-FileHash -LiteralPath $legacy).Hash
$env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'AreaMarker-legacy-profile'
New-Item -ItemType Directory $env:LOCALAPPDATA | Out-Null
Invoke-Checked $exe @('--installed','build') $dir
$profile = Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker'
if (-not (Test-Path (Join-Path $profile 'areamarker.json'))) { throw 'Legacy config not copied' }
if ((Get-FileHash -LiteralPath $legacy).Hash -ne $old) { throw 'Old config modified' }
$png = Join-Path $profile 'legacy-smoke.png'
python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG" and im.size==(640,480); im.verify()' $png
if ($LASTEXITCODE -ne 0) { throw 'Migrated profile output invalid' }
