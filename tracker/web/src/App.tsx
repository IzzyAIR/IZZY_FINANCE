import { useCallback, useEffect, useRef, useState, type ComponentType, type PointerEvent, type ReactNode } from 'react';
import { AppCtx, type AppApi, type ScreenProps, type Tab, type TabOpts } from './lib/ctx.ts';
import { api, ApiError } from './lib/api.ts';
import { haptic, setBackButton } from './lib/tg.ts';
import { fdate, fmt, untilText, WD_FULL, pd } from './lib/format.ts';
import type { Dashboard } from './lib/types.ts';
import Icon, { type IconName } from './components/Icon.tsx';
import Overview from './screens/Overview.tsx';
import Money from './screens/Money.tsx';
import Payments from './screens/Payments.tsx';
import More from './screens/More.tsx';
import AddExpense from './sheets/AddExpense.tsx';

const SCREENS: Record<Tab, ComponentType<ScreenProps>> = { overview: Overview, money: Money, payments: Payments, more: More };
type TabDef = [Tab, IconName, string];
const TABS: TabDef[] = [['overview', 'home', 'Обзор'], ['money', 'flow', 'Деньги'], ['payments', 'cal', 'Платежи'], ['more', 'settings', 'Ещё']];

export default function App() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [tab, setTab] = useState<Tab>('overview');
  const [tabOpts, setTabOpts] = useState<TabOpts>({});
  const [sheet, setSheet] = useState<ReactNode>(null);
  const [toastText, setToastText] = useState('');
  const toastTimer = useRef<number>(0);

  const reload = useCallback(async () => {
    try {
      setData(await api<Dashboard>('/dashboard'));
      setError(null);
    } catch (e) {
      setError(e as Error);
    }
  }, []);

  useEffect(() => { reload(); }, [reload]);
  useEffect(() => {
    const onVisible = () => { if (!document.hidden && !sheet) reload(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [reload, sheet]);

  const toast = useCallback((text: string) => {
    setToastText(text);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToastText(''), 2200);
  }, []);

  const closeSheet = useCallback(() => {
    setSheet(null);
    (document.activeElement as HTMLElement | null)?.blur();
  }, []);
  const openSheet = useCallback((node: ReactNode) => { haptic(); setSheet(node); }, []);

  const run = useCallback<AppApi['run']>(async (fn, okText, { close = true } = {}) => {
    try {
      await fn();
      haptic('ok');
      if (okText) toast(okText);
      if (close) closeSheet();
      await reload();
      return true;
    } catch (e) {
      haptic('err');
      toast((e as Error).message);
      return false;
    }
  }, [toast, closeSheet, reload]);

  const go = useCallback((next: Tab, opts: TabOpts = {}) => {
    haptic();
    setTabOpts(opts);
    setTab(next);
    window.scrollTo(0, 0);
  }, []);

  useEffect(() => (sheet ? setBackButton(closeSheet) : undefined), [sheet, closeSheet]);

  if (!data) {
    if (error) {
      const locked = error instanceof ApiError && (error.status === 401 || error.status === 403);
      return (
        <div className="state">
          <span className="tile"><Icon name={locked ? 'lock' : 'doc'} /></span>
          <h3>{locked ? 'Нет доступа' : 'Не загрузилось'}</h3>
          <p>{error.message}</p>
          {!locked && <button type="button" className="btn quiet" style={{ maxWidth: 220, margin: '20px auto 0' }} onClick={reload}>Повторить</button>}
        </div>
      );
    }
    return (
      <div className="wrap" style={{ paddingTop: 60 }}>
        <div className="skeleton" style={{ height: 180 }} /><div className="skeleton" style={{ height: 120 }} />
      </div>
    );
  }

  const canEdit = !data.me || data.me.role === 'owner';
  const current: Tab = !canEdit && tab === 'more' ? 'overview' : tab;
  const Screen = SCREENS[current];
  const ctx: AppApi = { data, canEdit, reload, go, openSheet, closeSheet, toast, run };
  const day = pd(data.today);
  const exp = data.me?.expires_at ?? null;

  return (
    <AppCtx.Provider value={ctx}>
      <div className="wrap">
        <header className="top">
          {/* у зрителя справа плашка со сроком — день недели убираем, чтобы строка не обрезалась */}
          <div className="date"><b>{canEdit ? WD_FULL[day.getDay()] + ', ' : ''}{fdate(data.today)}</b> · $1 = {fmt(data.rate)}</div>
          {!canEdit && (
            <span className="badge" title={`Доступ ${untilText(exp)}`}><Icon name="eye" size={16} />Просмотр{exp ? ` · ${untilText(exp)}` : ''}</span>
          )}
        </header>
        <main className="enter" key={current}>
          <Screen opts={tabOpts} />
        </main>
      </div>

      <nav className="nav" aria-label="Разделы">
        <div className="in" role="tablist">
          {TABS.slice(0, 2).map((t) => <TabBtn key={t[0]} t={t} on={current === t[0]} go={go} />)}
          {canEdit && (
            <div className="addwrap">
              <button type="button" className="add" aria-label="Записать трату" onClick={() => openSheet(<AddExpense />)}>
                <Icon name="plus" size={26} stroke={2.2} />
              </button>
            </div>
          )}
          {TABS.slice(2).filter((t) => canEdit || t[0] !== 'more').map((t) => <TabBtn key={t[0]} t={t} on={current === t[0]} go={go} />)}
        </div>
      </nav>

      <div className={`backdrop ${sheet ? 'on' : ''}`} onClick={closeSheet} />
      <SheetHost open={!!sheet} onClose={closeSheet}>{sheet}</SheetHost>
      <div className={`toast ${toastText ? 'on' : ''}`} role="status">{toastText}</div>
    </AppCtx.Provider>
  );
}

function TabBtn({ t: [key, icon, label], on, go }: { t: TabDef; on: boolean; go: (t: Tab) => void }) {
  return (
    <button type="button" className={`tab ${on ? 'on' : ''}`} role="tab" aria-selected={on}
      onClick={() => (on ? window.scrollTo({ top: 0, behavior: 'smooth' }) : go(key))}>
      <Icon name={icon} /><span>{label}</span>
    </button>
  );
}

// Шторка снизу: смахивается вниз за полоску; содержимое держится до конца анимации закрытия.
function SheetHost({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y0: number; dy: number; t0: number } | null>(null);
  const [shown, setShown] = useState<ReactNode>(children);
  useEffect(() => {
    if (children) {
      setShown(children);
      return undefined;
    }
    const t = window.setTimeout(() => setShown(null), 280);
    return () => window.clearTimeout(t);
  }, [children]);
  useEffect(() => { if (open && ref.current) ref.current.scrollTop = 0; }, [open]);

  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (!(e.target as HTMLElement).closest('.grab') || !ref.current) return;
    drag.current = { y0: e.clientY, dy: 0, t0: performance.now() };
    ref.current.classList.add('dragging');
    ref.current.setPointerCapture(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || !ref.current) return;
    const raw = e.clientY - d.y0;
    d.dy = raw > 0 ? raw : raw / 6;
    ref.current.style.transform = `translateY(${d.dy}px)`;
  };
  const up = () => {
    const d = drag.current;
    if (!d || !ref.current) return;
    drag.current = null;
    const v = d.dy / Math.max(1, performance.now() - d.t0);
    ref.current.classList.remove('dragging');
    ref.current.style.transform = '';
    if (d.dy > 110 || v > 0.55) onClose();
  };

  return (
    <div ref={ref} className={`sheet ${open ? 'on' : ''}`} role="dialog" aria-modal="true"
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <div className="grab" aria-hidden="true" />
      {shown}
    </div>
  );
}
