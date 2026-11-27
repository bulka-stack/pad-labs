# Секреты

В Git **нет** ни одного настоящего пароля. Kustomize создаёт Kubernetes Secret'ы из файлов `generated/*.env`,
а эти файлы генерирует скрипт со случайными значениями:

```
# Windows (PowerShell)          # Linux / macOS
..\scripts\generate-secrets.ps1   ../scripts/generate-secrets.sh
```

| Secret | Ключи | Кто использует |
|---|---|---|
| `eventhub-shared` | `JWT_SECRET`, `REDIS_PASSWORD` | все сервисы, gateway, Redis |
| `eventhub-admin` | `ADMIN_PASSWORD` | auth-service (создание администратора) |
| `<db>-db-credentials` | `DATABASE_PASSWORD` | один сервис и его PostgreSQL — **каждый сервис знает только пароль своей БД** |

Формат файлов — `КЛЮЧ=значение`, пример — `secrets.env.example`. Папка `generated/` в `.gitignore`.
Посмотреть, что создалось: `kubectl -n eventhub get secrets`; значения в Secret хранятся в base64 (это кодирование, а не шифрование —
поэтому доступ к Secret'ам в реальном кластере ограничивают RBAC, а в Git кладут только зашифрованные значения, например через Sealed Secrets / SOPS).
