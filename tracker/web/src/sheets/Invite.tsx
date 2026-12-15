import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { shareLink } from '../lib/tg.ts';
import type { AccessState, Invite as InviteT } from '../lib/types.ts';
import { Btn, Chips, Field } from '../components/ui.tsx';
import Icon from '../components/Icon.tsx';

/** Сроки доступа зрителя; null — бессрочно. */
export const DURATIONS: { value: number | null; label: string }[] = [
  { value: 1, label: '1 день' }, { value: 7, label: 'неделя' }, { value: 30, label: 'месяц' },
  { value: 90, label: '3 месяца' }, { value: null, label: 'бессрочно' },
];
export const durationLabel = (days: number | null): string =>
  days ? (DURATIONS.find((d) => d.value === days)?.label ?? `${days} дн.`) : 'бессрочно';

export const SHARE_TEXT = 'Открываю тебе просмотр моих финансов. Ссылка одноразовая, действует сутки.';

/** Шторка «Пригласить на просмотр»: выбор срока → создать приглашение → отправить ссылку. */
export default function Invite({ onAccess }: { onAccess: (a: AccessState) => void }) {
  const { run, toast } = useApp();
  const [days, setDays] = useState<number | null>(7);
  const [busy, setBusy] = useState(false);

  const create = async () => {
    setBusy(true);
    let link = '';
    const ok = await run(async () => {
      const inv = await api<InviteT>('/access/invites', { method: 'POST', body: { days } });
      link = inv.link;
      onAccess(await api<AccessState>('/access'));
    }, 'Ссылка создана');
    if (!ok) return setBusy(false);
    shareLink(link, SHARE_TEXT, toast);
  };

  return (
    <>
      <h3>Пригласить на просмотр</h3>
      <p className="lead">Человек увидит дашборд и отчёты, но ничего не сможет менять.</p>
      <Field label="На какой срок"><Chips options={DURATIONS} value={days} onChange={setDays} /></Field>
      <p className="lead">Срок считается с момента, когда человек откроет ссылку. Сама ссылка одноразовая и действует сутки.</p>
      <Btn onClick={create} disabled={busy}><Icon name="share" size={18} stroke={2} />Создать и отправить ссылку</Btn>
    </>
  );
}
