import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Сборка кладётся в finance/static — её раздаёт FastAPI (web.py), на сервер уходит уже собранной.
// npm run dev: страница на :5173, запросы /api — на локальный бэкенд (DEV_NO_AUTH=1, порт 8090).
export default defineConfig({
  plugins: [react()],
  build: { outDir: '../finance/static', emptyOutDir: true },
  server: { proxy: { '/api': 'http://127.0.0.1:8090' } },
});
