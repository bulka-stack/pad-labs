# Создаёт git-репозиторий с историей коммитов по этапам работы (от вашего имени: git config user.name / user.email).
#   .\scripts\init-repo.ps1      — из корня проекта (там, где lab2\, lab3\, .github\)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot "..")
if (Test-Path .git) { throw "Репозиторий уже существует (.git) — ничего не делаю" }
git init -q -b main; if ($LASTEXITCODE) { throw "git init" }
function Commit($msg, [string[]]$paths) {
  foreach ($p in $paths) { if (Test-Path $p) { git add -- $p } }
  git diff --cached --quiet
  if ($LASTEXITCODE -ne 0) {
    $file = New-TemporaryFile
    [IO.File]::WriteAllText($file.FullName, "$msg`n`nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`nClaude-Session: https://claude.ai/code/session_011rtMKyVa8sNHcCnHq7rErU`n")
    git commit -q -F $file.FullName; if ($LASTEXITCODE) { throw "git commit" }; Remove-Item $file
  }
}
Commit 'chore: структура репозитория лабораторных работ' @('README.md', '.gitignore')
Commit 'feat(lab2): общая библиотека microkit — ошибки, JSON-логи, JWT, БД с outbox/inbox, шина событий, OpenAPI, DI' @('lab2/libs')
Commit 'feat(lab2): auth-service и user-service' @('lab2/services/auth-service', 'lab2/services/user-service')
Commit 'feat(lab2): event-service — каталог мероприятий и резерв мест' @('lab2/services/event-service')
Commit 'feat(lab2): booking-service — бронирования и сага оплаты' @('lab2/services/booking-service')
Commit 'feat(lab2): payment-service и notification-service' @('lab2/services/payment-service', 'lab2/services/notification-service')
Commit 'feat(lab2): API gateway — маршрутизация, JWT, rate limit, агрегация, единый Swagger' @('lab2/gateway')
Commit 'feat(lab2): веб-интерфейс на MVC (Repository, Services, DI)' @('lab2/frontend')
Commit 'feat(lab2): Docker Compose и конфигурация окружения' @('lab2/docker-compose.yml', 'lab2/.env.example', 'lab2/.dockerignore', 'lab2/.gitignore', 'lab2/.gitattributes', 'lab2/infrastructure', 'lab2/requirements-dev.txt', 'lab2/ruff.toml')
Commit 'test(lab2): юнит, сквозные, отказоустойчивость, Redis Streams, браузерные тесты UI' @('lab2/tests')
Commit 'docs(lab2): README, архитектура, события, API, паттерны; демо-скрипты' @('lab2/README.md', 'lab2/docs', 'lab2/scripts')
Commit 'feat(lab3): Kubernetes-манифесты — Deployments, Services, ConfigMap, Secret, StatefulSet, HPA' @('lab3/k8s')
Commit 'feat(lab3): скрипты сборки образов, развёртывания и демонстрации' @('lab3/scripts')
Commit 'test(lab3): проверка манифестов и эксперимент масштабирования' @('lab3/tests', 'lab3/experiments')
Commit 'docs(lab3): README и описание Docker-образов' @('lab3/README.md', 'lab3/docker', 'lab3/.gitignore', 'lab3/.gitattributes')
Commit 'ci: GitHub Actions — линтеры, тесты, проверка манифестов, запуск системы в Docker Compose' @('.github/workflows/ci.yml', '.github/actionlint.yaml')
Commit 'cd: публикация образов в ghcr.io, развёртывание в kind, деплой в minikube' @('.github/workflows/cd.yml', 'docs/ci-cd.md', 'scripts')
Commit 'chore: остальные файлы' @('.')
git log --oneline
Write-Host "`nДальше: git remote add origin https://github.com/<логин>/<репозиторий>.git; git push -u origin main" -ForegroundColor Green
