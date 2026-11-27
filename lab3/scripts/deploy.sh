#!/usr/bin/env bash
# Разворачивает EventHub в текущем кластере (kubectl context) и ждёт готовности всех pod'ов.
. "$(dirname "$0")/common.sh"
[[ -f "$ROOT/k8s/secrets/generated/shared.env" ]] || "$ROOT/scripts/generate-secrets.sh"
step "kubectl apply -k k8s"
kubectl apply -k "$ROOT/k8s"
step "Ожидание баз данных и Redis"
for db in $DBS; do kubectl -n $NS rollout status "statefulset/$db-db" --timeout=300s; done
kubectl -n $NS rollout status statefulset/redis --timeout=300s
step "Ожидание сервисов"
for d in $SERVICES gateway frontend; do kubectl -n $NS rollout status "deployment/$d" --timeout=300s; done
kubectl -n $NS get pods -o wide
echo
echo "Готово. Доступ снаружи:  ./scripts/port-forward.sh   →  UI http://localhost:3000, API http://localhost:8000/docs"
