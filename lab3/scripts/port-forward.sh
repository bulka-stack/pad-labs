#!/usr/bin/env bash
# Пробрасывает порты на локальную машину: UI → http://localhost:3000, gateway → http://localhost:8000. Ctrl+C — остановить.
. "$(dirname "$0")/common.sh"
kubectl -n $NS port-forward svc/gateway 8000:8000 &
kubectl -n $NS port-forward svc/frontend 3000:80 &
trap 'kill $(jobs -p) 2>/dev/null' EXIT
echo "UI: http://localhost:3000   API: http://localhost:8000   Swagger: http://localhost:8000/docs"
wait
