import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import { fdate, fmt, METHODS } from '../lib/format.ts';
import type { Expense } from '../lib/types.ts';
import { Btn, Chips, Field } from '../components/ui.tsx';

/** Трата: смена категории и удаление. Сумма, дата и комментарий — только для просмотра. */
export default function ExpenseEdit({ expense: e }: { expense: Expense }) {
  const { data, run } = useApp();

  const setCat = (category: string | null) => {
    if (!category || category === e.category) return;
    void run(() => api('/expenses/' + e.id, { method: 'PATCH', body: { category } }), 'Категория изменена');
  };
  const remove = async () => {
    if (!(await confirmAsk('Удалить запись?'))) return;
    await run(() => api('/expenses/' + e.id, { method: 'DELETE' }), 'Удалено');
  };

  return (
    <>
      <h3>{e.emoji} {e.category_name}</h3>
      <div className="lg">−{fmt(e.amount)}<span className="unit">сум</span></div>
      <p className="lead">
        {fdate(e.spent_on, true)} · {METHODS[e.method] ?? e.method}{e.note ? ` · ${e.note}` : ''}
      </p>
      <Field label="Сменить категорию">
        <Chips<string | null> value={e.category} onChange={setCat}
          options={data.categories.map((c) => ({ value: c.key, label: `${c.emoji} ${c.name}` }))} />
      </Field>
      <Btn kind="danger" onClick={remove}>Удалить запись</Btn>
    </>
  );
}
