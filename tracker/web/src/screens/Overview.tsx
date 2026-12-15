// «Обзор»: сколько останется к концу месяца, траты месяца, платежи, цели, категории.
import { useApp, type ScreenProps } from '../lib/ctx.ts';
import { fdate, fmt, pct, short } from '../lib/format.ts';
import { Bar, LinkBtn, Sec } from '../components/ui.tsx';
import { BalanceCard } from '../components/Month.tsx';
import ObItem from '../components/ObItem.tsx';
import Salary from '../sheets/Salary.tsx';
import GoalMove from '../sheets/GoalMove.tsx';

export default function Overview(_props: ScreenProps) {
  const { data: d, canEdit, go, openSheet } = useApp();
  const m = d.month, t = d.tracking;
  const used = pct(m.spent, m.plan), pace = (m.day / m.days) * 100;
  const barCls = m.spent > m.plan ? 'over' : used > pace + 10 ? 'near' : '';
  const forecastOver = !!m.forecast && m.forecast > m.plan;

  const upcoming = d.obligations.filter((o) => !o.done_on).slice(0, 4);
  const cats = m.categories.filter((c) => c.plan || c.spent)
    .sort((a, b) => pct(b.spent, b.plan || 1) - pct(a.spent, a.plan || 1));

  // выплата месяца, которая уже должна была прийти, но не отмечена
  const missed = d.paydays.find((x) => !x.received && x.payday <= d.today);

  return (
    <>
      <Sec title={m.label} aside={<LinkBtn onClick={() => go('money', { month: m.key })}>По категориям</LinkBtn>} />
      <BalanceCard b={d.balance} />
      {missed && canEdit && (
        <div className="prompt">
          <p>{Number(missed.payday.slice(8)) === 15 ? 'Аванс' : 'Зарплата'} за {fdate(missed.payday)} уже пришла?</p>
          <button type="button" className="mini" onClick={() => openSheet(<Salary payday={missed.payday} expected={missed.expected} />)}>Отметить</button>
        </div>
      )}

      <Sec title="Траты за месяц" aside={`день ${m.day} из ${m.days}`} />
      <section className="card">
        <div className="row" style={{ alignItems: 'baseline' }}>
          <span className="lg num">{fmt(m.spent)}<span className="unit">сум</span></span>
          <span className={`small ${m.spent > m.plan ? 'neg' : 'muted'}`}>{used}% из {short(m.plan)}</span>
        </div>
        <Bar value={m.spent} max={m.plan} tone={barCls} mark={pace} />
        <div className="trio">
          <div><b className="num">{short(d.today_spent)}</b><span>сегодня</span></div>
          <div><b className={`num ${forecastOver ? 'neg' : ''}`}>{m.forecast ? short(m.forecast) : '—'}</b><span>прогноз</span></div>
          <div><b className="num">{t.days_logged}/{t.days_total}</b><span>дней учёта</span></div>
        </div>
      </section>

      <Sec title="Ближайшие платежи" aside={<LinkBtn onClick={() => go('payments')}>Все</LinkBtn>} />
      <div className="list">
        {upcoming.length ? upcoming.map((o) => <ObItem key={o.id} o={o} />) : <div className="empty">Все платежи по графику закрыты</div>}
      </div>

      {d.goals.length > 0 && (
        <>
          <Sec title="Цели" />
          <section className="card">
            {d.goals.map((g) => {
              const gp = pct(g.current, g.target), left = Math.max(0, g.target - g.current);
              return (
                <div className="meter goalrow" key={g.key}>
                  <div className="row">
                    <span className="name">{g.emoji} {g.name}</span>
                    {canEdit && g.kind === 'save' && <LinkBtn onClick={() => openSheet(<GoalMove goal={g} />)}>Отложить</LinkBtn>}
                  </div>
                  <div className="row">
                    <span className="num"><b>{fmt(g.current)}</b> <span className="faint">из {fmt(g.target)}</span></span>
                    <span className="small muted num">{gp}%</span>
                  </div>
                  <Bar thin value={g.current} max={g.target} />
                  <div className="hint">
                    {left ? 'осталось ' + fmt(left) : 'готово'}{g.deadline ? ' · до ' + fdate(g.deadline) : ''}{g.hint ? ' · ' + g.hint : ''}
                  </div>
                </div>
              );
            })}
          </section>
        </>
      )}

      <Sec title="Категории" aside="черта — темп месяца" />
      <section className="card">
        {cats.map((c) => {
          const cp = pct(c.spent, c.plan);
          const cls = c.plan && c.spent > c.plan ? 'over' : cp > pace + 15 ? 'near' : '';
          return (
            <div className="meter" key={c.key}>
              <div className="row">
                <span className="name">{c.emoji} {c.name}</span>
                <span className="num small"><b>{short(c.spent)}</b> <span className="faint">/ {short(c.plan)}</span></span>
              </div>
              <Bar thin value={c.spent} max={c.plan} tone={cls} mark={pace} />
            </div>
          );
        })}
      </section>
    </>
  );
}
