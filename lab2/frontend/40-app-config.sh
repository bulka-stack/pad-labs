#!/bin/sh
# Пишет адрес API gateway в config.js при старте контейнера: один образ работает с любым окружением.
# config.js лежит в /tmp/app-config (доступно на запись непривилегированному пользователю), nginx отдаёт его по /config.js.
set -e
mkdir -p /tmp/app-config
printf 'window.APP_CONFIG = { API_URL: "%s" };\n' "${API_URL:-http://localhost:8000}" > /tmp/app-config/config.js
echo "config.js: API_URL=${API_URL}"
