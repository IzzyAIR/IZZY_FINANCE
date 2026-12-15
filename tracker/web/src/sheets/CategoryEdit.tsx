import { useState } from 'react';
import { useApp } from '../lib/ctx.ts';
import { api } from '../lib/api.ts';
import { confirmAsk } from '../lib/tg.ts';
import type { Category } from '../lib/types.ts';
import { Btn, Field, MoneyInput, Switch } from '../components/ui.tsx';

/** Шторка категории: правка (cat задана) или создание (cat не задана). */
export default function CategoryEdit({ cat }: { cat?: Category }) {
  const { run, toast } = useApp();
  const [name, setName] = useState(cat?.name ?? '');
  const [emoji, setEmoji] = useState(cat?.emoji ?? '');
  const [plan, setPlan] = useState(cat?.plan ?? 0);
  const [aliases, setAliases] = useState(cat?.aliases ?? '');
  const [monthly, setMonthly] = useState(cat?.monthly ?? false);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!name.trim()) return toast('Введи название');
    setBusy(true);
    const body = { name: name.trim(), emoji: emoji.trim(), plan, aliases: aliases.trim(), monthly };
    const ok = await run(
      () => api(cat ? '/categories/' + encodeURIComponent(cat.key) : '/categories', { method: cat ? 'PUT' : 'POST', body }),
      cat ? 'Категория сохранена' : 'Категория добавлена');
    if (!ok) setBusy(false);
  };
  const archive = async () => {
    if (!cat) return;
    const q = `Убрать «${cat.name}» в архив? Траты останутся в истории, а из выбора и плана категория пропадёт.`;
    if (!(await confirmAsk(q))) return;
    await run(() => api('/categories/' + encodeURIComponent(cat.key), { method: 'DELETE' }), 'Категория в архиве');
  };

  return (
    <>
      <h3>{cat ? 'Категория' : 'Новая категория'}</h3>
      <Field label="Название"><input maxLength={40} value={name} onChange={(e) => setName(e.target.value)} autoFocus={!cat} /></Field>
      <Field label="Эмодзи"><input maxLength={8} placeholder="например, 🚕" value={emoji} onChange={(e) => setEmoji(e.target.value)} /></Field>
      <Field label="План в месяц, сум"><MoneyInput value={plan} onChange={setPlan} /></Field>
      <div className="formrow" style={{ padding: 0, minHeight: 0 }}>
        <label>Раз в месяц<small>переводы, коммуналка, подписки — прогноз берёт план, а не темп трат</small></label>
        <Switch checked={monthly} onChange={setMonthly} label="Трата раз в месяц" />
      </div>
      <Field label="Слова для бота">
        <input maxLength={200} placeholder="такси, яндекс" value={aliases} onChange={(e) => setAliases(e.target.value)} />
      </Field>
      <p className="lead">Основы слов через запятую: бот узнаёт категорию по началу слова в сообщении, например «такси, яндекс».</p>
      <div className="btns">
        <Btn onClick={save} disabled={busy}>{cat ? 'Сохранить' : 'Добавить'}</Btn>
        {cat && <Btn kind="danger" onClick={archive}>Убрать в архив</Btn>}
      </div>
    </>
  );
}
