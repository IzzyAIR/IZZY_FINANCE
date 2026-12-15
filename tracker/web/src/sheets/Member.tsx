import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import { fdate, untilText } from '../lib/format.ts';
import type { AccessState, Member as MemberT } from '../lib/types.ts';
import { Btn, Chips, Field } from '../components/ui.tsx';
import { DURATIONS } from './Invite.tsx';

// undefined — срок ещё не выбран; null — бессрочно
type Days = number | null | undefined;

/** Шторка зрителя: новый срок (с этой минуты или по дату включительно) или убрать доступ. */
export default function Member({ member: m, onAccess }: { member: MemberT; onAccess: (a: AccessState) => void }) {
  const { data, run, toast } = useApp();
  const [days, setDays] = useState<Days>(undefined);
  const [until, setUntil] = useState('');
  const [busy, setBusy] = useState(false);

  const pickDays = (v: number | null) => { setDays(v); setUntil(''); };
  const pickDate = (v: string) => { setUntil(v); if (v) setDays(undefined); };

  const save = async () => {
    if (days === undefined && !until) return toast('Выбери срок или дату');
    setBusy(true);
    const body = until ? { until } : { days };
    const ok = await run(async () => {
      onAccess(await api<AccessState>('/access/members/' + m.user_id, { method: 'PUT', body }));
    }, 'Срок изменён');
    if (!ok) setBusy(false);
  };
  const remove = async () => {
    if (!(await confirmAsk(`Убрать доступ у «${m.name || 'без имени'}»? Финансы перестанут быть видны сразу.`))) return;
    await run(async () => {
      onAccess(await api<AccessState>('/access/members/' + m.user_id, { method: 'DELETE' }));
    }, 'Доступ убран');
  };

  return (
    <>
      <h3>{m.name || 'Без имени'}</h3>
      <p className="lead">{m.username ? `@${m.username} · ` : ''}просмотр с {fdate(m.added_at.slice(0, 10))}</p>
      <p><span className={`tag ${m.expired ? 'neg' : ''}`}>Сейчас: {untilText(m.expires_at)}</span></p>
      <Field label="Новый срок, считая с этой минуты">
        {/* value «ничего не выбрано» — несуществующее число, чтобы ни один чип не горел */}
        <Chips options={DURATIONS} value={days === undefined ? -1 : days} onChange={pickDays} />
      </Field>
      <Field label="Или по дату включительно">
        <input type="date" min={data.today} value={until} onChange={(e) => pickDate(e.target.value)} />
      </Field>
      <div className="btns">
        <Btn onClick={save} disabled={busy}>Сохранить срок</Btn>
        <Btn kind="danger" onClick={remove}>Убрать доступ</Btn>
      </div>
    </>
  );
}
