import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { fmt } from '../lib/format.ts';
import { Btn, Chips, Field, MoneyInput, Seg } from '../components/ui.tsx';

// Новый платёж (на сервере получает kind=custom).
export default function AddObligation() {
  const { data, run, toast } = useApp();
  const [title, setTitle] = useState('');
  const [due, setDue] = useState(data.today);
  const [amount, setAmount] = useState(0);
  const [currency, setCurrency] = useState<'UZS' | 'USD'>('UZS');
  const [direction, setDirection] = useState<'out' | 'in'>('out');
  const [goal, setGoal] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!title.trim()) return toast('Введи название');
    if (!due) return toast('Выбери срок');
    if (!amount) return toast('Введи сумму');
    setBusy(true);
    const body = { title: title.trim(), due_on: due, amount, currency, direction, goal, note: '' };
    if (!(await run(() => api('/obligations', { method: 'POST', body }), 'Платёж добавлен'))) setBusy(false);
  };

  return (
    <>
      <h3>Новый платёж</h3>
      <Field label="Название"><input maxLength={80} placeholder="Например, аренда" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Срок"><input type="date" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
      <Seg label="Направление" value={direction} onChange={setDirection}
        options={[{ value: 'out', label: 'Уходит' }, { value: 'in', label: 'Приходит' }]} />
      <Seg label="Валюта" value={currency} onChange={setCurrency}
        options={[{ value: 'UZS', label: 'Сум' }, { value: 'USD', label: 'Доллары' }]} />
      <Field label={currency === 'USD' ? 'Сумма, $' : 'Сумма, сум'}><MoneyInput value={amount} onChange={setAmount} /></Field>
      {currency === 'USD' && amount > 0 && (
        <p className="muted small" style={{ margin: '-8px 0 0' }}>По курсу {fmt(data.rate)}: ≈ {fmt(amount * data.rate)} сум</p>
      )}
      {data.goals.length > 0 && (
        <Field label="Засчитывать в цель">
          <Chips value={goal} onChange={setGoal}
            options={[{ value: null, label: 'Нет' }, ...data.goals.map((g) => ({ value: g.key as string | null, label: `${g.emoji} ${g.name}` }))]} />
        </Field>
      )}
      <Btn onClick={save} disabled={busy}>Добавить</Btn>
    </>
  );
}
