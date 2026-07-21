"""
main.py — точка входа.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import threading
import time
from pathlib import Path

from FunPayAPI import Account
from FunPayAPI.common import exceptions as fp_exceptions
import requests as _requests_lib

import config
from account_holder import AccountHolder
from lots_manager import LotsManager
from order_watcher import OrderWatcher
from stars_provider import get_provider

# ===== НАСТРОЙКА ЛОГИРОВАНИЯ =====
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Отключаем шумные библиотеки
for lib in ("httpx", "httpcore", "urllib3"):
    logging.getLogger(lib).setLevel(logging.WARNING)

# Полностью отключаем спам FunPayAPI.runner
logging.getLogger("FunPayAPI.runner").setLevel(logging.CRITICAL)
logging.getLogger("FunPayAPI.account").setLevel(logging.ERROR)
# ==================================

LOT_IDS_FILE = Path(__file__).parent / "lot_ids.json"

# ===== ПАТЧ ДЛЯ GOLDEN_SEAL =====
_golden_seal_holder = {"value": None}

def patch_requests_for_golden_seal() -> None:
    original_post = _requests_lib.post
    original_get = _requests_lib.get

    def _inject_golden_seal(kwargs: dict) -> dict:
        if not _golden_seal_holder["value"]:
            return kwargs
        headers = dict(kwargs.get("headers") or {})
        cookie_key = next((k for k in headers if k.lower() == "cookie"), None)
        existing = headers.get(cookie_key, "") if cookie_key else ""
        if "golden_seal=" not in existing:
            sep = "; " if existing else ""
            headers[cookie_key or "Cookie"] = f"{existing}{sep}golden_seal={_golden_seal_holder['value']}"
            kwargs["headers"] = headers
        return kwargs

    def _capture_golden_seal(response: _requests_lib.Response) -> _requests_lib.Response:
        seal = response.cookies.get("golden_seal")
        if seal and seal != _golden_seal_holder["value"]:
            _golden_seal_holder["value"] = seal
            logger.debug("golden_seal обновлён")
        return response

    def patched_post(url, *args, **kwargs):
        if "funpay.com" in url:
            kwargs = _inject_golden_seal(kwargs)
        return _capture_golden_seal(original_post(url, *args, **kwargs))

    def patched_get(url, *args, **kwargs):
        if "funpay.com" in url:
            kwargs = _inject_golden_seal(kwargs)
        return _capture_golden_seal(original_get(url, *args, **kwargs))

    _requests_lib.post = patched_post
    _requests_lib.get = patched_get
    logger.info("✅ golden_seal патч применён")
# ==================================

def load_lot_ids() -> dict[int, int]:
    if not LOT_IDS_FILE.exists():
        logger.warning("Файл %s не найден", LOT_IDS_FILE)
        return {}
    with open(LOT_IDS_FILE, encoding="utf-8") as f:
        raw = json.load(f)
    return {int(k): int(v) for k, v in raw.items()}

def update_prices(account: Account) -> None:
    lot_ids = load_lot_ids()
    if not lot_ids:
        return
    manager = LotsManager(account)
    prices_by_size: dict[int, float] = {}
    if not prices_by_size:
        logger.warning("prices_by_size пуст — пропускаю обновление цен")
        return
    lot_id_to_price = {
        lot_ids[size]: price
        for size, price in prices_by_size.items()
        if size in lot_ids
    }
    for r in manager.update_many(lot_id_to_price):
        status = "OK" if r.success else f"ОШИБКА: {r.note}"
        logger.info("Лот %s -> %.2f ₽ [%s]", r.lot_id, r.new_price, status)

def run_watcher_with_reconnect(
    provider,
    requests_delay: int,
    notifier=None,
    account_holder: AccountHolder | None = None,
    initial_account: Account | None = None
) -> None:
    backoff = 10
    max_backoff = 300
    already_notified_down = False
    pending_initial_account = initial_account

    while True:
        try:
            if pending_initial_account is not None:
                account = pending_initial_account
                pending_initial_account = None
            else:
                account = Account(config.FUNPAY_GOLDEN_KEY).get()
                logger.info("Авторизован как %s", account.username)

            already_notified_down = False
            if account_holder is not None:
                account_holder.set(account)

            watcher = OrderWatcher(
                account,
                provider,
                requests_delay=requests_delay,
                notifier=notifier,
                max_concurrent=3
            )
            logger.info("🔊 Слушаю новые заказы...")
            watcher.run_forever()

            logger.warning("run_forever() завершился — переподключаюсь.")
            backoff = 10

        except fp_exceptions.UnauthorizedError:
            logger.error("golden_key невалиден. Обнови в .env")
            if notifier and not already_notified_down:
                notifier.notify_error("golden_key невалиден — обнови в .env")
                already_notified_down = True
        except Exception as e:
            logger.exception("Слушатель упал, переподключаюсь через %ss", backoff)
            if notifier and not already_notified_down:
                notifier.notify_error(f"Слушатель упал: {e}, пауза {backoff}с")
                already_notified_down = True

        time.sleep(backoff)
        backoff = min(backoff * 1.5, max_backoff)

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update-prices", action="store_true")
    args = parser.parse_args()

    if not config.FUNPAY_GOLDEN_KEY:
        logger.error("FUNPAY_GOLDEN_KEY не задан в .env")
        sys.exit(1)

    patch_requests_for_golden_seal()

    if not config.FRAGMENT_API_JWT:
        logger.warning("⚠️ FRAGMENT_API_JWT не задан — бот будет работать в ручном режиме")

    account = Account(config.FUNPAY_GOLDEN_KEY).get()
    logger.info("✅ Авторизован на FunPay как %s", account.username)
    account_holder = AccountHolder(account)

    if args.update_prices:
        update_prices(account)

    provider = get_provider(config)
    lot_ids = load_lot_ids()

    if not config.TELEGRAM_BOT_TOKEN:
        logger.warning("TELEGRAM_BOT_TOKEN не задан — только консоль")
        run_watcher_with_reconnect(
            provider,
            config.FUNPAY_RUNNER_DELAY,
            account_holder=account_holder,
            initial_account=account
        )
        return

    from telegram_bot import AdminBot
    admin_bot = AdminBot(account_holder=account_holder, lot_ids=lot_ids, provider=provider)

    watcher_thread = threading.Thread(
        target=run_watcher_with_reconnect,
        args=(provider, config.FUNPAY_RUNNER_DELAY, admin_bot, account_holder, account),
        daemon=True,
        name="funpay-watcher"
    )
    watcher_thread.start()
    logger.info("🔊 FunPay-слушатель запущен в фоновом потоке")

    logger.info("🤖 Запуск Telegram бота...")
    try:
        asyncio.run(admin_bot.run())
    except KeyboardInterrupt:
        logger.info("👋 Остановка по Ctrl+C")

if __name__ == "__main__":
    main()