// Остаток месяца и траты по категориям — на «Обзоре» (текущий месяц) и в «Деньгах» (любой месяц).
import type { ReactNode } from 'react';
import { fmt, pct, short, signed } from '../lib/format.ts';
import type { Balance } from '../lib/types.ts';
import { Bar, Sec } from './ui.tsx';

const tone = (n: number) => (n < 0 ? 'neg' : n > 0 ? 'pos' : '');

function Line({ color, label, sub, children }: { color: string; label: string; sub?: string; children: ReactNode }) {
  return (
    <div>
      <dt><i style={{ ['--c' as string]: color }} /><span>{label}{sub && <small>{sub}</small>}</span></dt>
      <dd className="num">{children}</dd>
    </div>
  );
}

const amount = (n: number, sign: string) => (n ? sign + fmt(n) : '0');
/** «пришло 3,2 млн · ждём ещё 1 млн» */
const both = (a: string, av: number, b: string, bv: number) =>
  [av ? `${a} ${short(av)}` : '', bv ? `${b} ${short(bv)}` : ''].filter(Boolean).join(' · ');

/** Остаток месяца: доходы − траты по категориям − платежи по графику = останется. */
export function BalanceCard({ b }: { b: Balance }) {
  const inc = b.income, exp = b.expenses, obl = b.obligations;
  const carry = b.carry ? (
    <Line color="var(--ink-3)" label="Остаток с прошлого месяца" sub={b.state === 'future' ? 'ожидается, если всё пойдёт по плану' : undefined}>
      <span className={tone(b.carry)}>{signed(b.carry, true)}</span>
    </Line>
  ) : null;

  if (b.state === 'past') {
    return (
      <section className="card">
        <div className="eyebrow">Остаток на конец месяца</div>
        <span className={`lg num bal-big ${tone(b.real)}`}>{signed(b.real, true)}<span className="unit">сум</span></span>
        {b.carry !== 0 && <p className="hint small muted">за сам месяц {signed(b.net, true)}</p>}
        <dl className="ledger bal-ledger">
          {carry}
          <Line color="var(--c-in)" label="Доходы">{amount(inc.fact, '+')}</Line>
          <Line color="var(--c-spent)" label="Траты" sub={b.plan_spend ? `план был ${short(b.plan_spend)}` : undefined}>{amount(exp.fact, '−')}</Line>
          <Line color="var(--c-paid)" label="Платежи по графику">{amount(obl.fact, '−')}</Line>
        </dl>
      </section>
    );
  }

  const incSub = inc.rest ? both('пришло', inc.fact, inc.fact ? 'ждём ещё' : 'ждём', inc.rest) : (inc.fact ? 'всё пришло' : '');
  return (
    <section className="card">
      <div className="eyebrow">Останется к концу месяца</div>
      <span className={`lg num bal-big ${tone(b.expected)}`}>{signed(b.expected, true)}<span className="unit">сум</span></span>
      <p className="hint small muted">если траты пойдут по плану категорий и все платежи по графику будут оплачены</p>
      <dl className="ledger bal-ledger">
        {carry}
        <Line color="var(--c-in)" label="Доходы за месяц" sub={incSub}>{amount(inc.total, '+')}</Line>
        <Line color="var(--c-spent)" label="Траты по категориям" sub={both('потрачено', exp.fact, exp.fact ? 'ещё' : 'по плану', exp.rest)}>{amount(exp.total, '−')}</Line>
        <Line color="var(--c-paid)" label="Платежи по графику" sub={both('оплачено', obl.fact, obl.fact ? 'осталось' : 'к оплате', obl.rest)}>{amount(obl.total, '−')}</Line>
        <div className="bal-total"><dt>Останется</dt><dd className={`num ${tone(b.expected)}`}>{signed(b.expected, true)}</dd></div>
      </dl>
      {b.state === 'current' && (
        <div className="bal-now">
          <span>Сейчас на руках<small>{b.carry ? 'остаток с прошлого месяца + пришло' : 'пришло'} минус уже потрачено и оплачено</small></span>
          <b className={`num ${tone(b.real)}`}>{signed(b.real, true)}</b>
        </div>
      )}
      {b.state === 'current' && (
        <div className="bal-now">
          <span>Свободно из пришедших<small>на руках минус ещё к оплате по графику{obl.rest ? ` (${short(obl.rest)})` : ''}, без ожидаемых доходов</small></span>
          <b className={`num ${tone(b.free_now)}`}>{signed(b.free_now, true)}</b>
        </div>
      )}
    </section>
  );
}

/** Траты месяца по категориям: потрачено / план и сколько ещё уйдёт. */
export function CategoryForecast({ b }: { b: Balance }) {
  if (!b.categories.length) return null;
  const closed = b.state === 'past';
  const aside = closed ? `${short(b.expenses.fact)} из ${short(b.plan_spend)}` : `ожидается ${short(b.expenses.total)}`;
  return (
    <>
      <Sec title="Траты по категориям" aside={aside} />
      <section className="card">
        {b.categories.map((c) => {
          const cp = pct(c.spent, c.plan || c.spent || 1);
          const cls = c.over ? 'over' : cp >= 90 && c.rest ? 'near' : '';
          let hint: ReactNode;
          if (c.over) hint = <span className="neg">сверх плана на {short(c.over)}</span>;
          else if (closed) hint = c.plan > c.spent ? `сэкономлено ${short(c.plan - c.spent)}` : 'ровно по плану';
          else hint = c.rest ? `ещё ${short(c.rest)} по плану` : 'план выполнен';
          return (
            <div className="meter" key={c.key}>
              <div className="row">
                <span className="name">{c.emoji} {c.name}</span>
                <span className="num small"><b>{short(c.spent)}</b> <span className="faint">/ {c.plan ? short(c.plan) : 'без плана'}</span></span>
              </div>
              <Bar thin value={c.spent} max={c.plan || c.spent || 1} tone={cls} />
              <div className="hint">{hint}</div>
            </div>
          );
        })}
      </section>
    </>
  );
}
