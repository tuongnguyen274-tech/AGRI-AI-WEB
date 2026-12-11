param([string]$Project = 'D:\classies\DOAN\AGRI-AI-WEB')
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Project -PathType Container)) { throw "Missing project: $Project" }
$utf8 = New-Object System.Text.UTF8Encoding($false)
$targets = @('app.py', 'static/settings.html', 'static/js/settings_page.js', 'migrations/008_real_telemetry_freshness.sql')
$results = @{}
foreach ($rel in $targets) {
  $file = Join-Path $Project $rel
  if (-not (Test-Path -LiteralPath $file)) { throw "Missing required file: $file" }
  $s = [System.IO.File]::ReadAllText($file)
  switch ($rel) {
    'app.py' {
      if ($s.Contains('MAX_REAL_FRESHNESS_SECONDS = 6300')) { $s = $s.Replace('MAX_REAL_FRESHNESS_SECONDS = 6300','MAX_REAL_FRESHNESS_SECONDS = 7200') }
      elseif (-not $s.Contains('MAX_REAL_FRESHNESS_SECONDS = 7200')) { throw 'Unexpected app.py; no files changed' }
    }
    'static/settings.html' {
      if ($s.Contains('max="6300"')) { $s = $s.Replace('max="6300"','max="7200"') }
      elseif (-not $s.Contains('max="7200"')) { throw 'Unexpected settings.html; no files changed' }
      $s = $s.Replace('freshness-6300','freshness-7200')
    }
    'static/js/settings_page.js' {
      if ($s.Contains('6300')) { $s = $s.Replace('6300','7200') }
      elseif (-not $s.Contains('7200')) { throw 'Unexpected settings_page.js; no files changed' }
    }
    'migrations/008_real_telemetry_freshness.sql' {
      if ($s.Contains('BETWEEN 30 AND 600)')) { $s = $s.Replace('BETWEEN 30 AND 600)','BETWEEN 30 AND 7200)') }
      elseif (-not $s.Contains('BETWEEN 30 AND 7200)')) { throw 'Unexpected migration 008; no files changed' }
    }
  }
  $results[$rel] = $s
}
$target009=Join-Path $Project 'migrations/009_expand_real_freshness_to_2_hours.sql'
$source009=Join-Path $PSScriptRoot 'migrations/009_expand_real_freshness_to_2_hours.sql'
if (Test-Path -LiteralPath $target009) {
  if ([System.IO.File]::ReadAllText($target009) -ne [System.IO.File]::ReadAllText($source009)) {
    throw "A different migration 009 already exists. Review it manually; no changes made."
  }
}
$backup = Join-Path 'D:\AGRI-AI-Backups' ('freshness-file-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $backup -Force | Out-Null
foreach ($rel in $targets) {
  $source=Join-Path $Project $rel
  $b=Join-Path $backup $rel
  New-Item -ItemType Directory -Path (Split-Path $b -Parent) -Force | Out-Null
  Copy-Item -LiteralPath $source -Destination $b
}
foreach ($rel in $targets) { [System.IO.File]::WriteAllText((Join-Path $Project $rel), $results[$rel], $utf8) }
if (-not (Test-Path -LiteralPath $target009)) { Copy-Item -LiteralPath $source009 -Destination $target009 }
Write-Host "Source patch completed; backup: $backup"
Write-Host 'Next: start db, back up PostgreSQL, apply migration 009, rebuild web. See INSTALL_CHANGELOG.md.'
