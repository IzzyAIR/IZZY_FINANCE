// «Деньги»: финансовый месяц со стрелками — остаток, категории, зарплаты, лента по дням.
import { useEffect, useState, type ReactNode } from 'react';
import { useApp, type ScreenProps } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { haptic } from '../lib/tg.ts';
import { fdate, fmt, INCOME_KINDS, METHODS, MONTHS_N, short, signed } from '../lib/format.ts';
import type { Expense, Flow, Income as IncomeRec, Obligation } from '../lib/types.ts';
import { Item, LinkBtn, Sec, Seg, obIcon } from '../components/ui.tsx';
import { BalanceCard, CategoryForecast } from '../components/Month.tsx';
import Icon from '../components/Icon.tsx';
import Salary from '../sheets/Salary.tsx';
import ExpenseEdit from '../sheets/ExpenseEdit.tsx';
import Income from '../sheets/Income.tsx';
import ObligationSheet from '../sheets/Obligation.tsx';

type Filter = 'all' | 'in' | 'out';
interface Row { date: string; sign: 1 | -1; amount: number; node: ReactNode }

/** сдвиг ключа месяца YYYY-MM на n месяцев */
function shiftMonth(key: string, n: number): string {
  const [y, m] = key.split('-').map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export default function Money({ opts }: ScreenProps) {
  const { data, canEdit, openSheet } = useApp();
  const [month, setMonth] = useState<string>(typeof opts.month === 'string' && opts.month ? opts.month : data.month.key);
  const [flow, setFlow] = useState<Flow | null>(null);
  const [failed, setFailed] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');

  useEffect(() => {
    if (typeof opts.month === 'string' && opts.month) setMonth(opts.month);
  }, [opts.month]);

  // при смене месяца и после любых изменений (дашборд перечитан → data новый)
  useEffect(() => {
    let alive = true;
    api<Flow>('/flow?month=' + month)
      .then((f) => { if (alive) { setFlow(f); setFailed(false); } })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [month, data]);

  const nav = (dir: number) => { haptic(); setMonth((m) => shiftMonth(m, dir)); };
  const [y, mo] = month.split('-').map(Number);
  const f = flow && flow.month === month ? flow : null;

  const head = (
    <div className="monthnav">
      <button type="button" className="iconbtn" aria-label="Предыдущий месяц" onClick={() => nav(-1)}><Icon name="left" /></button>
      <div className="mid"><b>{MONTHS_N[mo - 1]} {y}</b>{f && <small>{fdate(f.start)} – {fdate(f.end)}</small>}</div>
      <button type="button" className="iconbtn" aria-label="Следующий месяц" onClick={() => nav(1)}><Icon name="right" /></button>
    </div>
  );

  if (!f) {
    return (
      <>
        {head}
        {failed ? <div className="card empty">Не удалось загрузить месяц</div>
          : <><div className="skeleton" style={{ height: 110 }} /><div className="skeleton" style={{ height: 160 }} /></>}
      </>
    );
  }

  const today = data.today;
  const openExpense = (e: Expense) => (canEdit ? () => openSheet(<ExpenseEdit expense={e} />) : undefined);
  const openIncome = (i: IncomeRec) => {
    if (!canEdit) return undefined;
    if (i.kind === 'salary') {
      const payday = i.payday ?? i.received_on;
      const expected = f.paydays.find((p) => p.payday === payday)?.expected ?? 0;
      return () => openSheet(<Salary payday={payday} expected={expected} received={i} />);
    }
    return () => openSheet(<Income income={i} />);
  };
  const paidRow = (o: Obligation) => (
    <Item key={'o' + o.id} tile={<Icon name={obIcon(o)} />} title={o.title}
      sub={'платёж по графику' + (o.currency === 'USD' ? ` · $${fmt(o.amount)}` : '')}
      amount={'−' + fmt(o.done_uzs)} onClick={canEdit ? () => openSheet(<ObligationSheet ob={o} />) : undefined} />
  );

  const rows: Row[] = [];
  if (filter !== 'out') {
    f.incomes.forEach((i) => rows.push({
      date: i.received_on, sign: 1, amount: i.amount,
      node: (
        <Item key={'i' + i.id} tile={<Icon name={i.kind === 'salary' ? 'wallet' : 'income'} />} tileClass="in"
          title={(INCOME_KINDS[i.kind] || 'Поступление') + (i.kind === 'salary' && i.payday ? ' за ' + fdate(i.payday) : '')}
          sub={i.note || 'поступление'} amount={'+' + fmt(i.amount)} amountClass="pos" onClick={openIncome(i)} />
      ),
    }));
  }
  if (filter !== 'in') {
    f.expenses.forEach((e) => rows.push({
      date: e.spent_on, sign: -1, amount: e.amount,
      node: (
        <Item key={'e' + e.id} tile={e.emoji} title={e.category_name}
          sub={[e.note, METHODS[e.method]].filter(Boolean).join(' · ')} amount={'−' + fmt(e.amount)} onClick={openExpense(e)} />
      ),
    }));
    f.obligations.forEach((o) => {
      if (o.done_on) rows.push({ date: o.done_on, sign: -1, amount: o.done_uzs ?? 0, node: paidRow(o) });
    });
  }
  const byDay = new Map<string, Row[]>();
  rows.forEach((r) => byDay.set(r.date, [...(byDay.get(r.date) ?? []), r]));
  const days = [...byDay.keys()].sort().reverse();

  return (
    <>
      {head}
      <BalanceCard b={f.balance} />
      <CategoryForecast b={f.balance} />

      <Sec title="Зарплаты" aside={canEdit ? <LinkBtn onClick={() => openSheet(<Income />)}>Другое поступление</LinkBtn> : undefined} />
      <div className="list">
        {f.paydays.length === 0 && <div className="empty">В этом месяце выплат нет</div>}
        {f.paydays.map((p) => {
          const r = p.received;
          if (r) {
            const diff = r.amount - p.expected;
            return (
              <Item key={p.payday} tile={<Icon name="wallet" />} tileClass="in" title={`Зарплата за ${fdate(p.payday)}`}
                sub={<span className="tag pos">пришла {fdate(r.received_on)}</span>}
                amount={'+' + fmt(r.amount)} amountClass="pos"
                amountSub={diff ? `${diff > 0 ? '+' : '−'}${short(Math.abs(diff))} к плану` : undefined}
                onClick={canEdit ? () => openSheet(<Salary payday={p.payday} expected={p.expected} received={r} />) : undefined} />
            );
          }
          const late = p.payday <= today;
          return (
            <Item key={p.payday} tile={<Icon name="wallet" />} title={`Зарплата за ${fdate(p.payday)}`}
              sub={<>{late ? <span className="tag warn">не отмечена</span> : 'ожидается'} · {fmt(p.expected)}</>}
              trailing={canEdit
                ? <button type="button" className={`mini ${late ? '' : 'quiet'}`}
                  onClick={() => openSheet(<Salary payday={p.payday} expected={p.expected} />)}>Пришла</button>
                : undefined} />
          );
        })}
      </div>

      <div style={{ marginTop: 24 }}>
        <Seg<Filter> label="Фильтр" value={filter} onChange={setFilter}
          options={[{ value: 'all', label: 'Всё' }, { value: 'in', label: 'Поступления' }, { value: 'out', label: 'Расходы' }]} />
      </div>
      {days.length === 0 ? (
        <div className="card empty" style={{ marginTop: 14 }}>
          Записей нет.{canEdit && <><br />Трата — кнопкой «+» или боту «45к такси», поступление — боту «+500к подработка».</>}
        </div>
      ) : days.map((day) => {
        const list = byDay.get(day) ?? [];
        const net = list.reduce((s, r) => s + r.sign * r.amount, 0);
        return (
          <div key={day}>
            <div className="dayhead"><span>{fdate(day, true)}</span><span className="num">{signed(net, true)}</span></div>
            <div className="list">{list.map((r) => r.node)}</div>
          </div>
        );
      })}
    </>
  );
}
