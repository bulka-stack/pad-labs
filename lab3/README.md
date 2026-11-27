# Лабораторная работа №3. EventHub в Docker и Kubernetes

## 1. Описание

Приложение из лабораторной №2 (EventHub — продажа билетов: веб-интерфейс, API gateway, 6 микросервисов, 6 PostgreSQL, Redis Streams)
**контейнеризировано** и **развёрнуто в Kubernetes (Minikube)**:

* у каждого сервиса — оптимизированный Dockerfile (multi-stage, свой `.dockerignore`, не root, без секретов) — [`docker/README.md`](docker/README.md);
* вся система поднимается одной командой в Docker Compose (`lab2/docker-compose.yml`) — проверка перед Kubernetes;
* Kubernetes-манифесты: Namespace, Deployment ×8, Service ×16, StatefulSet ×7 (PostgreSQL ×6 + Redis) с томами, ConfigMap ×10,
  Secret ×8 (генерируются, в Git не хранятся), liveness/readiness/startup-пробы, requests/limits, HPA, PodDisruptionBudget;
* скрипты сборки, развёртывания и демонстрации для Windows (PowerShell) и Linux/macOS (bash);
* автоматическая проверка манифестов и Dockerfile'ов (18 тестов) и эксперимент с горизонтальным масштабированием.

```
lab3/
├── README.md
├── docker/README.md            # какие образы, где Dockerfile'ы, как выполнены требования к ним
├── k8s/
│   ├── kustomization.yaml      # точка сборки: kubectl apply -k k8s
│   ├── namespace.yaml
│   ├── configmaps/             # eventhub-common + конфиг каждого сервиса, gateway, frontend
│   ├── secrets/                # README, пример формата; generated/ — создаётся скриптом, в .gitignore
│   ├── databases/              # 6 × PostgreSQL (StatefulSet + headless Service + PVC)
│   ├── redis/                  # Redis (StatefulSet + Service + PVC)
│   ├── deployments/            # 6 сервисов + gateway + frontend
│   ├── services/               # Service для каждого Deployment
│   ├── autoscaling/hpa.yaml    # HPA для gateway и booking-service
│   └── policies/pdb.yaml       # PodDisruptionBudget
├── scripts/                    # generate-secrets, build-images, deploy, port-forward, demo, cleanup (.ps1 и .sh); для CD: set-images, ci-kind-e2e, cd-deploy
├── tests/test_manifests.py     # статическая проверка манифестов и Dockerfile'ов
└── experiments/                # эксперимент масштабирования: скрипт + results.json
```

Код приложения — в `../lab2` (лабораторные лежат рядом: `lab2/` и `lab3/` в одной папке).

## 2. Архитектура в кластере

```mermaid
flowchart TB
    subgraph PC[Компьютер]
      B([Браузер]) -->|localhost:3000| PF1[port-forward]
      B -->|localhost:8000| PF2[port-forward]
    end
    subgraph K[Kubernetes · namespace eventhub]
      PF1 --> FS[Service frontend<br/>NodePort 30030] --> FE[Deployment frontend<br/>nginx ×1]
      PF2 --> GS[Service gateway<br/>NodePort 30080] --> GW[Deployment gateway ×2<br/>HPA 2–5]
      GW --> AS[Service auth-service] --> A[auth ×1]
      GW --> US[Service user-service] --> U[user ×1]
      GW --> ES[Service event-service] --> E[event ×2]
      GW --> BS[Service booking-service] --> BK[booking ×2<br/>HPA 2–5]
      GW --> PS[Service payment-service] --> P[payment ×1 → scale 3]
      GW --> NS[Service notification-service] --> N[notification ×1]
      BK -->|http://event-service:8000| ES
      A --- ADB[(auth-db<br/>StatefulSet+PVC)]
      U --- UDB[(user-db)]
      E --- EDB[(event-db)]
      BK --- BDB[(booking-db)]
      P --- PDB[(payment-db)]
      N --- NDB[(notification-db)]
      R{{redis StatefulSet+PVC<br/>Redis Streams}}
      A & BK & P -.события.-> R -.-> U & E & BK & P & N
      CM[[ConfigMap]] -.env.-> A & U & E & BK & P & N & GW
      SC[[Secret]] -.env.-> A & U & E & BK & P & N & GW & R
    end
```

| Объект | Зачем |
|---|---|
| **Deployment** (8) | описывает желаемое состояние stateless-сервиса: образ, число реплик, порты, env, ресурсы, пробы. ReplicaSet поддерживает нужное число pod'ов: упал/удалён pod — создаётся новый. Обновление — rolling update без простоя (`maxUnavailable: 0`) |
| **Service** | стабильное DNS-имя и виртуальный IP для набора pod'ов (по меткам). Сервисы обращаются друг к другу по имени: `http://event-service:8000` — не через localhost и не по IP pod'а. Наружу открыты только `gateway` и `frontend` (NodePort) |
| **StatefulSet** (7) | для PostgreSQL и Redis: стабильное имя pod'а и **собственный том (PVC)**, который переживает перезапуск pod'а; headless Service даёт DNS-имя `booking-db` |
| **ConfigMap** | несекретная конфигурация вне образа: адреса БД и соседей, уровни логов, лимиты, TTL |
| **Secret** | пароли БД, `JWT_SECRET`, пароль Redis, пароль администратора. Каждый сервис получает только пароль **своей** БД |
| **Пробы** | `startupProbe` (/health) — пока сервис ждёт БД и применяет миграции; `livenessProbe` (/health) — процесс жив, иначе перезапуск; `readinessProbe` (/ready: БД + брокер) — иначе pod убирается из балансировки Service |
| **HPA** | автоскейлинг gateway и booking-service по CPU 70 % (2–5 реплик) |
| **PodDisruptionBudget** | при обслуживании узла хотя бы 1 pod gateway и booking-service остаётся в работе |

### Что пришлось изменить в коде lab2 для нескольких реплик

| Проблема при `replicas > 1` | Решение |
|---|---|
| Две реплики одновременно применяют миграции схемы | миграции под `pg_advisory_xact_lock` (PostgreSQL) — вторая ждёт первую (`microkit/db.py`) |
| Две реплики event-service одновременно создают демо-мероприятия | детерминированные id (uuid5 от названия) — вторая получает конфликт ключа, а не дубликат |
| Две реплики отправляют одни и те же строки outbox | `SELECT … FOR UPDATE SKIP LOCKED`: каждая реплика забирает свои строки (`microkit/bus.py`) |
| Реплика забирает пачку событий и обрабатывает её дольше, чем «порог зависания» — соседняя перехватывает их повторно | пачки по 5 сообщений, порог простоя 15 с (найдено экспериментом, см. п. 10) |
| Пароль в `DATABASE_URL` нельзя положить в ConfigMap | адрес БД собирается из `DATABASE_HOST/PORT/NAME/USER` (ConfigMap) и `DATABASE_PASSWORD` (Secret); так же Redis (`REDIS_HOST` + `REDIS_PASSWORD`) |
| Как увидеть, какая реплика ответила | заголовок `X-Instance` (имя pod'а) в каждом ответе; gateway добавляет `X-Upstream-Instance` |
| Корневая ФС контейнера только для чтения | gunicorn пишет служебные файлы в `/tmp` (emptyDir) |

## 3. Технологии и альтернативы

| Что | Выбор | Почему | Альтернативы |
|---|---|---|---|
| Контейнеры | Docker + BuildKit | стандарт; BuildKit даёт multi-stage, `.dockerignore` на Dockerfile, `COPY --chmod` | Podman (совместим), Buildpacks (меньше контроля над образом) |
| Базовый образ | `python:3.12-slim` | glibc → готовые колёса (`psycopg[binary]`) без компиляции; в разы меньше полного `python:3.12` | `alpine` (musl: колёса часто собираются из исходников, итог не меньше), distroless (нет shell для отладки) |
| Локальный кластер | **Minikube** | разрешён заданием; аддоны metrics-server/ingress одной командой; работает на Windows с Docker Desktop | kind (быстрее, но без аддонов), k3d, Docker Desktop Kubernetes |
| Шаблоны манифестов | **Kustomize** (встроен в kubectl: `kubectl apply -k`) | обычные читаемые YAML + генерация Secret'ов из файлов, которых нет в Git; Namespace применяется первым | Helm (шаблонизатор и пакетный менеджер — избыточен для одного приложения), голые YAML (`kubectl apply -f` не умеет генерировать Secret) |
| БД в кластере | StatefulSet + PVC | стабильное имя и том у каждой БД | управляемая БД (RDS/Cloud SQL) или оператор (CloudNativePG) — правильный выбор для production, но не для Minikube |
| Доступ снаружи | `kubectl port-forward` (+ NodePort) | одинаково работает на Windows/Linux с любым драйвером Minikube | Ingress (`minikube addons enable ingress`) — один хост для UI и API |

## 4. Установка

Нужно: **Docker Desktop**, **minikube**, **kubectl**, Python 3.10+ (для демо-скрипта).

```powershell
winget install Docker.DockerDesktop Kubernetes.minikube Kubernetes.kubectl    # Windows (или choco / скачать с сайтов)
minikube start --cpus=4 --memory=6144 --driver=docker
minikube addons enable metrics-server        # для HPA и kubectl top
```

Ресурсы: 18 pod'ов запрашивают ~0,9 CPU и ~1,4 ГиБ памяти (requests), поэтому достаточно 4 CPU / 6 ГБ для Minikube.

## 5. Запуск

Windows (PowerShell, из папки `lab3`; если скрипты запрещены — `powershell -ExecutionPolicy Bypass -File .\scripts\<имя>.ps1`):

```powershell
.\scripts\generate-secrets.ps1      # 1. случайные пароли → k8s\secrets\generated\*.env (печатает пароль администратора)
.\scripts\build-images.ps1          # 2. docker build 8 образов из ..\lab2 + minikube image load
.\scripts\deploy.ps1                # 3. kubectl apply -k k8s и ожидание готовности всех pod'ов
.\scripts\port-forward.ps1          # 4. (отдельное окно) UI http://localhost:3000, API http://localhost:8000/docs
```

Linux / macOS: те же шаги — `./scripts/generate-secrets.sh`, `./scripts/build-images.sh`, `./scripts/deploy.sh`, `./scripts/port-forward.sh`.

То же вручную:

```bash
kubectl apply -k k8s                       # Namespace, ConfigMap, Secret, БД, Redis, Deployments, Services, HPA, PDB
kubectl -n eventhub get pods -w            # дождаться READY 1/1 у всех
kubectl -n eventhub port-forward svc/gateway 8000:8000
kubectl -n eventhub port-forward svc/frontend 3000:80
```

> Почему `kubectl apply -k`, а не `-f`: Kustomize создаёт Secret'ы из файлов `secrets/generated/*.env`, которых нет в Git,
> и применяет Namespace раньше остальных ресурсов. `-k` встроен в kubectl, ничего ставить не нужно.

Удалить всё: `.\scripts\cleanup.ps1` (или `kubectl delete namespace eventhub`).

## 6. Configuration

| ConfigMap | Ключи |
|---|---|
| `eventhub-common` | `ENV=production`, `LOG_LEVEL`, `JWT_ISSUER`, `JWT_TTL_S`, `HTTP_TIMEOUT_S`, `REDIS_HOST/PORT/DB`, `DATABASE_PORT`, `GUNICORN_THREADS`, адреса сервисов `*_SERVICE_URL=http://<service>:8000` |
| `<service>-config` (6) | `DATABASE_HOST`, `DATABASE_NAME`, `DATABASE_USER` + свои параметры: `ADMIN_EMAIL` (auth), `SEED_DEMO_DATA` (event), `BOOKING_PENDING_TTL_S` (booking), `PAYMENT_MAX_AMOUNT_CENTS`, `PAYMENT_LATENCY_MS` (payment) |
| `gateway-config` | `RATE_LIMIT_PER_MIN`, `LOGIN_LIMIT_PER_MIN`, `CORS_ORIGINS` |
| `frontend-config` | `API_URL` — адрес gateway для браузера |

| Secret | Ключи | Кто получает |
|---|---|---|
| `eventhub-shared` | `JWT_SECRET`, `REDIS_PASSWORD` | все сервисы, gateway, Redis |
| `eventhub-admin` | `ADMIN_PASSWORD` | только auth-service |
| `<db>-db-credentials` (6) | `DATABASE_PASSWORD` | один сервис и его PostgreSQL |

Изменить параметр: отредактировать ConfigMap → `kubectl apply -k k8s` → `kubectl -n eventhub rollout restart deployment/<имя>`
(переменные окружения читаются при старте pod'а).

## 7. API

API тот же, что в лабораторной №2 (через gateway): Swagger UI — <http://localhost:8000/docs>, справочник — `lab2/docs/api.md`.
Основное: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/events`, `POST /api/bookings`, `GET /api/bookings/{id}/details`,
`GET /api/notifications`, `GET /api/status` (состояние всех сервисов), у каждого сервиса `/health` и `/ready`.

## 8. Примеры использования

```powershell
# состояние всех сервисов через gateway
Invoke-RestMethod http://localhost:8000/api/status | ConvertTo-Json -Depth 3
# какая реплика ответила (имя pod'а)
(Invoke-WebRequest http://localhost:8000/api/events).Headers['X-Upstream-Instance']
# полный сценарий (регистрация → бронь → оплата → отмена → уведомления), 27 проверок
python ..\lab2\scripts\demo.py --url http://localhost:8000 --admin-password <пароль из generate-secrets>
```

Веб-интерфейс: <http://localhost:3000> — каталог, бронирование, «Мои брони», уведомления; под администратором — админ-панель
со вкладкой «Сервисы» (состояние всех микросервисов).

## Демонстрация на защите

Сценарий целиком: `.\scripts\demo.ps1` (или `./scripts/demo.sh`) — шаги с паузами. По отдельности:

| Что показать | Команда |
|---|---|
| 1. Pod'ы | `kubectl -n eventhub get pods -o wide` |
| 2. Services | `kubectl -n eventhub get services` |
| 3. Deployments | `kubectl -n eventhub get deployments,statefulsets,hpa` |
| 4. Логи | `kubectl -n eventhub logs deployment/booking-service --tail=20` · все реплики: `kubectl -n eventhub logs -l app=payment-service --prefix` |
| 5. Работа API | UI http://localhost:3000; `python ..\lab2\scripts\demo.py --url http://localhost:8000 --admin-password …` |
| 6. Масштабирование | `kubectl -n eventhub scale deployment payment-service --replicas=3` → `kubectl -n eventhub get pods -l app=payment-service`; в логах видно, что брони оплачивают разные pod'ы |
| Балансировка | `kubectl -n eventhub run curl-demo --rm -i --restart=Never --image=curlimages/curl:8.10.1 --command -- sh -c "for i in 1 2 3 4 5 6; do curl -s -o /dev/null -D - http://event-service:8000/health \| grep -i x-instance; done"` — разные имена pod'ов |
| 7. Восстановление | `kubectl -n eventhub delete pod <pod gateway>` → `kubectl -n eventhub get pods -w`: Deployment сразу создаёт новый pod; второй pod gateway всё это время обслуживает запросы |
| Конфигурация | `kubectl -n eventhub get configmaps,secrets`, `kubectl -n eventhub describe deployment booking-service` (env из ConfigMap/Secret, пробы, ресурсы) |
| Нагрузка | `kubectl top pods -n eventhub` (нужен metrics-server) |

## 9. Тестирование

| Что | Команда | Результат |
|---|---|---|
| Манифесты и Dockerfile'ы (без кластера) | `python -m unittest discover -s tests` (нужен `pip install pyyaml`) | 18 тестов: у каждого Deployment есть образ с фиксированным тегом, реплики, порт, env, requests/limits, пробы; селекторы Service совпадают с метками pod'ов, targetPort существует; все ссылки на ConfigMap/Secret и ключи существуют; нет паролей в Git и в ConfigMap; сервисы обращаются друг к другу по DNS, а не localhost; наружу открыты только UI и gateway; Dockerfile — multi-stage, не root, exec-CMD, зависимости раньше кода, свой .dockerignore; одни и те же образы в compose и k8s |
| Приложение (lab2) | `cd ..\lab2; python -m unittest discover -s tests -t .` | 111 тестов, в т.ч. сквозные через gateway, отказоустойчивость, настоящий Redis, браузерные тесты UI, сборка адреса БД из ConfigMap/Secret |
| Дымовой тест в кластере | `python ..\lab2\scripts\demo.py --url http://localhost:8000 --admin-password …` | 27 проверок сквозного сценария |

### CI/CD

Тот же путь «сборка → развёртывание → проверка» выполняется автоматически в GitHub Actions ([`../docs/ci-cd.md`](../docs/ci-cd.md)):
* **CI** на каждый push/PR: статические тесты манифестов + `kustomize build` + **kubeconform** (строгая проверка всех 52 объектов по схемам API Kubernetes 1.30), hadolint для Dockerfile'ов, shellcheck для скриптов;
* **CD** после push в `main`: 8 образов собираются (Buildx, кэш слоёв) и публикуются в `ghcr.io/<владелец>/eventhub-<сервис>:sha-<коммит>`; затем в CI поднимается кластер **kind**, образы этой версии разворачиваются (`scripts/set-images.sh` подменяет образы в kustomization) и `scripts/ci-kind-e2e.sh` проверяет: все pod'ы готовы → `demo.py` → масштабирование payment-service до 3 → удаление pod'ов gateway и booking-service и восстановление;
* по желанию — **деплой в ваш minikube** через self-hosted runner (`scripts/cd-deploy.ps1`).

## 10. Результаты экспериментов

### Горизонтальное масштабирование потребителя событий

Вопрос: ускоряет ли `kubectl scale deployment payment-service --replicas=N` обработку платежей?
payment-service — потребитель событий `booking.created` из Redis Streams. Все реплики состоят в одной consumer group,
и Redis раздаёт им сообщения поровну (паттерн *competing consumers*); каждое событие обрабатывается один раз.

Методика (`experiments/scaling_experiment.py`, настоящий `redis-server`): 40 броней через gateway, платёжный провайдер
отвечает за 100 мс (`PAYMENT_LATENCY_MS`), меряем время до подтверждения всех броней при 1–4 репликах.

| Реплик payment-service | Время подтверждения 40 броней, с | Пропускная способность, броней/с | Ускорение | Сколько событий обработала каждая реплика |
|---|---|---|---|---|
| 1 | 4.42 | 9.0 | ×1.0 | 40 |
| 2 | 2.34 | 17.1 | ×1.89 | 21, 19 |
| 3 | 1.75 | 22.8 | ×2.53 | 14, 14, 12 |
| 4 | 1.51 | 26.5 | ×2.93 | 12, 11, 9, 8 |

* Ускорение почти линейное: идеал для 2/3/4 реплик — 2/2,7/4 с минус фиксированные ~0,5 с на создание броней; получено ×1,9 / ×2,5 / ×2,9.
* Нагрузка распределяется равномерно (последний столбец) — без настройки, силами consumer group.
* Эксперимент нашёл проблему: при пачке 10 сообщений и пороге «зависания» 400 мс соседние реплики перехватывали сообщения, ещё
  находящиеся в обработке, и обрабатывали их повторно (сумма в последнем столбце была больше 40). Дубли безопасны (inbox), но это
  лишняя работа — пачка уменьшена до 5, порог поднят до 15 с; после этого сумма ровно 40.
* Ограничения модели: реплики — потоки одного процесса (ускоряется ожидание внешнего API, а не вычисления), у каждой своя SQLite.
  В Kubernetes каждая реплика — отдельный pod с собственным CPU, а общая PostgreSQL блокирует строки, а не всю базу.

Повторить: `python experiments/scaling_experiment.py` (нужен `redis-server`), результаты — `experiments/results.json`.

### Что проверено, а что нет

Проверено автоматически: код приложения (111 тестов), конфигурация из переменных окружения в стиле Kubernetes, запуск каждого сервиса
от непривилегированного пользователя с кодом только для чтения, аутентификация Redis по паролю, манифесты (18 тестов), масштабирование.
В среде, где готовилась работа, нет Docker-демона и кластера, поэтому сборка образов и `kubectl apply` выполняются впервые на вашей
машине — первым шагом стоит запустить `deploy` и посмотреть `kubectl get pods`.

## 11. Выводы

* Микросервисы из лабораторной №2 упакованы в небольшие безопасные образы (multi-stage, не root, без секретов) и разворачиваются
  в Kubernetes одной командой; конфигурация (ConfigMap) и секреты (Secret) отделены от образа и от Git.
* Kubernetes берёт на себя то, что в Docker Compose приходилось делать вручную: перезапуск упавших pod'ов, балансировку между
  репликами, вывод неготовых pod'ов из обслуживания (readinessProbe), обновление без простоя, масштабирование (вручную и HPA).
* Горизонтальное масштабирование работает потому, что сервисы stateless (состояние — в БД и Redis), а обработка событий
  идемпотентна. Чтобы реплики не мешали друг другу, понадобились блокировка миграций, `SKIP LOCKED` в outbox и настройка размера пачки
  — эксперимент показал, что без последнего реплики выполняют лишнюю работу.
* Для production следующими шагами были бы: managed PostgreSQL вместо StatefulSet, Ingress с TLS, хранение секретов через Sealed
  Secrets/External Secrets, NetworkPolicy, централизованные логи и метрики.

## Ответы на вопросы защиты

**Чем Docker отличается от виртуальной машины?** VM эмулирует целый компьютер со своим ядром ОС (гипервизор, гигабайты, минуты на
старт). Контейнер — изолированный процесс на общем ядре хоста (namespaces + cgroups): мегабайты, старт за секунды, но изоляция слабее.

**Зачем нужен Kubernetes?** Поддерживает заявленное состояние системы: сколько копий каждого сервиса, с какими ресурсами и
настройками; перезапускает упавшие, балансирует трафик, обновляет без простоя, масштабирует, распределяет по узлам.

**Что делает Deployment?** Описывает шаблон pod'а и число реплик; через ReplicaSet держит ровно столько pod'ов, сколько указано, и
выполняет rolling update при смене образа/настроек.

**Что делает Service?** Даёт постоянное имя и IP набору pod'ов (выбранных по меткам) и распределяет между ними соединения. Pod'ы
пересоздаются с новыми IP — имя `booking-service` остаётся.

**Зачем ConfigMap и Secret?** Чтобы один и тот же образ работал в любом окружении: настройки и пароли задаются снаружи. Secret отделён,
потому что доступ к нему ограничивают отдельно (RBAC), он не печатается в `describe` и не хранится в Git.

**Что происходит при удалении Pod?** ReplicaSet видит, что pod'ов меньше желаемого, и создаёт новый (новое имя и IP). Пока новый не
пройдёт readinessProbe, трафик идёт на остальные реплики. Для БД (StatefulSet) новый pod получает тот же том — данные сохраняются.

**Как Kubernetes понимает, что сервис работает?** Пробы: startupProbe (/health) ждёт окончания старта; livenessProbe (/health) — процесс
отвечает, иначе контейнер перезапускается; readinessProbe (/ready — доступны ли БД и Redis) — иначе pod убирается из Service, но не
перезапускается (перезапуск не починит упавшую БД).

**Что произойдёт при падении одного сервиса?** Его pod перезапустится; пока он недоступен, gateway отвечает `503` только на его
маршруты, агрегирующие запросы возвращают частичные данные (`degraded`), события для него ждут в Redis Stream и будут обработаны после
старта. Остальные сервисы работают.

**Как приложение масштабируется?** Горизонтально: `kubectl scale` или HPA по CPU. HTTP-запросы распределяет Service, события — consumer
group Redis Streams. Это безопасно, потому что сервисы stateless, а обработка событий идемпотентна (эксперимент в п. 10).
