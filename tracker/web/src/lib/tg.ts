// Telegram WebApp: тема, безопасные зоны, вибро-отклик, подтверждение, кнопка «Назад».
type Inset = Partial<Record<'top' | 'bottom' | 'left' | 'right', number>>;

interface TelegramWebApp {
  initData: string;
  colorScheme?: 'light' | 'dark';
  platform: string;
  safeAreaInset?: Inset;
  contentSafeAreaInset?: Inset;
  ready(): void;
  expand(): void;
  disableVerticalSwipes?(): void;
  setHeaderColor(color: string): void;
  setBackgroundColor(color: string): void;
  setBottomBarColor?(color: string): void;
  onEvent(event: string, cb: () => void): void;
  showConfirm(text: string, cb: (ok: boolean) => void): void;
  openTelegramLink(url: string): void;
  HapticFeedback?: { notificationOccurred(t: 'success' | 'error' | 'warning'): void; selectionChanged(): void };
  BackButton?: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void };
}

declare global {
  interface Window { Telegram?: { WebApp?: TelegramWebApp } }
}

// Скрипт Telegram создаёт WebApp и в обычном браузере; настоящий запуск из Telegram — когда есть initData.
const webApp = window.Telegram?.WebApp;
export const tg: TelegramWebApp | null = webApp && webApp.initData ? webApp : null;

const BG = { light: '#f3f1ec', dark: '#121310' } as const;

export function applyTheme(): void {
  const dark = tg?.colorScheme ? tg.colorScheme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  const scheme = dark ? 'dark' : 'light';
  document.documentElement.dataset.theme = scheme;
  if (!tg) return;
  try { tg.setHeaderColor(BG[scheme]); tg.setBackgroundColor(BG[scheme]); } catch { /* старый клиент */ }
  try { tg.setBottomBarColor?.(BG[scheme]); } catch { /* старый клиент */ }
}

function applyInsets(): void {
  if (!tg) return;
  const st = document.documentElement.style;
  const set = (prefix: string, inset?: Inset) => (['top', 'bottom', 'left', 'right'] as const).forEach((side) => {
    const v = inset?.[side];
    if (typeof v === 'number') st.setProperty(`--tg-${prefix}-inset-${side}`, v + 'px');
  });
  set('safe-area', tg.safeAreaInset);
  set('content-safe-area', tg.contentSafeAreaInset);
}

export function initTelegram(): void {
  applyTheme();
  if (!tg) {
    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyTheme);
    return;
  }
  tg.ready();
  tg.expand();
  try { tg.disableVerticalSwipes?.(); } catch { /* старый клиент */ }
  applyInsets();
  for (const ev of ['safeAreaChanged', 'contentSafeAreaChanged', 'fullscreenChanged', 'viewportChanged']) {
    try { tg.onEvent(ev, applyInsets); } catch { /* старый клиент */ }
  }
  try { tg.onEvent('themeChanged', applyTheme); } catch { /* старый клиент */ }
}

export function haptic(kind?: 'ok' | 'err'): void {
  try {
    const h = tg?.HapticFeedback;
    if (!h) return;
    if (kind === 'ok') h.notificationOccurred('success');
    else if (kind === 'err') h.notificationOccurred('error');
    else h.selectionChanged();
  } catch { /* без вибро */ }
}

export function confirmAsk(text: string): Promise<boolean> {
  return new Promise((resolve) => {
    if (tg && tg.platform !== 'unknown') tg.showConfirm(text, resolve);
    else resolve(window.confirm(text));
  });
}

/** Показать системную кнопку «Назад»; вернуть функцию, которая её уберёт. */
export function setBackButton(onBack: () => void): () => void {
  const bb = tg?.BackButton;
  if (!bb) return () => {};
  bb.show();
  bb.onClick(onBack);
  return () => { bb.offClick(onBack); bb.hide(); };
}

export function shareLink(link: string, text: string, toast: (t: string) => void): void {
  if (tg && tg.platform !== 'unknown') {
    tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(text)}`);
  } else if (navigator.clipboard) {
    navigator.clipboard.writeText(link).then(() => toast('Ссылка скопирована'), () => toast(link));
  } else {
    toast(link);
  }
}
