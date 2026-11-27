@echo off
chcp 65001 >nul
rem Starts only lab3 (minikube). Log: run-lab3-log.txt next to this file.
set "ROOT=%~dp0"
set "PYTHONIOENCODING=utf-8"
set "LOG=%ROOT%run-lab3-log.txt"
echo ==== START %DATE% %TIME% > "%LOG%"
cd /d "%ROOT%"

echo ==== LAB3: minikube >> "%LOG%"
cd /d "%ROOT%lab3"
where minikube >> "%LOG%" 2>&1
if errorlevel 1 (echo ==== ERROR: minikube not installed >> "%LOG%" & goto :end)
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
