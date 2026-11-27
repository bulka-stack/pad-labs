# Сценарий демонстрации на защите. Перед запуском: deploy.ps1 и (в другом окне) port-forward.ps1.
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = 'Continue'
function Pause-Demo { Read-Host "`n[Enter] - дальше" | Out-Null }
$adminPass = ((Get-Content (Join-Path $Root 'k8s\secrets\generated\admin.env') -Raw).Trim() -split '=', 2)[1]
$demo = Join-Path $Lab2 'scripts\demo.py'

Step "1. Все pod'ы";     kubectl -n $NS get pods -o wide; Pause-Demo
Step '2. Все Services';  kubectl -n $NS get services; Pause-Demo
Step '3. Deployments, StatefulSets, HPA'; kubectl -n $NS get deployments,statefulsets,hpa; Pause-Demo
Step '4. ConfigMap и Secret (значения секретов не печатаем)'; kubectl -n $NS get configmaps,secrets; kubectl -n $NS describe configmap eventhub-common; Pause-Demo
Step '5. Логи (JSON со сквозным request_id)'; kubectl -n $NS logs deployment/booking-service --tail=10; Pause-Demo
Step '6. Работа API: сквозной сценарий через gateway'; python $demo --url http://localhost:8000 --admin-password $adminPass; Pause-Demo

Step "7. Балансировка: Service event-service распределяет соединения между pod'ами (X-Instance = имя pod'а)"
kubectl -n $NS run curl-demo --rm -i --restart=Never --image=curlimages/curl:8.10.1 --command -- sh -c 'for i in 1 2 3 4 5 6 7 8; do curl -s -o /dev/null -D - http://event-service:8000/health | grep -i x-instance; done'
Pause-Demo

Step '8. Масштабирование: payment-service 1 -> 3 реплики'
kubectl -n $NS scale deployment payment-service --replicas=3
kubectl -n $NS rollout status deployment/payment-service --timeout=120s
kubectl -n $NS get pods -l app=payment-service -o wide
Write-Host 'Создаём брони - события booking.created разойдутся между репликами (consumer group Redis Streams):'
python $demo --url http://localhost:8000 --admin-password $adminPass | Out-Null
kubectl -n $NS logs -l app=payment-service --prefix --tail=50 | Select-String 'платёж'
Pause-Demo

Step '9. Восстановление: удаляем pod gateway - Deployment сразу создаёт новый'
$pod = kubectl -n $NS get pods -l app=gateway -o jsonpath='{.items[0].metadata.name}'
Write-Host "Удаляем $pod"; kubectl -n $NS delete pod $pod --wait=false
Start-Sleep 2; kubectl -n $NS get pods -l app=gateway
kubectl -n $NS rollout status deployment/gateway --timeout=120s; kubectl -n $NS get pods -l app=gateway; Pause-Demo

Step '10. Обратно 1 реплика payment-service'; kubectl -n $NS scale deployment payment-service --replicas=1; kubectl -n $NS get deployment payment-service
