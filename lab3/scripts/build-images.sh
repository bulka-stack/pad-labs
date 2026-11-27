#!/usr/bin/env bash
# Собирает Docker-образы всех сервисов из исходников lab2 и загружает их в minikube.
#   ./scripts/build-images.sh            # docker build + minikube image load
#   ./scripts/build-images.sh --no-load  # только собрать (например, для docker compose)
. "$(dirname "$0")/common.sh"
[[ -n "$LAB2" && -f "$LAB2/docker-compose.yml" ]] || { echo "Не найдена папка lab2 (задайте LAB2=путь)"; exit 1; }
export DOCKER_BUILDKIT=1
IMAGES=""
for s in $SERVICES gateway; do
  df="services/$s/Dockerfile"; [[ $s == gateway ]] && df="gateway/Dockerfile"
  step "docker build eventhub/$s:$VERSION"
  docker build -f "$LAB2/$df" -t "eventhub/$s:$VERSION" "$LAB2"
  IMAGES="$IMAGES eventhub/$s:$VERSION"
done
step "docker build eventhub/frontend:$VERSION"
docker build -t "eventhub/frontend:$VERSION" "$LAB2/frontend"
IMAGES="$IMAGES eventhub/frontend:$VERSION"
step "Размеры образов"
docker images --format '{{.Repository}}:{{.Tag}}\t{{.Size}}' | grep '^eventhub/' | sort
if [[ "${1:-}" != "--no-load" ]]; then
  for img in $IMAGES; do step "minikube image load $img"; minikube image load "$img"; done
fi
