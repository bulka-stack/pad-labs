# Разворачивает EventHub в текущем кластере (kubectl context) и ждёт готовности всех pod'ов.
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path (Join-Path $Root 'k8s\secrets\generated\shared.env'))) { & "$PSScriptRoot\generate-secrets.ps1" }
Step 'kubectl apply -k k8s'
Invoke-Checked kubectl @('apply', '-k', (Join-Path $Root 'k8s'))
Step 'Ожидание баз данных и Redis'
foreach ($db in $Dbs) { Invoke-Checked kubectl @('-n', $NS, 'rollout', 'status', "statefulset/$db-db", '--timeout=300s') }
Invoke-Checked kubectl @('-n', $NS, 'rollout', 'status', 'statefulset/redis', '--timeout=300s')
Step 'Ожидание сервисов'
foreach ($d in $Services + @('gateway', 'frontend')) { Invoke-Checked kubectl @('-n', $NS, 'rollout', 'status', "deployment/$d", '--timeout=300s') }
kubectl -n $NS get pods -o wide
Write-Host "`nГотово. Доступ снаружи: .\scripts\port-forward.ps1  ->  UI http://localhost:3000, API http://localhost:8000/docs" -ForegroundColor Green
