// Мини-роутер на hash (#/путь): сопоставляет адрес с контроллером и вызывает enter()/leave().
export class Router {
  constructor() { this.routes = []; this.current = null; }

  add(pattern, controller, meta = {}) {
    const keys = [];
    const rx = new RegExp('^' + pattern.replace(/:([a-z]+)/g, (_, k) => { keys.push(k); return '([^/]+)'; }) + '$');
    this.routes.push({ rx, keys, controller, pattern, meta });
    return this;
  }

  match(path) {
    for (const r of this.routes) {
      const m = r.rx.exec(path);
      if (m) return { controller: r.controller, meta: r.meta, params: Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])])) };
    }
    return null;
  }

  start(onNavigate) {
    const go = () => onNavigate(window.location.hash.replace(/^#/, '') || '/');
    window.addEventListener('hashchange', go);
    go();
  }

  navigate(path) { window.location.hash = path; }
}
