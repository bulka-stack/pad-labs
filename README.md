# Лабораторные работы по распределённым приложениям (PAD)

| Папка | Работа |
|---|---|
| [`lab2/`](lab2/README.md) | **EventHub** — микросервисное приложение: веб-интерфейс, API gateway, 6 сервисов, PostgreSQL на каждый сервис, Redis Streams; MVC, Repository, Services, DI |
| [`lab3/`](lab3/README.md) | Контейнеризация и развёртывание EventHub в Kubernetes (Minikube): Deployments, Services, ConfigMap, Secret, пробы, ресурсы, масштабирование |
| [`docs/ci-cd.md`](docs/ci-cd.md) | **CI/CD** на GitHub Actions: линтеры, тесты, запуск системы в Docker Compose, публикация образов в ghcr.io, развёртывание в Kubernetes (kind) с проверкой масштабирования и восстановления, деплой в minikube |

```
.github/workflows/ci.yml   — проверка каждого push и pull request
.github/workflows/cd.yml   — публикация образов и развёртывание после push в main
```

Быстрый старт:
```bat
cd lab2 && docker compose up --build          :: UI http://localhost:3000, API http://localhost:8000/docs
cd lab3 && .\scripts\deploy.ps1               :: Kubernetes (см. lab3/README.md)
```
