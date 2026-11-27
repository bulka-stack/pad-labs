#!/usr/bin/env bash
# Подменяет образы в kustomization на опубликованные в registry (используется в CD).
#   ./scripts/set-images.sh ghcr.io/owner/eventhub sha-1a2b3c4
# eventhub/booking-service:1.0.0  →  ghcr.io/owner/eventhub-booking-service:sha-1a2b3c4
. "$(dirname "$0")/common.sh"
PREFIX="${1:?укажите префикс образов, например ghcr.io/owner/eventhub}"
TAG="${2:?укажите тег, например sha-1a2b3c4}"
K="$ROOT/k8s/kustomization.yaml"
grep -q '^images:' "$K" && { echo "в $K уже есть images: — пропуск"; exit 0; }
{
  echo ""
  echo "# добавлено CD ($(date -u +%Y-%m-%dT%H:%M:%SZ)): образы из registry"
  echo "images:"
  for s in $SERVICES gateway frontend; do
    printf '  - name: eventhub/%s\n    newName: %s-%s\n    newTag: %s\n' "$s" "$PREFIX" "$s" "$TAG"
  done
} >> "$K"
echo "образы → $PREFIX-*:$TAG"
