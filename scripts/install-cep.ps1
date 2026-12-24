$ErrorActionPreference = "Stop"
$extensionId = "com.aivideoautomation.premiere.cep"
$source = (Resolve-Path (Join-Path $PSScriptRoot "..\premiere-cep")).Path
$extensions = Join-Path $env:APPDATA "Adobe\CEP\extensions"
$target = Join-Path $extensions $extensionId

New-Item -ItemType Directory -Force -Path $extensions | Out-Null
New-Item -Path "HKCU:\Software\Adobe\CSXS.11" -Force | Out-Null
New-ItemProperty -Path "HKCU:\Software\Adobe\CSXS.11" -Name PlayerDebugMode -PropertyType String -Value "1" -Force | Out-Null
if (Test-Path -LiteralPath $target) {
  $item = Get-Item -LiteralPath $target -Force
  if ($item.LinkType -eq "Junction" -and $item.Target -eq $source) {
    Write-Host "CEP junction already points to $source"
  } else {
    throw "The CEP extension path already exists and does not point to this repo: $target. Move it manually, then rerun this script."
  }
} else {
  New-Item -ItemType Junction -Path $target -Target $source | Out-Null
}
Write-Host "Restart Premiere Pro, open a project, then choose Window > Extensions > AI Video Automation (CEP). Start ThePodProduction and click Connect in the panel."
