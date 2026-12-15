import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { fmt } from '../lib/format.ts';
import type { Goal } from '../lib/types.ts';
import { Btn, Field, MoneyInput, Seg } from '../components/ui.tsx';

// Пополнить цель-накопление или снять с неё.
export default function GoalMove({ goal }: { goal: Goal }) {
  const { run, toast } = useApp();
  const [mode, setMode] = useState<'add' | 'take'>('add');
  const [amount, setAmount] = useState(0);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!amount) return toast('Введи сумму');
    setBusy(true);
    const body = { amount: mode === 'add' ? amount : -amount, note };
    if (!(await run(() => api(`/goals/${goal.key}/move`, { method: 'POST', body }), mode === 'add' ? 'Отложено' : 'Снято'))) setBusy(false);
  };

  return (
    <>
      <h3>{goal.emoji} {goal.name}</h3>
      <p className="lead">Сейчас {fmt(goal.current)} из {fmt(goal.target)} сум</p>
      <Seg label="Действие" value={mode} onChange={setMode}
        options={[{ value: 'add', label: 'Пополнить' }, { value: 'take', label: 'Снять' }]} />
      <Field label="Сумма, сум"><MoneyInput value={amount} onChange={setAmount} autoFocus /></Field>
      <Field label="Комментарий"><input maxLength={200} placeholder="необязательно" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <Btn onClick={save} disabled={busy}>{mode === 'add' ? 'Отложить' : 'Снять'}</Btn>
    </>
  );
}
