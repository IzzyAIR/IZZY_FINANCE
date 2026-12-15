// Общее состояние приложения: данные дашборда, роль, шторка, тост, переходы между вкладками.
import { createContext, useContext, type ReactNode } from 'react';
import type { Dashboard } from './types.ts';

export type Tab = 'overview' | 'money' | 'payments' | 'more';
export type TabOpts = Record<string, string | number | undefined>;

export interface AppApi {
  data: Dashboard;
  /** владелец; зритель только смотрит */
  canEdit: boolean;
  /** перечитать дашборд */
  reload: () => Promise<void>;
  /** перейти на вкладку; opts приходят экрану в props.opts */
  go: (tab: Tab, opts?: TabOpts) => void;
  openSheet: (node: ReactNode) => void;
  closeSheet: () => void;
  toast: (text: string) => void;
  /** выполнить изменение: вибро, тост okText, закрыть шторку (по умолчанию), перечитать дашборд; ошибку — тостом */
  run: (fn: () => Promise<unknown>, okText?: string, opts?: { close?: boolean }) => Promise<boolean>;
}

export interface ScreenProps { opts: TabOpts }

export const AppCtx = createContext<AppApi | null>(null);

export function useApp(): AppApi {
  const ctx = useContext(AppCtx);
  if (!ctx) throw new Error('useApp вне AppCtx');
  return ctx;
}
