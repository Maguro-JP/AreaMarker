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
$oldSetup = Join-Path $env:RUNNER_TEMP 'AreaMarker-Setup-1.1.1.exe'
Invoke-WebRequest -Uri 'https://github.com/Maguro-JP/AreaMarker/releases/download/v1.1.1/AreaMarker-Setup-1.1.1.exe' -OutFile $oldSetup
if ((Get-FileHash -LiteralPath $oldSetup -Algorithm SHA256).Hash -ne '4D3BDB957630EA1084BDD340524267962A619E58DFE4497D06AF850D74A60AB5') {
  throw 'Unexpected v1.1.1 installer hash'
}
Invoke-Checked $oldSetup @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=desktopicon') $PWD.Path
if (-not (Test-Path (Join-Path $dir 'AreaMarker.exe') -PathType Leaf)) { throw 'Previous version not installed' }
$legacy = Join-Path $dir 'areamarker.json'
Set-Content -LiteralPath $legacy -Encoding utf8NoBOM -Value '{"width":640,"height":480,"output":"legacy-smoke.png"}'
$old = (Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash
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
$env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'AreaMarker-legacy-profile'
New-Item -ItemType Directory $env:LOCALAPPDATA | Out-Null
Invoke-Checked $exe @('--installed','build') $dir
$profile = Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker'
if (-not (Test-Path (Join-Path $profile 'areamarker.json'))) { throw 'Legacy config not copied' }
if ((Get-FileHash -LiteralPath $legacy).Hash -ne $old) { throw 'Old config modified' }
$png = Join-Path $profile 'legacy-smoke.png'
python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG" and im.size==(640,480); im.verify()' $png
if ($LASTEXITCODE -ne 0) { throw 'Migrated profile output invalid' }
Write-Host 'Previous official Setup -> candidate Setup, legacy bytes and PNG verified'
$fixture = Join-Path $dir 'areamarker.release-smoke-backup.json'
Move-Item -LiteralPath $legacy -Destination $fixture
try {
  $env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'AreaMarker-fresh-profile'
  New-Item -ItemType Directory $env:LOCALAPPDATA | Out-Null
  Invoke-Checked $exe @('--installed','build') $dir
  $fresh = Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker/areamarker-wallpaper.png'
  python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG"; im.verify()' $fresh
  if ($LASTEXITCODE -ne 0) { throw 'Fresh output invalid' }
  if (Test-Path (Join-Path $dir 'areamarker-wallpaper.png')) { throw 'Output in install directory' }
} finally {
  Move-Item -LiteralPath $fixture -Destination $legacy
}
Write-Host 'Fresh user profile, Windows shortcut fields and PNG verified'
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
function Get-Startup($name) { (Get-ItemProperty -Path $run -ErrorAction SilentlyContinue).$name }
if (Get-Startup 'AreaMarker') { throw 'Setup must not register startup' }
if (-not (Test-Path $run)) { New-Item -Path $run -Force | Out-Null }
$uninstaller = Join-Path $dir 'unins000.exe'
Set-ItemProperty -Path $run -Name 'AreaMarker' -Value ('"' + $exe + '" --installed --startup')
Set-ItemProperty -Path $run -Name 'AreaMarkerSmokeOther' -Value 'keep'
try {
  Invoke-Checked $uninstaller @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') $env:RUNNER_TEMP
  # 本体は一時フォルダーの写しが消すので、終わるまで少し待つ。
  for ($i = 0; $i -lt 60 -and ((Test-Path $exe) -or (Get-Startup 'AreaMarker')); $i++) { Start-Sleep 1 }
  if (Test-Path $exe) { throw 'Executable remains after uninstall' }
  if (Get-Startup 'AreaMarker') { throw 'Startup value remains after uninstall' }
  if ((Get-Startup 'AreaMarkerSmokeOther') -ne 'keep') { throw 'Another startup value was removed' }
} finally {
  Remove-ItemProperty -Path $run -Name 'AreaMarkerSmokeOther' -ErrorAction SilentlyContinue
}
Write-Host 'Uninstall removes only the AreaMarker startup value'
