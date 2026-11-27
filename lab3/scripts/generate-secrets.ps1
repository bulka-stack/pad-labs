# Генерирует случайные секреты в k8s\secrets\generated\*.env (в Git не попадают).
# Существующие файлы не перезаписываются (иначе пароли разойдутся с уже созданными БД); -Force — перезаписать.
param([switch]$Force, [string]$AdminPassword)
. "$PSScriptRoot\common.ps1"
$Dir = Join-Path $Root 'k8s\secrets\generated'
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
function Put($name, $text) {
  $f = Join-Path $Dir "$name.env"
  if ((Test-Path $f) -and -not $Force) { Write-Host "  есть: $f"; return }
  [IO.File]::WriteAllText($f, $text)          # UTF-8 без BOM: kustomize читает файл как KEY=VALUE
  Write-Host "  создан: $f" }
Step 'Секреты EventHub'
Put 'shared' ("JWT_SECRET=$(New-RandomHex 32)`nREDIS_PASSWORD=$(New-RandomHex 16)`n")
if (-not $AdminPassword) { $AdminPassword = "Adm-$(New-RandomHex 6)" }
Put 'admin' "ADMIN_PASSWORD=$AdminPassword`n"
foreach ($db in $Dbs) { Put "$db-db" "DATABASE_PASSWORD=$(New-RandomHex 16)`n" }
$admin = ((Get-Content (Join-Path $Dir 'admin.env') -Raw).Trim() -split '=', 2)[1]
Write-Host "`nАдминистратор: admin@eventhub.local / $admin" -ForegroundColor Green
