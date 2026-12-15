// Числа и даты. Суммы — целые сумы; минус — настоящий «−».
import type { IncomeKind, Method } from './types.ts';

export const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
export const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'нояб', 'дек'];
export const MONTHS_N = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
export const WD = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
export const WD_FULL = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
export const METHODS: Record<Method, string> = { card: 'Карта', cash: 'Наличные', transfer: 'Перевод' };
export const INCOME_KINDS: Record<IncomeKind, string> = { salary: 'Зарплата', side: 'Подработка', gift: 'Подарок', refund: 'Возврат', other: 'Другое' };

/** 25 600 000 */
export const fmt = (n: number | null | undefined): string => Math.round(n || 0).toLocaleString('ru-RU');
/** со знаком: −25 000, с plus — и +25 000 */
export const signed = (n: number, plus = false): string => (n < 0 ? '−' : plus && n > 0 ? '+' : '') + fmt(Math.abs(n));

/** коротко: 25,6 млн · 86 тыс */
export function short(n: number | null | undefined): string {
  const v = n || 0;
  const a = Math.abs(v);
  const s = v < 0 ? '−' : '';
  if (a >= 1e6) return s + (a / 1e6).toFixed(a >= 1e7 ? 1 : 2).replace(/\.?0+$/, '').replace('.', ',') + ' млн';
  if (a >= 1e3) return s + Math.round(a / 1e3) + ' тыс';
  return s + Math.round(a);
}
export const shortSigned = (n: number): string => (n > 0 ? '+' : '') + short(n);

export const pd = (isoDate: string): Date => { const [y, m, d] = isoDate.split('-').map(Number); return new Date(y, m - 1, d); };
export const iso = (d: Date): string => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const addDays = (isoDate: string, n: number): string => iso(new Date(pd(isoDate).getTime() + n * 864e5));
/** финансовый месяц дня, YYYY-MM: последний день месяца (день зарплаты) — уже следующий месяц */
export function finMonthKey(s: string): string {
  const d = pd(s);
  const last = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
  const m = d.getDate() === last ? new Date(d.getFullYear(), d.getMonth() + 1, 1) : d;
  return iso(m).slice(0, 7);
}
export const daysBetween = (a: string, b: string): number => Math.round((pd(b).getTime() - pd(a).getTime()) / 864e5);

/** 7 декабря · 7 декабря, пн */
export function fdate(s: string, withWd = false): string {
  const d = pd(s);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}` + (withWd ? `, ${WD[d.getDay()]}` : '');
}
/** 7 дек */
export const fdateShort = (s: string): string => { const d = pd(s); return `${d.getDate()} ${MONTHS_SHORT[d.getMonth()]}`; };
/** 7 декабря, 18:05 — из ISO с временем */
export function ftime(s: string): string {
  const d = new Date(s);
  return `${fdate(iso(d))}, ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export const pct = (a: number, b: number): number => (b > 0 ? Math.round((a / b) * 100) : 0);
export const digits = (s: string | null | undefined): number => Number(String(s || '').replace(/[^\d]/g, '')) || 0;

export function plural(n: number, one: string, few: string, many: string): string {
  const a = n % 10;
  const b = n % 100;
  if (a === 1 && b !== 11) return one;
  if (a >= 2 && a <= 4 && (b < 10 || b >= 20)) return few;
  return many;
}

/** срок доступа: «бессрочно» · «по 7 декабря» · «до 7 декабря, 18:05» · «истёк 7 декабря» */
export function untilText(exp: string | null | undefined): string {
  if (!exp) return 'бессрочно';
  const d = new Date(exp);
  if (d <= new Date()) return 'истёк ' + fdate(iso(d));
  if (d.getHours() === 0 && d.getMinutes() === 0) return 'по ' + fdate(iso(new Date(d.getTime() - 864e5)));
  return 'до ' + ftime(exp);
}
