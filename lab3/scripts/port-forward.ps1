# Пробрасывает порты: UI -> http://localhost:3000, gateway -> http://localhost:8000. Закройте окно или Ctrl+C, чтобы остановить.
. "$PSScriptRoot\common.ps1"
$gw = Start-Process kubectl -ArgumentList @('-n', $NS, 'port-forward', 'svc/gateway', '8000:8000') -NoNewWindow -PassThru
$ui = Start-Process kubectl -ArgumentList @('-n', $NS, 'port-forward', 'svc/frontend', '3000:80') -NoNewWindow -PassThru
Write-Host 'UI: http://localhost:3000   API: http://localhost:8000   Swagger: http://localhost:8000/docs' -ForegroundColor Green
try { Wait-Process -Id $gw.Id, $ui.Id } finally { Stop-Process -Id $gw.Id, $ui.Id -ErrorAction SilentlyContinue }
