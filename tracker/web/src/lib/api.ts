import { tg } from './tg.ts';

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

// Все запросы к /api с подписью Telegram (initData). Ошибка — ApiError с текстом от сервера.
export async function api<T = unknown>(path: string, { method = 'GET', body }: { method?: Method; body?: unknown } = {}): Promise<T> {
  const res = await fetch('/api' + path, {
    method,
    headers: { 'Content-Type': 'application/json', Authorization: 'tma ' + (tg?.initData ?? '') },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = 'Ошибка ' + res.status;
    try {
      const j = await res.json();
      if (typeof j.detail === 'string') msg = j.detail;
    } catch { /* не JSON */ }
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}
