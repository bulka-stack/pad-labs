// Форматирование и словари подписей (без обращения к сети и DOM).
export const money = (cents, currency) => `${(cents / 100).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
export const dateTime = (iso) => (iso ? new Date(iso).toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'short' }) : '—');

export const BOOKING_STATUS = { pending: 'Ожидает оплаты', confirmed: 'Подтверждена', cancelled: 'Отменена' };
export const PAYMENT_STATUS = { pending: 'Обрабатывается', succeeded: 'Оплачен', failed: 'Отклонён', refunded: 'Возвращён', voided: 'Аннулирован' };
export const CANCEL_REASON = {
  user_cancelled: 'отменена пользователем', payment_failed: 'оплата не прошла', payment_timeout: 'оплата не поступила вовремя',
  refunded: 'платёж возвращён', payment_after_cancel: 'оплата пришла после отмены',
};
export const FAILURE_REASON = {
  card_declined: 'банк отклонил карту', insufficient_funds: 'недостаточно средств', invalid_payment_token: 'некорректный способ оплаты',
  amount_limit_exceeded: 'сумма превышает лимит',
};
export const PAYMENT_METHODS = [
  ['tok_visa', 'Visa •••• 4242 — оплата пройдёт'],
  ['tok_declined', 'Карта, которую банк отклонит (демо)'],
  ['tok_insufficient', 'Карта без денег на счёте (демо)'],
  ['tok_error', 'Сбой платёжного провайдера (демо)'],
];
export const NOTIFICATION_KIND = {
  welcome: 'Добро пожаловать', booking_created: 'Бронь принята', booking_confirmed: 'Бронь подтверждена', payment_failed: 'Оплата не прошла',
  booking_cancelled: 'Бронь отменена', payment_refunded: 'Возврат средств',
};

/** «2027-03-01T19:00:00Z» → значение для <input type="datetime-local"> в локальном времени. */
export function toLocalInput(iso) {
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
/** Значение datetime-local (локальное время) → ISO UTC для API. */
export const fromLocalInput = (v) => new Date(v).toISOString().replace(/\.\d{3}Z$/, 'Z');
/** «12.50» → 1250 центов. */
export const toCents = (v) => Math.round(parseFloat(String(v).replace(',', '.')) * 100);
