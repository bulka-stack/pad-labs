@echo off
chcp 65001 >nul
rem Starts lab2 (Docker Compose) and lab3 (minikube). Log: run-log.txt next to this file.
set "ROOT=%~dp0"
set "PYTHONIOENCODING=utf-8"
set "LOG=%ROOT%run-log.txt"
echo ==== START %DATE% %TIME% > "%LOG%"
cd /d "%ROOT%"

echo ==== TOOLS >> "%LOG%"
where docker minikube kubectl python >> "%LOG%" 2>&1
docker info --format "docker server {{.ServerVersion}}, mem {{.MemTotal}}, cpus {{.NCPU}}" >> "%LOG%" 2>&1
if errorlevel 1 (echo ==== ERROR: Docker Desktop is not running >> "%LOG%" & goto :end)

echo ==== STOP LANGFUSE (port 3000) >> "%LOG%"
docker stop langfuse-langfuse-web-1 langfuse-langfuse-worker-1 >> "%LOG%" 2>&1

echo ==== LAB2: docker compose up >> "%LOG%"
cd /d "%ROOT%lab2"
docker compose up -d --build --wait --wait-timeout 400 >> "%LOG%" 2>&1
echo ==== LAB2 compose exit %ERRORLEVEL% >> "%LOG%"
docker compose ps >> "%LOG%" 2>&1
python scripts\demo.py >> "%LOG%" 2>&1
echo ==== LAB2 demo exit %ERRORLEVEL% >> "%LOG%"

echo ==== LAB3: minikube >> "%LOG%"
cd /d "%ROOT%lab3"
minikube status >> "%LOG%" 2>&1
if errorlevel 1 minikube start --cpus=4 --memory=4096 --driver=docker >> "%LOG%" 2>&1
echo ==== LAB3 minikube exit %ERRORLEVEL% >> "%LOG%"
minikube addons enable metrics-server >> "%LOG%" 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\generate-secrets.ps1 >> "%LOG%" 2>&1
echo ==== LAB3 build images >> "%LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-images.ps1 >> "%LOG%" 2>&1
echo ==== LAB3 build exit %ERRORLEVEL% >> "%LOG%"
echo ==== LAB3 deploy >> "%LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\deploy.ps1 >> "%LOG%" 2>&1
echo ==== LAB3 deploy exit %ERRORLEVEL% >> "%LOG%"
kubectl -n eventhub get pods -o wide >> "%LOG%" 2>&1

echo ==== LAB3 port-forward gateway to 18000 and check >> "%LOG%"
start "lab3-port-forward" /min kubectl -n eventhub port-forward svc/gateway 18000:8000
timeout /t 8 /nobreak >nul
for /f "tokens=2 delims==" %%p in (k8s\secrets\generated\admin.env) do set "ADMINPW=%%p"
python ..\lab2\scripts\demo.py --url http://localhost:18000 --admin-password "%ADMINPW%" >> "%LOG%" 2>&1
echo ==== LAB3 demo exit %ERRORLEVEL% >> "%LOG%"

:end
echo ==== DONE %DATE% %TIME% >> "%LOG%"
echo Done. See run-log.txt
