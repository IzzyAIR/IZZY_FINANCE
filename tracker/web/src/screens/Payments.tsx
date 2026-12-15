// «Платежи»: сколько осталось оплатить по графику и платежи по месяцам (месяц — с 30-го по 30-е).
import { useApp, type ScreenProps } from '../lib/ctx.ts';
import { finMonthKey, fmt, MONTHS_N, plural, short } from '../lib/format.ts';
import type { Obligation } from '../lib/types.ts';
import { Btn, Sec } from '../components/ui.tsx';
import ObItem from '../components/ObItem.tsx';
import AddObligation from '../sheets/AddObligation.tsx';

export default function Payments(_props: ScreenProps) {
  const { data, canEdit, openSheet } = useApp();
  const obs = data.obligations;
  const groups = new Map<string, Obligation[]>();
  obs.forEach((o) => { const k = finMonthKey(o.due_on); groups.set(k, [...(groups.get(k) ?? []), o]); });
  const open = obs.filter((o) => !o.done_on && o.direction === 'out');
  const openSum = open.reduce((s, o) => s + o.uzs, 0);
  const overdue = open.filter((o) => o.overdue).length;

  return (
    <>
      <section className="hero">
        <div className="eyebrow">Осталось оплатить по графику · {open.length} {plural(open.length, 'платёж', 'платежа', 'платежей')}</div>
        <span className="hero-num num">{fmt(openSum)}<span className="unit">сум</span></span>
        <p className="hero-sub">
          {overdue > 0 && <><span className="tag neg">просрочено: {overdue}</span> </>}
          Доллары — по курсу {fmt(data.rate)}; точную сумму списания вводишь при отметке.
        </p>
      </section>
      {[...groups.keys()].sort().map((k) => {
        const items = groups.get(k) ?? [];
        const [y, mo] = k.split('-').map(Number);
        const sum = items.filter((o) => o.direction === 'out').reduce((s, o) => s + ((o.done_on ? o.done_uzs : o.uzs) ?? 0), 0);
        return (
          <section key={k}>
            <Sec title={`${MONTHS_N[mo - 1]} ${y}`} aside={short(sum)} />
            <div className="list">{items.map((o) => <ObItem key={o.id} o={o} />)}</div>
          </section>
        );
      })}
      {canEdit && <Btn kind="quiet" onClick={() => openSheet(<AddObligation />)}>Добавить платёж</Btn>}
    </>
  );
}
