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
$exe = Join-Path $dir 'AreaMarker.exe'
if (-not (Test-Path $exe -PathType Leaf)) { throw 'v1.1.1 not installed' }
$legacy = Join-Path $dir 'areamarker.json'
$originalLocalAppData = $env:LOCALAPPDATA
try {
  Set-Content -LiteralPath $legacy -Encoding utf8NoBOM -Value '{"width":640,"height":480,"output":"legacy-smoke.png"}'
  $old = (Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash
  $currentSetup = Join-Path $env:RUNNER_TEMP 'AreaMarker-Setup-1.1.2.exe'
  Invoke-WebRequest -Uri 'https://github.com/Maguro-JP/AreaMarker/releases/download/v1.1.2/AreaMarker-Setup-1.1.2.exe' -OutFile $currentSetup
  if ((Get-Item -LiteralPath $currentSetup).Length -ne 15273118 -or
      (Get-FileHash -LiteralPath $currentSetup -Algorithm SHA256).Hash -ne '7C6D94354E9D983455C47CF9374953522280D0FB5243535A6B108E2B74E10739') {
    throw 'Unexpected official v1.1.2 installer'
  }
  $candidateExe = Join-Path $PWD.Path 'dist/AreaMarker/AreaMarker.exe'
  Invoke-Checked $currentSetup @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=desktopicon') $PWD.Path
  if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'v1.1.2 not installed' }
  $currentExeHash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
  $candidateExeHash = (Get-FileHash -LiteralPath $candidateExe -Algorithm SHA256).Hash
  if ($currentExeHash -eq $candidateExeHash) { throw 'Official v1.1.2 and candidate did not install distinct executables' }

  $env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'AreaMarker-existing-v112-profile'
  $currentProfile = Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker'
  New-Item -ItemType Directory $currentProfile | Out-Null
  $currentConfig = Join-Path $currentProfile 'areamarker.json'
  $currentPng = Join-Path $currentProfile 'current-v112.png'
  Set-Content -LiteralPath $currentConfig -Encoding utf8NoBOM -Value '{"width":704,"height":416,"output":"current-v112.png","animated_effect":"jelly"}'
  $currentConfigHash = (Get-FileHash -LiteralPath $currentConfig -Algorithm SHA256).Hash

  function Assert-CurrentProfile {
    if ((Get-FileHash -LiteralPath $currentConfig -Algorithm SHA256).Hash -ne $currentConfigHash) { throw 'Existing v1.1.2 profile bytes changed' }
    if ((Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash -ne $old) { throw 'Legacy config bytes changed' }
    if (Test-Path -LiteralPath (Join-Path $currentProfile 'legacy-smoke.png')) { throw 'Legacy config overrode the existing v1.1.2 profile' }
    python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG" and im.size==(704,416); im.verify()' $currentPng
    if ($LASTEXITCODE -ne 0) { throw 'Existing v1.1.2 profile output invalid' }
  }

  Invoke-Checked $exe @('--installed','build') $dir
  Assert-CurrentProfile
  Remove-Item -LiteralPath $currentPng

  Invoke-Checked $setup[0].FullName @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=desktopicon',('/LOG="'+$log+'"')) $PWD.Path
  if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $candidateExeHash) { throw 'Installed executable does not match the candidate' }
  Invoke-Checked $exe @('--installed','build') $dir
  Assert-CurrentProfile
  Write-Host 'Official v1.1.2 Setup -> candidate Setup: existing user profile bytes and freshly generated PNG verified'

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
    python -m tools.installed_tray_smoke $exe
    if ($LASTEXITCODE -ne 0) { throw 'Installed shortcut tray interaction failed' }
    if (Test-Path (Join-Path $dir 'areamarker-wallpaper.png')) { throw 'Output in install directory' }
  } finally {
    Move-Item -LiteralPath $fixture -Destination $legacy
  }
  Write-Host 'Fresh user profile, Windows shortcut fields and PNG verified'
  $portable = Join-Path $env:RUNNER_TEMP 'AreaMarker-portable-profile'
  New-Item -ItemType Directory $portable | Out-Null
  Set-Content -LiteralPath (Join-Path $portable 'areamarker.json') -Encoding utf8NoBOM -Value '{"width":576,"height":352,"output":"portable-smoke.png"}'
  Invoke-Checked $exe @('build') $portable
  python -c 'from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.format=="PNG" and im.size==(576,352); im.verify()' (Join-Path $portable 'portable-smoke.png')
  if ($LASTEXITCODE -ne 0 -or (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Maguro-JP/AreaMarker/portable-smoke.png'))) { throw 'Portable invocation did not use its working directory' }
  Write-Host 'Portable-style invocation without --installed kept output in its working directory'
} finally {
  $env:LOCALAPPDATA = $originalLocalAppData
  Remove-Item -LiteralPath $legacy -ErrorAction SilentlyContinue
}
