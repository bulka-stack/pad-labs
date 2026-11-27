#!/usr/bin/env bash
# Удаляет всё, что создал deploy.sh (включая тома с данными БД).
. "$(dirname "$0")/common.sh"
kubectl delete namespace $NS --wait=true
