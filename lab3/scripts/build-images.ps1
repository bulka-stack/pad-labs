# Собирает Docker-образы всех сервисов из исходников lab2 и загружает их в minikube.
#   .\scripts\build-images.ps1           # docker build + minikube image load
#   .\scripts\build-images.ps1 -NoLoad   # только собрать
param([switch]$NoLoad)
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path (Join-Path $Lab2 'docker-compose.yml'))) { throw "Не найдена папка lab2: $Lab2 (задайте `$env:LAB2)" }
$env:DOCKER_BUILDKIT = '1'
$images = @()
foreach ($s in $Services + 'gateway') {
  $df = if ($s -eq 'gateway') { 'gateway/Dockerfile' } else { "services/$s/Dockerfile" }
  Step "docker build eventhub/${s}:$Version"
  Invoke-Checked docker @('build', '-f', (Join-Path $Lab2 $df), '-t', "eventhub/${s}:$Version", $Lab2)
  $images += "eventhub/${s}:$Version"
}
Step "docker build eventhub/frontend:$Version"
Invoke-Checked docker @('build', '-t', "eventhub/frontend:$Version", (Join-Path $Lab2 'frontend'))
$images += "eventhub/frontend:$Version"
Step 'Размеры образов'
docker images --format '{{.Repository}}:{{.Tag}}  {{.Size}}' | Select-String '^eventhub/'
if (-not $NoLoad) {
  foreach ($img in $images) { Step "minikube image load $img"; Invoke-Checked minikube @('image', 'load', $img) }
}
