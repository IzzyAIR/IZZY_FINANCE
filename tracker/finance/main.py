"""Точка входа: веб-сервер Mini App + Telegram-бот (long polling) + напоминания в одном процессе."""
from __future__ import annotations

import asyncio
import logging

import uvicorn

from .config import settings
from .db import init_db
from .web import app

log = logging.getLogger("finance")


async def run() -> None:
    init_db()
    server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port, log_level="info",
                                           proxy_headers=True, forwarded_allow_ips="127.0.0.1"))
    tasks = [asyncio.create_task(server.serve(), name="web")]
    if settings.bot_token:
        from .bot import build, reminders, setup_bot

        bot, dp = build()
        try:
            await setup_bot(bot)
        except Exception:
            log.exception("setup_bot failed (продолжаю без меню)")
        tasks.append(asyncio.create_task(dp.start_polling(bot, handle_signals=False), name="bot"))
        tasks.append(asyncio.create_task(reminders(bot), name="reminders"))
    else:
        log.warning("BOT_TOKEN не задан — запущен только веб-сервер")
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        if task.exception():
            raise task.exception()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
