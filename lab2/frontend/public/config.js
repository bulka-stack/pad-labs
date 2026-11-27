// Адрес API gateway. Меняется без пересборки (в Docker — через переменную API_URL, см. docker-entrypoint nginx).
window.APP_CONFIG = { API_URL: 'http://localhost:8000' };
