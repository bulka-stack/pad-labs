# Веб-интерфейс EventHub: статические файлы (HTML/CSS/ES-модули, без сборки) раздаёт непривилегированный nginx.
#   docker build -t eventhub/frontend:1.0.0 frontend
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY --chown=root:root nginx.conf /etc/nginx/conf.d/default.conf
COPY --chown=root:root public /usr/share/nginx/html
COPY --chown=root:root --chmod=0755 40-app-config.sh /docker-entrypoint.d/40-app-config.sh
# адрес API gateway задаётся при запуске (переменная API_URL) — один образ для любого окружения
ENV API_URL=http://localhost:8000
USER 101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
