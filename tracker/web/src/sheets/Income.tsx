import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import { fdate, fmt, INCOME_KINDS } from '../lib/format.ts';
import type { Income as IncomeRec, IncomeKind } from '../lib/types.ts';
import { Btn, Chips, Field, MoneyInput, Note } from '../components/ui.tsx';

const KINDS = (Object.keys(INCOME_KINDS) as IncomeKind[]).filter((k) => k !== 'salary');

/** Без income — форма нового поступления; с income — просмотр и удаление. */
export default function Income({ income }: { income?: IncomeRec }) {
  const { data, run, toast } = useApp();
  const [amount, setAmount] = useState(0);
  const [kind, setKind] = useState<IncomeKind>('side');
  const [when, setWhen] = useState(data.today);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  if (income) {
    const remove = async () => {
      if (!(await confirmAsk('Удалить это поступление?'))) return;
      await run(() => api('/incomes/' + income.id, { method: 'DELETE' }), 'Удалено');
    };
    return (
      <>
        <h3>{INCOME_KINDS[income.kind] || 'Поступление'}</h3>
        <div className="lg pos">+{fmt(income.amount)}<span className="unit">сум</span></div>
        <p className="lead">{fdate(income.received_on, true)}{income.note ? ` · ${income.note}` : ''}</p>
        <Btn kind="danger" onClick={remove}>Удалить поступление</Btn>
      </>
    );
  }

  const save = async () => {
    if (!amount) return toast('Введи сумму');
    setBusy(true);
    const body = { amount, kind, received_on: when || null, note };
    if (!(await run(() => api('/incomes', { method: 'POST', body }), 'Записано'))) setBusy(false);
  };

  return (
    <>
      <h3>Поступление</h3>
      <MoneyInput big autoFocus value={amount} onChange={setAmount} placeholder="0 сум" />
      <Field label="Что это">
        <Chips<IncomeKind> value={kind} onChange={setKind} options={KINDS.map((k) => ({ value: k, label: INCOME_KINDS[k] }))} />
      </Field>
      <Field label="Дата"><input type="date" max={data.today} value={when} onChange={(e) => setWhen(e.target.value)} /></Field>
      <Field label="Комментарий">
        <input maxLength={200} placeholder="необязательно" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <Btn onClick={save} disabled={busy}>Записать</Btn>
      <Note>Зарплату отмечай кнопкой «Пришла» у нужной выплаты — так она привяжется к своему периоду.</Note>
    </>
  );
}
