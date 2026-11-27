# Удаляет всё, что создал deploy.ps1 (включая тома с данными БД).
. "$PSScriptRoot\common.ps1"
kubectl delete namespace $NS --wait=true
