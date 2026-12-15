// «Ещё» (только владелец): доступ на просмотр, основное, план по категориям, цели.
import { useEffect, useState } from 'react';
import { useApp, type ScreenProps } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { shareLink } from '../lib/tg.ts';
import { digits, fdate, fmt, ftime, untilText } from '../lib/format.ts';
import type { AccessState } from '../lib/types.ts';
import { Btn, Item, LinkBtn, MoneyInput, Note, Sec, Switch } from '../components/ui.tsx';
import Icon from '../components/Icon.tsx';
import CategoryEdit from '../sheets/CategoryEdit.tsx';
import GoalEdit from '../sheets/GoalEdit.tsx';
import Invite, { durationLabel, SHARE_TEXT } from '../sheets/Invite.tsx';
import Member from '../sheets/Member.tsx';

const toRate = (s: string): number => Number(s.replace(/\s/g, '').replace(',', '.'));
const chevron = <span className="faint" aria-hidden="true"><Icon name="right" size={18} /></span>;

export default function More(_props: ScreenProps) {
  const { data, run, toast, openSheet } = useApp();
  const s = data.settings;

  // --- основное и план ---
  const [rate, setRate] = useState(String(Number(s.usd_rate) || '').replace('.', ','));
  const [main, setMain] = useState(Number(s.salary_main) || 0);
  const [mid, setMid] = useState(Number(s.salary_mid) || 0);
  const [start, setStart] = useState(s.tracking_start);
  const [opening, setOpening] = useState(Number(s.opening_balance) || 0);
  const [plans, setPlans] = useState<Record<string, number>>(() => Object.fromEntries(data.categories.map((c) => [c.key, c.plan])));
  const [busy, setBusy] = useState(false);
  // категорию добавили или убрали в архив — подтягиваем план, не трогая введённое
  useEffect(() => {
    setPlans((prev) => Object.fromEntries(data.categories.map((c) => [c.key, prev[c.key] ?? c.plan])));
  }, [data.categories]);

  const save = async () => {
    const r = toRate(rate);
    if (!(r > 0)) return toast('Введи курс доллара');
    setBusy(true);
    const values = { usd_rate: r, salary_main: main, salary_mid: mid, tracking_start: start, opening_balance: opening };
    await run(() => api('/settings', { method: 'PUT', body: { values, plans } }), 'Настройки сохранены', { close: false });
    setBusy(false);
  };

  // --- доступ ---
  const [access, setAccess] = useState<AccessState | null>(null);
  useEffect(() => {
    api<AccessState>('/access').then(setAccess, (e: Error) => { setAccess({ members: [], invites: [], show_notes: false }); toast(e.message); });
  }, [toast]);

  const toggleNotes = async (show: boolean) => {
    if (!access) return;
    setAccess({ ...access, show_notes: show });
    const ok = await run(async () => setAccess(await api<AccessState>('/access/notes', { method: 'PUT', body: { show } })),
      show ? 'Зрители видят комментарии' : 'Комментарии скрыты от зрителей', { close: false });
    if (!ok) setAccess((a) => (a ? { ...a, show_notes: !show } : a));
  };
  const revoke = (code: string) =>
    run(async () => setAccess(await api<AccessState>('/access/invites/' + encodeURIComponent(code), { method: 'DELETE' })),
      'Ссылка отозвана', { close: false });

  return (
    <>
      <Sec title="Доступ на просмотр" />
      {!access ? <div className="skeleton" style={{ height: 120 }} /> : (
        <>
          <div className="list">
            {access.members.map((m) => (
              <Item key={m.user_id} tile={(m.name || '?').trim().charAt(0).toUpperCase()} tileClass={m.expired ? 'letter alert' : 'letter'}
                title={m.name || 'Без имени'}
                sub={<>{m.expired ? <span className="tag neg">{untilText(m.expires_at)}</span> : untilText(m.expires_at)}{m.username ? ` · @${m.username}` : ''}</>}
                trailing={chevron} onClick={() => openSheet(<Member member={m} onAccess={setAccess} />)} />
            ))}
            {access.invites.map((inv) => (
              <Item key={inv.code} tile={<Icon name="link" />} title={`Приглашение · ${durationLabel(inv.access_days)}`}
                sub={`ссылка до ${ftime(inv.expires_at)}`}
                trailing={<>
                  <button type="button" className="iconbtn" aria-label="Отправить" onClick={() => shareLink(inv.link, SHARE_TEXT, toast)}><Icon name="share" size={18} /></button>
                  <button type="button" className="iconbtn" style={{ color: 'var(--neg)' }} aria-label="Отозвать ссылку" onClick={() => revoke(inv.code)}><Icon name="x" size={18} /></button>
                </>} />
            ))}
            {!access.members.length && !access.invites.length && <div className="empty">Пока финансы видишь только ты</div>}
          </div>
          <Btn onClick={() => openSheet(<Invite onAccess={setAccess} />)}><Icon name="share" size={18} />Пригласить на просмотр</Btn>
          <section className="card" style={{ marginTop: 10 }}>
            <div className="formrow" style={{ padding: 0, minHeight: 0 }}>
              <label>Показывать комментарии<small>«родным», «завтрак» и т. п. — по умолчанию зрители их не видят</small></label>
              <Switch checked={access.show_notes} onChange={toggleNotes} label="Показывать комментарии зрителям" />
            </div>
          </section>
          <Note>Зрители видят дашборд и отчёты в боте, но ничего не могут менять. Срок выбираешь при приглашении
            и меняешь нажатием на человека. Сама ссылка одноразовая и живёт сутки.</Note>
        </>
      )}

      <Sec title="Основное" />
      <section className="card" style={{ paddingTop: 6, paddingBottom: 6 }}>
        <div className="formrow">
          <label htmlFor="set-rate">Курс доллара<small>по которому банк реально списывает</small></label>
          <input id="set-rate" className="num" inputMode="decimal" autoComplete="off" value={rate} onChange={(e) => setRate(e.target.value)} />
        </div>
        <div className="formrow">
          <label htmlFor="set-main">Зарплата в конце месяца</label>
          <MoneyInput id="set-main" value={main} onChange={setMain} />
        </div>
        <div className="formrow">
          <label htmlFor="set-mid">Зарплата 15-го</label>
          <MoneyInput id="set-mid" value={mid} onChange={setMid} />
        </div>
        <div className="formrow">
          <label htmlFor="set-start">Начало учёта</label>
          <input id="set-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        </div>
        <div className="formrow">
          <label htmlFor="set-opening">Остаток на начало учёта<small>сколько было на руках до первой записи — перейдёт в остаток месяца</small></label>
          <MoneyInput id="set-opening" value={opening} onChange={setOpening} />
        </div>
      </section>

      <Sec title="План по категориям" aside="сум в месяц" />
      <section className="card" style={{ paddingTop: 6, paddingBottom: 6 }}>
        {data.categories.map((c) => (
          <div className="formrow" key={c.key}>
            <label htmlFor={`plan-${c.key}`}>
              <button type="button" className="catname" onClick={() => openSheet(<CategoryEdit cat={c} />)}>{c.emoji} {c.name}</button>
            </label>
            <input id={`plan-${c.key}`} className="num" inputMode="numeric" autoComplete="off"
              value={plans[c.key] ? fmt(plans[c.key]) : ''} placeholder="0"
              onChange={(e) => setPlans({ ...plans, [c.key]: digits(e.target.value) })} />
          </div>
        ))}
      </section>
      <div className="btnrow">
        <Btn kind="quiet" onClick={() => openSheet(<CategoryEdit />)}><Icon name="plus" size={18} />Категория</Btn>
      </div>
      <Btn onClick={save} disabled={busy}>Сохранить настройки</Btn>
      <Note>Название, эмодзи и слова для бота — нажатием на категорию. Выгрузка всех трат в Excel — команда /export в боте.</Note>

      <Sec title="Цели" aside={<LinkBtn onClick={() => openSheet(<GoalEdit />)}>Новая цель</LinkBtn>} />
      <div className="list">
        {data.goals.map((g) => (
          <Item key={g.key} tile={g.emoji} title={g.name}
            sub={`${g.kind === 'debts' ? 'долги по графику' : 'накопление'}${g.deadline ? ' · до ' + fdate(g.deadline) : ''}`}
            amount={fmt(g.target)} trailing={chevron} onClick={() => openSheet(<GoalEdit goal={g} />)} />
        ))}
        {!data.goals.length && <div className="empty">Целей пока нет</div>}
      </div>
    </>
  );
}
