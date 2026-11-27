// Базовый Controller. Контроллер: (1) получает действия пользователя из DOM (делегирование событий по data-action),
// (2) вызывает сервисы/репозитории, (3) обновляет Model, (4) перерисовывает View при изменении Model.
// View — чистая функция «состояние → HTML», она не ходит в сеть и не меняет состояние.
export class Controller {
  /** @param {(state:any, ctx:any)=>string} view */
  constructor(view) {
    this.view = view;
    this.el = null;
    this.params = {};
    this.unsubs = [];
    this.actions = {};
  }

  /** Переопределяется: какие модели слушать и откуда брать состояние для View. */
  models() { return []; }
  viewState() { return Object.assign({}, ...this.models().map((m) => m.state)); }
  async onEnter() {}
  onLeave() {}

  async enter(el, params) {
    this.el = el;
    this.params = params;
    this.unsubs = this.models().map((m) => m.subscribe(() => this.render()));
    el.onclick = (e) => { const t = e.target.closest('[data-action]'); if (t) this.#dispatch(t.dataset.action, t, e); };
    el.onsubmit = (e) => { e.preventDefault(); const f = e.target; this.#dispatch(f.dataset.submit, f, e); };
    el.oninput = (e) => { const t = e.target.closest('[data-input]'); if (t) this.#dispatch(t.dataset.input, t, e); };
    el.onchange = (e) => { const t = e.target.closest('[data-change]'); if (t) this.#dispatch(t.dataset.change, t, e); };
    this.render();
    await this.onEnter(params);
  }

  leave() {
    this.onLeave();
    this.unsubs.forEach((u) => u());
    this.unsubs = [];
    if (this.el) { this.el.onclick = this.el.onsubmit = this.el.oninput = this.el.onchange = null; }
  }

  #dispatch(name, target, event) {
    const fn = this.actions[name];
    if (!fn) return;
    Promise.resolve(fn.call(this, target, event)).catch((err) => this.onError(err));
  }

  onError(err) { console.error(err); }

  render() {
    if (!this.el) return;
    // сохраняем фокус и позицию курсора в полях ввода (поиск не должен «терять» фокус при перерисовке)
    const a = document.activeElement;
    const keep = a && a.dataset && a.dataset.keep && this.el.contains(a) ? { key: a.dataset.keep, s: a.selectionStart, e: a.selectionEnd } : null;
    this.el.innerHTML = this.view(this.viewState(), this);
    if (keep) {
      const n = this.el.querySelector(`[data-keep="${keep.key}"]`);
      if (n) { n.focus(); try { n.setSelectionRange(keep.s, keep.e); } catch { /* не текстовое поле */ } }
    }
  }

  /** Значения полей формы как объект. */
  static formData(form) { return Object.fromEntries(new FormData(form).entries()); }
}
