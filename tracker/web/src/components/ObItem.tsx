// Строка платежа по графику — на «Обзоре» и в «Платежах»; у владельца по нажатию — отметка.
import { useApp } from '../lib/ctx.ts';
import { fmt } from '../lib/format.ts';
import type { Obligation } from '../lib/types.ts';
import { DueTag, Item, dueText, obIcon } from './ui.tsx';
import Icon from './Icon.tsx';
import ObligationSheet from '../sheets/Obligation.tsx';

export default function ObItem({ o }: { o: Obligation }) {
  const { data, canEdit, openSheet } = useApp();
  const isIn = o.direction === 'in';
  return (
    <Item tile={<Icon name={obIcon(o)} />} tileClass={o.overdue ? 'alert' : isIn ? 'in' : ''}
      title={o.title} sub={<>{dueText(o)} <DueTag ob={o} today={data.today} /></>}
      amount={(isIn ? '+' : '') + fmt(o.done_on ? o.done_uzs : o.uzs)} amountClass={isIn && !o.done_on ? 'pos' : ''}
      amountSub={o.currency === 'USD' ? `$${fmt(o.amount)}` : undefined} done={!!o.done_on}
      onClick={canEdit ? () => openSheet(<ObligationSheet ob={o} />) : undefined} />
  );
}
