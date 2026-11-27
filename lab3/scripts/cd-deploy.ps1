# CD на ваш minikube: запускается self-hosted runner'ом GitHub Actions на вашем компьютере (см. README, раздел CI/CD).
# Берёт образы, опубликованные в GHCR этим же pipeline, загружает их в minikube и обновляет Deployment'ы (rolling update).
#   .\scripts\cd-deploy.ps1 -ImagePrefix ghcr.io/<owner>/eventhub -Tag sha-1a2b3c4
# Секреты не генерируются заново (иначе пароли разойдутся с данными в БД): они хранятся вне репозитория в -SecretsDir.
param(
  [Parameter(Mandatory = $true)][string]$ImagePrefix,
  [Parameter(Mandatory = $true)][string]$Tag,
  [string]$SecretsDir = (Join-Path $env:USERPROFILE '.eventhub\secrets')
)
. "$PSScriptRoot\common.ps1"

Step "Секреты из $SecretsDir"
$gen = Join-Path $Root 'k8s\secrets\generated'
if (-not (Test-Path (Join-Path $SecretsDir 'shared.env'))) {
  throw "Нет $SecretsDir\shared.env. Один раз скопируйте туда файлы k8s\secrets\generated\*.env с которыми кластер был развёрнут (или выполните generate-secrets.ps1 и скопируйте)."
}
New-Item -ItemType Directory -Force -Path $gen | Out-Null
Copy-Item (Join-Path $SecretsDir '*.env') $gen -Force

Step "Образы ${ImagePrefix}-*:$Tag → minikube"
foreach ($s in $Services + @('gateway', 'frontend')) {
  $img = "${ImagePrefix}-${s}:$Tag"
  Invoke-Checked docker @('pull', $img)
  Invoke-Checked minikube @('image', 'load', $img)
}

Step 'kustomization: подменяем образы на опубликованные'
$k = Join-Path $Root 'k8s\kustomization.yaml'
$text = [IO.File]::ReadAllText($k)
if ($text -notmatch "(?m)^images:") {
  $lines = @('', "# добавлено CD: образы из registry", 'images:')
  foreach ($s in $Services + @('gateway', 'frontend')) {
    $lines += "  - name: eventhub/$s", "    newName: ${ImagePrefix}-$s", "    newTag: $Tag"
  }
  [IO.File]::WriteAllText($k, $text + ($lines -join "`n") + "`n")
}

Step 'kubectl apply -k k8s (rolling update)'
Invoke-Checked kubectl @('apply', '-k', (Join-Path $Root 'k8s'))
foreach ($d in $Services + @('gateway', 'frontend')) {
  Invoke-Checked kubectl @('-n', $NS, 'rollout', 'status', "deployment/$d", '--timeout=300s')
}
kubectl -n $NS get deployments -o wide
Write-Host "`nРазвёрнута версия $Tag" -ForegroundColor Green
