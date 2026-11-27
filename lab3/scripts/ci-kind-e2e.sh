#!/usr/bin/env bash
# Сквозная проверка развёртывания в Kubernetes (запускается в CD на кластере kind, можно и на minikube):
# deploy → работа API (demo.py) → масштабирование → восстановление после удаления pod'а.
. "$(dirname "$0")/common.sh"
set -E                                  # ERR-ловушка срабатывает и внутри функций
K="kubectl -n $NS"
PF_PID=""

diagnostics() {
  step "Диагностика (ошибка на шаге выше)"
  $K get all -o wide || true
  $K get events --sort-by=.lastTimestamp | tail -40 || true
  $K describe pods | tail -200 || true
  $K logs -l app.kubernetes.io/part-of=eventhub --all-containers --prefix --tail=60 || true
}
cleanup() { [[ -n "$PF_PID" ]] && kill "$PF_PID" 2>/dev/null; true; }
trap 'diagnostics' ERR
trap cleanup EXIT

port_forward() {
  cleanup
  $K port-forward svc/gateway 8000:8000 >/dev/null 2>&1 &
  PF_PID=$!
  for _ in $(seq 1 30); do curl -fsS http://localhost:8000/health >/dev/null 2>&1 && return 0; sleep 1; done
  echo "port-forward не поднялся"; return 1
}
admin_password() { cut -d= -f2- "$ROOT/k8s/secrets/generated/admin.env"; }
demo() { python3 "$LAB2/scripts/demo.py" --url http://localhost:8000 --admin-password "$(admin_password)"; }

step "1. Развёртывание"
"$ROOT/scripts/deploy.sh"

step "2. Сквозной сценарий через gateway"
port_forward
demo

step "3. Масштабирование: payment-service → 3 реплики"
$K scale deployment payment-service --replicas=3
$K rollout status deployment/payment-service --timeout=180s
test "$($K get deployment payment-service -o jsonpath='{.status.readyReplicas}')" = 3
demo > /dev/null
echo "платежи обработали pod'ы:"
$K logs -l app=payment-service --prefix --tail=200 | grep -E 'платёж (принят|отклонён)' | sed -E 's/^\[pod\/([^/]+).*/\1/' | sort | uniq -c

step "4. Восстановление: удаляем pod gateway и pod booking-service"
for app in gateway booking-service; do
  POD=$($K get pods -l app=$app -o jsonpath='{.items[0].metadata.name}')
  echo "удаляем $POD"
  $K delete pod "$POD" --wait=true
  $K rollout status deployment/$app --timeout=180s
done
$K get pods -o wide
port_forward                      # прежний port-forward мог быть привязан к удалённому pod'у
curl -fsS http://localhost:8000/api/status | python3 -c "import json,sys; s=json.load(sys.stdin); print('status:', s['status']); sys.exit(s['status'] != 'ok')"
demo > /dev/null

step "Готово: развёртывание, API, масштабирование и восстановление проверены"
