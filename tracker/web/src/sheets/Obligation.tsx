import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import { fdate, fmt } from '../lib/format.ts';
import type { Obligation } from '../lib/types.ts';
import { Btn, DueTag, Field, MoneyInput } from '../components/ui.tsx';
import Icon from '../components/Icon.tsx';

// Просмотр платежа: отметить оплаченным (полученным), снять отметку, удалить.
export default function ObligationSheet({ ob }: { ob: Obligation }) {
  const { data, run, toast } = useApp();
  const isIn = ob.direction === 'in';
  const [sum, setSum] = useState(ob.uzs);
  const [busy, setBusy] = useState(false);
  const goal = ob.goal ? data.goals.find((g) => g.key === ob.goal) : null;

  const done = async () => {
    if (!sum) return toast('Введи сумму');
    setBusy(true);
    const body = { done_uzs: sum };
    if (!(await run(() => api(`/obligations/${ob.id}/done`, { method: 'POST', body }), isIn ? 'Получение отмечено' : 'Оплата отмечена'))) setBusy(false);
  };
  const undo = () => run(() => api(`/obligations/${ob.id}/done`, { method: 'DELETE' }), 'Отметка снята');
  const remove = async () => {
    if (!(await confirmAsk(`Удалить платёж «${ob.title}»?`))) return;
    await run(() => api('/obligations/' + ob.id, { method: 'DELETE' }), 'Платёж удалён');
  };

  return (
    <>
      <h3>{ob.title}</h3>
      <p className="lead">
        {ob.done_on
          ? <span className="tag pos">{isIn ? 'получено' : 'оплачено'} {fdate(ob.done_on)}, {fmt(ob.done_uzs ?? ob.uzs)} сум</span>
          : <>Срок: {fdate(ob.due_on, true)} <DueTag ob={ob} today={data.today} /></>}
      </p>
      <div className="sunken">
        <div className="md">{isIn ? '+' : ''}{fmt(ob.uzs)} сум</div>
        {ob.currency === 'USD' && <div className="muted small">${fmt(ob.amount)} по курсу {fmt(data.rate)}</div>}
        {goal && <div className="muted small">Засчитывается в цель: {goal.emoji} {goal.name}</div>}
        {ob.note && <div className="muted small">{ob.note}</div>}
      </div>
      {!ob.done_on && (
        <>
          <Field label="Фактическая сумма, сум"><MoneyInput value={sum} onChange={setSum} /></Field>
          {ob.currency === 'USD' && (
            <p className="muted small" style={{ margin: '-8px 0 0' }}>${fmt(ob.amount)} по курсу {fmt(data.rate)} — впиши, сколько вышло на самом деле.</p>
          )}
        </>
      )}
      <div className="btns">
        {ob.done_on
          ? <Btn kind="quiet" onClick={undo}>Снять отметку</Btn>
          : <Btn onClick={done} disabled={busy}><Icon name="check" size={18} stroke={2.4} />{isIn ? 'Получил' : 'Оплатил'}</Btn>}
        <Btn kind="danger" onClick={remove}>Удалить платёж</Btn>
      </div>
    </>
  );
}
