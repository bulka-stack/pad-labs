# shellcheck shell=bash disable=SC2034   # переменные используются скриптами, которые подключают этот файл
# Общие переменные для скриптов (подключается через `. "$(dirname "$0")/common.sh"`).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -z "${LAB2:-}" && -d "$ROOT/../lab2" ]]; then LAB2="$(cd "$ROOT/../lab2" && pwd)"; fi
LAB2="${LAB2:-}"
NS=eventhub
VERSION=1.0.0
SERVICES="auth-service user-service event-service booking-service payment-service notification-service"
DBS="auth user event booking payment notification"
step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
