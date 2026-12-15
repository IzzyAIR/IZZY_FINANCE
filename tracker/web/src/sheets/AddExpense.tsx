import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { addDays, METHODS, short } from '../lib/format.ts';
import type { Method } from '../lib/types.ts';
import { Btn, Chips, Field, MoneyInput, Seg } from '../components/ui.tsx';

const QUICK = [20000, 40000, 50000, 100000, 500000, 1000000];

/** Новая трата: сумма, категория, способ оплаты, день, комментарий. */
export default function AddExpense() {
  const { data, run, toast } = useApp();
  const [amount, setAmount] = useState(0);
  const [category, setCategory] = useState<string | null>(null);
  const [method, setMethod] = useState<Method>('card');
  const [day, setDay] = useState(0);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!amount) return toast('Введи сумму');
    if (!category) return toast('Выбери категорию');
    setBusy(true);
    const body = { amount, category, method, note, spent_on: addDays(data.today, -day) };
    if (!(await run(() => api('/expenses', { method: 'POST', body }), 'Записано'))) setBusy(false);
  };

  return (
    <>
      <h3>Новая трата</h3>
      <div>
        <MoneyInput big autoFocus value={amount} onChange={setAmount} placeholder="0 сум" />
        <div className="chips" style={{ marginTop: 12 }}>
          {QUICK.map((v) => <button type="button" key={v} className="chip" onClick={() => setAmount(v)}>{short(v)}</button>)}
        </div>
      </div>
      <Field label="Категория">
        <Chips<string | null> value={category} onChange={setCategory}
          options={data.categories.map((c) => ({ value: c.key, label: `${c.emoji} ${c.name}` }))} />
      </Field>
      <Field label="Оплата">
        <Seg<Method> value={method} onChange={setMethod} label="Способ оплаты"
          options={(Object.keys(METHODS) as Method[]).map((value) => ({ value, label: METHODS[value] }))} />
      </Field>
      <Field label="Когда">
        <Seg<number> value={day} onChange={setDay} label="День"
          options={[{ value: 0, label: 'Сегодня' }, { value: 1, label: 'Вчера' }, { value: 2, label: 'Позавчера' }]} />
      </Field>
      <Field label="Комментарий">
        <input maxLength={200} placeholder="необязательно" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <Btn onClick={save} disabled={busy}>Записать</Btn>
    </>
  );
}
