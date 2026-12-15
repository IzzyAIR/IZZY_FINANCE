import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import type { Goal } from '../lib/types.ts';
import { Btn, Chips, Field, MoneyInput, Seg } from '../components/ui.tsx';
import Icon from '../components/Icon.tsx';

const EMOJI = ['🎯', '🎓', '🛟', '🏠', '🚗', '✈️', '💍', '💻', '🤝'];

// Создание цели (без goal) или правка существующей.
export default function GoalEdit({ goal }: { goal?: Goal }) {
  const { run, toast } = useApp();
  const [name, setName] = useState(goal?.name ?? '');
  const [emoji, setEmoji] = useState(goal?.emoji || '🎯');
  const [kind, setKind] = useState<'save' | 'debts'>(goal?.kind ?? 'save');
  const [target, setTarget] = useState(goal?.target ?? 0);
  const [deadline, setDeadline] = useState(goal?.deadline ?? '');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!name.trim()) return toast('Введи название');
    if (kind === 'save' && !target) return toast('Введи сумму цели');
    let body: Record<string, unknown> = {};
    if (!goal) {
      body = { name: name.trim(), emoji, kind, target, deadline: deadline || null };
    } else {
      // только изменённые поля; пустой срок — сбросить
      if (name.trim() !== goal.name) body.name = name.trim();
      if (emoji !== goal.emoji) body.emoji = emoji;
      if (target !== goal.target) body.target = target;
      if (deadline !== (goal.deadline ?? '')) body.deadline = deadline || null;
      if (!Object.keys(body).length) return toast('Ничего не изменилось');
    }
    setBusy(true);
    const ok = goal
      ? await run(() => api('/goals/' + goal.key, { method: 'PUT', body }), 'Цель сохранена')
      : await run(() => api('/goals', { method: 'POST', body }), 'Цель добавлена');
    if (!ok) setBusy(false);
  };
  const archive = async () => {
    if (!goal || !(await confirmAsk(`Убрать цель «${goal.name}» в архив? Платежи и движения останутся.`))) return;
    await run(() => api('/goals/' + goal.key, { method: 'DELETE' }), 'Цель в архиве');
  };

  return (
    <>
      <h3>{goal ? 'Изменить цель' : 'Новая цель'}</h3>
      <Field label="Название"><input maxLength={60} placeholder="Например, подушка безопасности" value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Эмодзи"><Chips value={emoji} onChange={setEmoji} options={EMOJI.map((e) => ({ value: e, label: e }))} /></Field>
      {!goal && (
        <>
          <Seg label="Вид" value={kind} onChange={setKind}
            options={[{ value: 'save', label: 'Накопление' }, { value: 'debts', label: 'Долги' }]} />
          <p className="muted small" style={{ margin: '-6px 0 0' }}>
            {kind === 'save' ? 'Откладываешь деньги вручную или платежами с этой целью.' : 'Считается по платежам с этой целью: сколько долгов уже закрыто.'}
          </p>
        </>
      )}
      {(kind === 'save' || goal) && (
        <Field label={kind === 'save' ? 'Сумма цели, сум' : 'Сумма, сум (необязательно)'}><MoneyInput value={target} onChange={setTarget} /></Field>
      )}
      <Field label="Срок (необязательно)"><input type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} /></Field>
      {deadline && (
        <button type="button" className="link" style={{ alignSelf: 'flex-start', margin: '-8px 0 0', padding: '8px 0' }} onClick={() => setDeadline('')}>Убрать срок</button>
      )}
      <div className="btns">
        <Btn onClick={save} disabled={busy}>{goal ? 'Сохранить' : 'Создать'}</Btn>
        {goal && <Btn kind="danger" onClick={archive}><Icon name="archive" size={18} />Убрать в архив</Btn>}
      </div>
    </>
  );
}
