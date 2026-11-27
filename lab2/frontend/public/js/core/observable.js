// Паттерн «Наблюдатель»: Model хранит состояние и уведомляет подписчиков (контроллеры), когда оно изменилось.
export class Observable {
  #subs = new Set();
  state = {};

  subscribe(fn) {
    this.#subs.add(fn);
    return () => this.#subs.delete(fn);
  }

  setState(patch) {
    this.state = { ...this.state, ...patch };
    for (const fn of [...this.#subs]) fn(this.state);
  }
}
