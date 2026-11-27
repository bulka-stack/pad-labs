// HttpClient: единственное место, где используется fetch. Добавляет JWT и X-Request-ID, разбирает единый формат ошибки API.
export class ApiError extends Error {
  constructor(status, code, message, { details = null, requestId = null } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }

  /** Человекочитаемый текст; для ошибок валидации перечисляет поля. */
  get friendly() {
    if (Array.isArray(this.details) && this.details.length) {
      return this.details.map((d) => `${d.field}: ${d.message}`).join('; ');
    }
    return this.message;
  }
}

const newRequestId = () => (crypto.randomUUID ? crypto.randomUUID().replaceAll('-', '') : String(Date.now()));

export class HttpClient {
  constructor({ baseUrl, getToken, onUnauthorized }) {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    this.getToken = getToken;
    this.onUnauthorized = onUnauthorized;
  }

  async request(method, path, { body, query, headers = {} } = {}) {
    const url = new URL(this.baseUrl + path, window.location.href);
    for (const [k, v] of Object.entries(query || {})) {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v);
    }
    const h = { Accept: 'application/json', 'X-Request-ID': newRequestId(), ...headers };
    const token = this.getToken();
    if (token) h.Authorization = `Bearer ${token}`;
    if (body !== undefined) h['Content-Type'] = 'application/json';
    let resp;
    try {
      resp = await fetch(url, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch {
      throw new ApiError(0, 'network_error', 'Нет связи с сервером. Проверьте, что gateway запущен.');
    }
    if (resp.status === 204) return null;
    const text = await resp.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { /* не JSON */ }
    if (resp.ok) return data;
    const e = data?.error || {};
    const err = new ApiError(resp.status, e.code || 'error', e.message || `Ошибка ${resp.status}`, { details: e.details, requestId: e.request_id });
    if (resp.status === 401 && token && this.onUnauthorized) this.onUnauthorized(err);
    throw err;
  }

  get(path, opts) { return this.request('GET', path, opts); }
  post(path, body, opts = {}) { return this.request('POST', path, { ...opts, body: body ?? {} }); }
  put(path, body, opts) { return this.request('PUT', path, { ...opts, body }); }
  patch(path, body, opts) { return this.request('PATCH', path, { ...opts, body }); }
  delete(path, opts) { return this.request('DELETE', path, opts); }
}
