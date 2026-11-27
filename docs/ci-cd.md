# CI/CD (GitHub Actions)

Два workflow в `.github/workflows/`:

```mermaid
flowchart LR
    P([push / pull request]) --> L[lint<br/>ruff · hadolint · shellcheck · node --check]
    P --> T[test-lab2<br/>111 тестов: unit, e2e, Redis, браузер]
    P --> M[k8s-manifests<br/>18 тестов + kustomize build + kubeconform]
    L & T & M --> C[compose-e2e<br/>docker compose up --wait<br/>PostgreSQL + Redis + demo.py]
    C -.-> OK1([CI зелёный])

    MAIN([push в main / тег v*]) --> B[build-push ×8<br/>buildx + кэш → ghcr.io<br/>Trivy]
    B --> K[deploy-kind<br/>кластер Kubernetes в CI:<br/>apply -k → demo.py → scale → delete pod]
    K --> D[deploy-minikube<br/>self-hosted runner<br/>на вашем компьютере]
```

## CI — `ci.yml` (каждый push и pull request, если менялись `lab2/`, `lab3/` или сам workflow)

| Job | Что проверяет | Зачем |
|---|---|---|
| `lint` | **ruff** (Python: неиспользуемый код, ошибки имён, типичные баги), **hadolint** (Dockerfile'ы), **shellcheck** (bash-скрипты), `node --check` (JS фронтенда) | дешёвые проверки, которые находят ошибки до запуска |
| `test-lab2` | все тесты lab2 (111): юнит-тесты, сквозные через gateway, отказоустойчивость, **настоящий Redis Streams**, **браузерные тесты UI** (Chromium/Playwright) | бизнес-логика и взаимодействие сервисов |
| `k8s-manifests` | статические тесты манифестов lab3 (селекторы, ссылки на ConfigMap/Secret, пробы, лимиты, нет паролей в Git), `kustomize build` и **kubeconform** — строгая проверка всех 52 объектов по схемам API Kubernetes 1.30 | манифесты корректны ещё до `kubectl apply` |
| `compose-e2e` | `docker compose up --build --wait`: собираются все образы, поднимаются **6 PostgreSQL** и Redis, сервисы проходят healthcheck; затем `scripts/demo.py` (27 проверок сквозного сценария) и проверка UI/Swagger. При падении печатаются логи всех контейнеров | вся система вместе, с настоящими БД — как в продакшене |

Pull request нельзя считать готовым, пока CI не зелёный (можно включить обязательные проверки: Settings → Branches → Branch protection → Require status checks).

## CD — `cd.yml` (push в `main`, теги `v*`, ручной запуск)

| Job | Что делает |
|---|---|
| `build-push` (матрица из 8 образов, параллельно) | собирает образы через **Docker Buildx** с кэшем слоёв в GitHub Actions cache, публикует в **GitHub Container Registry**: `ghcr.io/<владелец>/eventhub-<сервис>` с тегами `sha-<7 символов коммита>` (неизменяемая версия), `latest` (последняя из main), `1.2.3` (для тега `v1.2.3`). **Trivy** сканирует образ на уязвимости (отчёт в логе) |
| `deploy-kind` | поднимает одноразовый кластер Kubernetes (**kind**) прямо в CI, загружает только что опубликованные образы, разворачивает `lab3/k8s` и выполняет `lab3/scripts/ci-kind-e2e.sh`: ожидание готовности всех pod'ов → сквозной сценарий `demo.py` → **масштабирование** payment-service до 3 реплик (и проверка, что платежи обработали разные pod'ы) → **восстановление**: удаление pod'ов gateway и booking-service, Kubernetes создаёт новые, система снова проходит проверку. При ошибке печатает `kubectl get all`, события, `describe` и логи |
| `deploy-minikube` (необязательный) | на **вашем компьютере** через self-hosted runner: забирает образы этой версии из ghcr.io, загружает в minikube и обновляет Deployment'ы (rolling update без простоя) — `lab3/scripts/cd-deploy.ps1`. Включается переменной `DEPLOY_TO_MINIKUBE=true` |

Почему так:
* **Тег = хэш коммита** — по pod'у всегда видно, какой код в нём работает, и можно откатиться: `kubectl -n eventhub rollout undo deployment/booking-service`.
* **kind в CI** — каждый коммит в main проверяется в настоящем Kubernetes, а не только статически; кластер одноразовый и бесплатный.
* **GHCR** — registry встроен в GitHub, аутентификация через `GITHUB_TOKEN`, отдельных паролей не нужно.
* **Секреты**: в CI генерируются одноразовые случайные; для minikube берутся из папки вне репозитория (`%USERPROFILE%\.eventhub\secrets`), поэтому пароли к уже существующим БД не меняются.

## Как включить

1. Создайте репозиторий на GitHub (например, `pad-labs`) и загрузите проект (см. `scripts/init-repo.ps1` в корне — он создаёт историю коммитов по этапам):
   ```bat
   git remote add origin https://github.com/<логин>/pad-labs.git
   git push -u origin main
   ```
2. Вкладка **Actions** — workflow запустятся сами. CI ≈ 10–15 мин (первый раз дольше), CD ≈ 15–20 мин.
3. Образы появятся во вкладке **Packages** профиля (по умолчанию приватные; для публичного доступа: Package settings → Change visibility).

### Деплой в ваш minikube (по желанию)

1. Settings → Actions → Runners → **New self-hosted runner** → Windows → выполните показанные команды; на шаге `config.cmd` добавьте метку:
   `config.cmd --url https://github.com/<логин>/pad-labs --token <токен> --labels minikube`, затем `run.cmd` (окно держать открытым).
   На компьютере должны работать `docker`, `minikube`, `kubectl` (minikube запущен).
2. Один раз скопируйте секреты, с которыми кластер уже развёрнут: `k8s\secrets\generated\*.env` → `%USERPROFILE%\.eventhub\secrets\`.
3. Settings → Secrets and variables → Actions → **Variables** → `DEPLOY_TO_MINIKUBE` = `true`.
4. Следующий push в main обновит EventHub в minikube. Settings → Environments → `minikube` → *Required reviewers* — если нужно ручное подтверждение перед деплоем.

> Для публичного репозитория GitHub не рекомендует self-hosted runner'ы (чужой pull request мог бы выполнить код на вашем компьютере): `deploy-minikube` запускается только для push в `main`, не для pull request'ов — но репозиторий лучше держать приватным.

## Что показать на защите

* Вкладка **Actions**: зелёные запуски CI и CD, граф job'ов, логи `compose-e2e` (27 проверок `demo.py`) и `deploy-kind` (масштабирование, удаление pod'ов и восстановление).
* Вкладка **Packages**: 8 образов с тегами `sha-…`, `latest`.
* Сломать что-нибудь в pull request'е (например, тест) → CI красный, merge не проходит → исправить → зелёный.
* `kubectl -n eventhub describe deployment gateway | findstr Image` — версия образа совпадает с коммитом.

## Вопросы на защите

| Вопрос | Ответ |
|---|---|
| Чем CI отличается от CD? | CI — автоматическая проверка каждого изменения (линтеры, тесты, сборка, запуск системы). CD — автоматическая доставка проверенной версии: публикация образов и развёртывание |
| Что будет, если тест упадёт? | job красный, следующие (compose-e2e, публикация, деплой) не запускаются — сломанная версия не попадёт в registry и в кластер |
| Зачем тег `sha-…`, а не только `latest`? | `latest` меняется; хэш коммита однозначно указывает на код в образе, позволяет воспроизвести и откатить версию |
| Как ускоряется сборка? | кэш слоёв BuildKit в GitHub Actions cache: если менялся только код одного сервиса, пересобирается один слой; образы собираются параллельно (матрица) |
| Как проверяется, что Kubernetes-манифесты рабочие? | статически (тесты + kubeconform по схемам API) в CI и по-настоящему — развёртыванием в kind в CD |
| Где секреты? | в Git их нет. CI использует `GITHUB_TOKEN` (выдаётся GitHub на время запуска) и одноразовые случайные пароли для тестового кластера |
