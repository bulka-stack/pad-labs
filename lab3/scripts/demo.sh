#!/usr/bin/env bash
# Сценарий демонстрации на защите. Перед запуском: deploy.sh и (в другом окне) port-forward.sh.
. "$(dirname "$0")/common.sh"
pause() { read -r -p $'\n[Enter] — дальше ' _; }
K="kubectl -n $NS"

step "1. Все pod'ы";        $K get pods -o wide; pause
step "2. Все Services";     $K get services; pause
step "3. Deployments, StatefulSets, HPA"; $K get deployments,statefulsets,hpa; pause
step "4. ConfigMap и Secret (значения секретов не печатаем)"; $K get configmaps,secrets; $K describe configmap eventhub-common | head -30; pause
step "5. Логи (JSON со сквозным request_id)"; $K logs deployment/booking-service --tail=10; pause
step "6. Работа API: сквозной сценарий через gateway"
python3 "$LAB2/scripts/demo.py" --url http://localhost:8000 --admin-password "$(cut -d= -f2- "$ROOT/k8s/secrets/generated/admin.env")"; pause

step "7. Балансировка: Service event-service распределяет новые соединения между pod'ами (заголовок X-Instance = имя pod'а)"
$K run curl-demo --rm -i --restart=Never --image=curlimages/curl:8.10.1 --command -- \
  sh -c 'for i in 1 2 3 4 5 6 7 8; do curl -s -o /dev/null -D - http://event-service:8000/health | grep -i x-instance; done'; pause

step "8. Масштабирование: payment-service 1 → 3 реплики"
$K scale deployment payment-service --replicas=3
$K rollout status deployment/payment-service --timeout=120s
$K get pods -l app=payment-service -o wide
echo "Создаём несколько броней — события booking.created разойдутся между репликами (consumer group Redis Streams):"
python3 "$LAB2/scripts/demo.py" --url http://localhost:8000 --admin-password "$(cut -d= -f2- "$ROOT/k8s/secrets/generated/admin.env")" > /dev/null || true
$K logs -l app=payment-service --prefix --tail=50 | grep -E 'платёж (принят|отклонён)' || true; pause

step "9. Восстановление: удаляем pod gateway — Deployment сразу создаёт новый"
POD=$($K get pods -l app=gateway -o jsonpath='{.items[0].metadata.name}')
echo "Удаляем $POD"; $K delete pod "$POD" --wait=false
sleep 2; $K get pods -l app=gateway
$K rollout status deployment/gateway --timeout=120s; $K get pods -l app=gateway; pause

step "10. Обратно 1 реплика payment-service"; $K scale deployment payment-service --replicas=1; $K get deployment payment-service
