// Общие кирпичики интерфейса. Экраны собираются из них, стили — в styles.css.
import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react';
import { fmt, digits, fdate, MONTHS_SHORT, pd } from '../lib/format.ts';
import type { Obligation } from '../lib/types.ts';
import type { IconName } from './Icon.tsx';


export function Card({ title, aside, children, className = '', ...rest }:
  { title?: ReactNode; aside?: ReactNode; children?: ReactNode } & Omit<HTMLAttributes<HTMLElement>, 'title'>) {
  return (
    <section className={`card ${className}`} {...rest}>
      {(title || aside) && <Head title={title} aside={aside} />}
      {children}
    </section>
  );
}

/** Заголовок секции; aside — строка (серым справа) или узел (например, LinkBtn). */
export function Head({ title, aside }: { title?: ReactNode; aside?: ReactNode }) {
  return (
    <div className="head">
      <h2>{title}</h2>
      {typeof aside === 'string' ? <span className="aside">{aside}</span> : aside}
    </div>
  );
}

export function LinkBtn({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return <button type="button" className="link" onClick={onClick}>{children}</button>;
}

/** Заголовок раздела над карточкой: «Ближайшие платежи ··· Все». */
export function Sec({ title, aside }: { title: ReactNode; aside?: ReactNode }) {
  return (
    <div className="sec">
      <h2>{title}</h2>
      {typeof aside === 'string' ? <span className="aside">{aside}</span> : aside}
    </div>
  );
}

/** Полоса «сколько из скольких»: near — почти план, over — сверх плана; mark — черта темпа месяца, в процентах. */
export function Bar({ value, max, tone = '', mark, thin }: { value: number; max: number; tone?: '' | 'near' | 'over'; mark?: number; thin?: boolean }) {
  const p = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className={`bar ${thin ? 'thin' : ''}`} role="img" aria-label={`${Math.round(p)}%`}>
      <i className={tone} style={{ width: `${p}%` }} />
      {mark !== undefined && <b style={{ left: `${Math.min(100, mark)}%` }} />}
    </div>
  );
}

/** Строка списка: плитка слева, текст, сумма справа. С onClick — кнопка. */
export function Item({ tile, tileClass = '', title, sub, amount, amountSub, amountClass = '', onClick, done, trailing }: {
  tile?: ReactNode; tileClass?: string; title: ReactNode; sub?: ReactNode; amount?: ReactNode; amountSub?: ReactNode;
  amountClass?: string; onClick?: () => void; done?: boolean; trailing?: ReactNode;
}) {
  const inner = (
    <>
      {tile !== undefined && <span className={`tile ${tileClass}`}>{tile}</span>}
      <span className="body">
        <span className="title">{title}</span>
        {sub && <span className="sub">{sub}</span>}
      </span>
      {amount !== undefined && <span className={`amt ${amountClass}`}>{amount}{amountSub && <small>{amountSub}</small>}</span>}
      {trailing}
    </>
  );
  const cls = `item ${done ? 'done' : ''}`;
  return onClick ? <button type="button" className={cls} onClick={onClick}>{inner}</button> : <div className={cls}>{inner}</div>;
}

/** Плитка с датой: «20 / дек». */
export function DateTile({ date }: { date: string }) {
  const d = pd(date);
  return <span className="tile date"><b>{d.getDate()}</b><span>{MONTHS_SHORT[d.getMonth()]}</span></span>;
}

export function Btn({ kind = '', children, ...rest }: { kind?: '' | 'quiet' | 'danger' } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" className={`btn ${kind}`} {...rest}>{children}</button>;
}

export function Field({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}

/** Поле суммы: цифры с пробелами, наружу — число. big — крупное поле в начале шторки. */
export function MoneyInput({ value, onChange, big, placeholder = '0', autoFocus, id }:
  { value: number; onChange: (v: number) => void; big?: boolean; placeholder?: string; autoFocus?: boolean; id?: string }) {
  return (
    <input id={id} className={big ? 'amount-input' : undefined} inputMode="numeric" autoComplete="off" placeholder={placeholder}
      autoFocus={autoFocus} value={value ? fmt(value) : ''} onChange={(e) => onChange(digits(e.target.value))} />
  );
}

export interface Option<T> { value: T; label: ReactNode }

export function Chips<T extends string | number | null>({ options, value, onChange }: { options: Option<T>[]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="chips">
      {options.map((o) => (
        <button type="button" key={String(o.value)} className={`chip ${o.value === value ? 'on' : ''}`}
          aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function Seg<T extends string | number>({ options, value, onChange, label }: { options: Option<T>[]; value: T; onChange: (v: T) => void; label?: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button type="button" key={String(o.value)} className={o.value === value ? 'on' : ''}
          aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return <button type="button" className="switch" role="switch" aria-checked={checked} aria-label={label} onClick={() => onChange(!checked)} />;
}

export function Note({ children }: { children: ReactNode }) {
  return <p className="note">{children}</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** Статус платежа по сроку: просрочен / сегодня / скоро. */
export function DueTag({ ob, today }: { ob: Obligation; today: string }) {
  if (ob.done_on) return null;
  if (ob.overdue) return <span className="tag neg">просрочен</span>;
  if (ob.due_on === today) return <span className="tag warn">сегодня</span>;
  const soon = (pd(ob.due_on).getTime() - pd(today).getTime()) / 864e5 <= 2;
  return soon ? <span className="tag warn">скоро</span> : null;
}

/** «оплачено 5 декабря» или «20 декабря, вс». */
export const dueText = (ob: Obligation): string =>
  (ob.done_on ? `${ob.direction === 'in' ? 'получено' : 'оплачено'} ${fdate(ob.done_on)}` : fdate(ob.due_on, true));

/** Иконка платежа по смыслу. */
export function obIcon(ob: Obligation): IconName {
  if (ob.direction === 'in') return 'income';
  if (ob.kind.startsWith('gyap')) return 'cycle';
  if (ob.goal === 'debts') return 'debt';
  if (ob.goal) return 'cap';
  return 'doc';
}
