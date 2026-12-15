import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import { fdate, fmt } from '../lib/format.ts';
import type { Income } from '../lib/types.ts';
import { Btn, Field, MoneyInput } from '../components/ui.tsx';
import Icon from '../components/Icon.tsx';

/**
 * Отметка зарплаты за выплату payday (15-е или последний день месяца).
 * received — уже отмеченная запись или null. Используется на «Прогнозе» и в «Истории».
 */
export default function Salary({ payday, expected = 0, received = null }: { payday: string; expected?: number; received?: Income | null }) {
  const { data, run, toast } = useApp();
  const today = data.today;
  const [amount, setAmount] = useState(received ? received.amount : expected);
  const [when, setWhen] = useState(received ? received.received_on : (payday <= today ? payday : today));
  const [note, setNote] = useState(received?.note ?? '');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!amount) return toast('Введи сумму');
    setBusy(true);
    const body = { payday, amount, received_on: when || null, note };
    if (!(await run(() => api('/salary', { method: 'POST', body }), 'Зарплата отмечена'))) setBusy(false);
  };
  const remove = async () => {
    if (!received || !(await confirmAsk('Снять отметку о зарплате?'))) return;
    await run(() => api('/incomes/' + received.id, { method: 'DELETE' }), 'Отметка снята');
  };

  return (
    <>
      <h3>Зарплата за {fdate(payday)}</h3>
      {received
        ? <p className="lead"><span className="tag pos">пришла {fdate(received.received_on)}, {fmt(received.amount)} сум</span></p>
        : <p className="lead">По плану: {fmt(expected)} сум</p>}
      <Field label="Сколько пришло, сум"><MoneyInput value={amount} onChange={setAmount} /></Field>
      <Field label="Когда пришла"><input type="date" max={today} value={when} onChange={(e) => setWhen(e.target.value)} /></Field>
      <Field label="Комментарий"><input maxLength={200} placeholder="необязательно" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <div className="btns">
        <Btn onClick={save} disabled={busy}>{received ? 'Сохранить' : <><Icon name="check" size={18} stroke={2.4} />Зарплата пришла</>}</Btn>
        {received && <Btn kind="danger" onClick={remove}>Снять отметку</Btn>}
      </div>
    </>
  );
}
