# Общие переменные для PowerShell-скриптов (подключается: . "$PSScriptRoot\common.ps1").
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path "$PSScriptRoot\..").Path
$Lab2 = if ($env:LAB2) { $env:LAB2 } else { Join-Path (Split-Path $Root -Parent) 'lab2' }
$NS = 'eventhub'
$Version = '1.0.0'
$Services = @('auth-service', 'user-service', 'event-service', 'booking-service', 'payment-service', 'notification-service')
$Dbs = @('auth', 'user', 'event', 'booking', 'payment', 'notification')
function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Invoke-Checked { param([string]$Exe, [string[]]$ArgList)
  & $Exe @ArgList
  if ($LASTEXITCODE -ne 0) { throw "Команда завершилась с ошибкой: $Exe $($ArgList -join ' ')" } }
function New-RandomHex([int]$Bytes) {
  $b = New-Object byte[] $Bytes
  [System.Security.Cryptography.RNGCryptoServiceProvider]::new().GetBytes($b)
  -join ($b | ForEach-Object { $_.ToString('x2') }) }
