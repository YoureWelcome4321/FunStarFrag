"""
order_watcher.py — исправленная версия.
"""

import asyncio
import logging
import re
from typing import Optional
from FunPayAPI import Account, Runner, enums
from stars_provider import StarsProvider, DeliveryResult

logger = logging.getLogger(__name__)

STARS_PATTERN = re.compile(r"(\d[\d\s]*)\s*зв[её]зд", re.IGNORECASE)
TELEGRAM_USERNAME_PATTERN = re.compile(
    r"По\s+username\s*,\s*@?([A-Za-z0-9_]+)", re.IGNORECASE
)

def extract_quantity(description: str) -> int | None:
    match = STARS_PATTERN.search(description)
    return int(match.group(1).replace(" ", "").replace("\xa0", "")) if match else None

def extract_telegram_username(description: str) -> str | None:
    match = TELEGRAM_USERNAME_PATTERN.search(description)
    return match.group(1).lstrip("@") if match else None

class OrderWatcher:
    def __init__(
        self,
        account: Account,
        provider: StarsProvider,
        requests_delay: int = 6,
        notifier: Optional["object"] = None,
        max_concurrent: int = 3
    ):
        self.account = account
        self.provider = provider
        self.requests_delay = requests_delay
        self.runner = Runner(account)
        self.notifier = notifier
        self.max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._loop = None
        self._chat_cache = {}
        self._chat_cache_lock = asyncio.Lock()

    async def _send_message_safe(self, chat_id: int, message: str, max_retries: int = 2) -> bool:
        """
        Отправляет сообщение через библиотечный метод с обработкой ошибок.
        """
        for attempt in range(max_retries):
            try:
                # Используем библиотечный метод send_message
                await asyncio.to_thread(
                    self.account.send_message,
                    chat_id,
                    message
                )
                logger.debug(f"✅ Сообщение в чат {chat_id} отправлено")
                return True
            except AttributeError as e:
                # Ошибка парсинга HTML — игнорируем, сообщение всё равно отправлено
                if "'NoneType' object has no attribute 'text'" in str(e):
                    logger.debug(f"✅ Сообщение в чат {chat_id} отправлено (несмотря на ошибку парсинга)")
                    return True
                logger.warning(f"⚠️ Ошибка отправки (попытка {attempt+1}): {e}")
            except Exception as e:
                logger.warning(f"⚠️ Ошибка отправки (попытка {attempt+1}): {e}")
            
            if attempt < max_retries - 1:
                await asyncio.sleep(1)
        
        logger.error(f"❌ Не удалось отправить сообщение после {max_retries} попыток")
        return False

    async def _safe_get_chat(self, username: str, max_retries: int = 2):
        """Получение чата с кешированием."""
        async with self._chat_cache_lock:
            if username in self._chat_cache:
                return self._chat_cache[username]
        
        for attempt in range(max_retries):
            try:
                chat = await asyncio.to_thread(self.account.get_chat_by_name, username, True)
                if chat:
                    async with self._chat_cache_lock:
                        self._chat_cache[username] = chat
                    return chat
            except Exception as e:
                logger.warning(f"⚠️ Ошибка получения чата {username} (попытка {attempt+1}): {e}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(1)
                else:
                    raise
        return None

    async def handle_new_order(self, order) -> None:
        """Обрабатывает новый заказ."""
        async with self._semaphore:
            try:
                quantity = extract_quantity(order.description)
                buyer_username = order.buyer_username
                telegram_username = extract_telegram_username(order.description)

                if quantity is None:
                    logger.error("❌ Не смог извлечь количество звёзд из заказа %s", order.id)
                    if self.notifier:
                        self.notifier.notify_error(f"Заказ #{order.id}: не смог извлечь количество звёзд")
                    return

                if telegram_username is None:
                    logger.error("❌ Не смог извлечь Telegram-username из заказа %s", order.id)
                    try:
                        chat = await self._safe_get_chat(buyer_username)
                        if chat:
                            await self._send_message_safe(
                                chat.id,
                                f"Привет! 👋 Заказ на {quantity} ⭐ принят.\n\n"
                                f"Не смогли распознать твой Telegram-username. "
                                f"Напиши его сюда, и мы отправим звёзды 🙌"
                            )
                    except Exception as e:
                        logger.error("❌ Не удалось отправить сообщение: %s", e)
                    if self.notifier:
                        self.notifier.notify_manual_needed(
                            str(order.id), quantity, buyer_username,
                            "Не удалось распознать Telegram-username"
                        )
                    return

                logger.info(
                    "🆕 Новый заказ %s: %s звёзд на @%s (покупатель: %s)",
                    order.id, quantity, telegram_username, buyer_username,
                )

                if self.notifier:
                    self.notifier.notify_new_order(order.id, quantity, telegram_username)

                result = await self.provider.deliver(telegram_username, quantity)

                try:
                    chat = await self._safe_get_chat(buyer_username)
                    if chat:
                        if result.success:
                            await self._send_message_safe(
                                chat.id,
                                f"Привет! 👋 Твои {quantity} ⭐ уже отправлены на @{telegram_username}.\n\n"
                                f"✅ Не забудь подтвердить заказ✅\n\n"
                                f"оставь пожалуйста отзыв\n"
                                f"⭐ ИДУ К ТЫСЯЧЕ ОТЗЫВОВ ⭐\n\n"
                                f"🎉 Спасибо за покупку! 🎉"

                            )
                            logger.info(f"✅ Заказ {order.id} выполнен автоматически.")
                        else:
                            await self._send_message_safe(
                                chat.id,
                                f"Привет! 😔 Нам не удалось отправить звёзды на @{telegram_username}.\n\n"
                                f"Причина: {result.note}\n"
                                f"Мы скоро решим проблему. Спасибо за терпение! 🙏"
                            )
                            logger.warning(f"⚠️ Заказ {order.id} требует ручного вмешательства")
                            if self.notifier:
                                self.notifier.notify_manual_needed(
                                    str(order.id), quantity, buyer_username, result.note,
                                )
                except Exception as e:
                    logger.error(f"❌ Не удалось отправить сообщение покупателю {buyer_username}: {e}")

            except Exception as e:
                logger.exception(f"❌ Ошибка при обработке заказа {order.id}")
                if self.notifier:
                    self.notifier.notify_error(f"Ошибка при обработке заказа #{order.id}: {e}")

    def run_forever(self) -> None:
        """Блокирующий цикл слушателя."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        
        logger.info("🚀 Запуск слушателя заказов...")
        for event in self.runner.listen(requests_delay=self.requests_delay):
            if event.type is enums.EventTypes.NEW_ORDER:
                logger.info("🆕 Новый заказ: %s", event.order.id)
                try:
                    self._loop.run_until_complete(self.handle_new_order(event.order))
                except Exception as e:
                    logger.exception(f"❌ Ошибка при обработке заказа {event.order.id}")