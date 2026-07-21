"""
telegram_bot.py — админ-панель в Telegram.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message
)
from aiogram.client.default import DefaultBotProperties

import config
from account_holder import AccountHolder
from lots_manager import LotsManager
from stars_provider import FragmentDirectProvider, StarsProvider

logger = logging.getLogger(__name__)


@dataclass
class PendingOrder:
    order_id: str
    quantity: int
    buyer_username: str
    note: str


class AdminBot:
    def __init__(self, account_holder: AccountHolder, lot_ids: dict[int, int], provider: StarsProvider):
        if not config.TELEGRAM_BOT_TOKEN:
            raise RuntimeError("TELEGRAM_BOT_TOKEN не задан")

        self.account_holder = account_holder
        self.provider = provider
        self.lot_ids = lot_ids

        self.bot = Bot(
            token=config.TELEGRAM_BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=None)  # Отключаем парсинг HTML
        )
        self.dp = Dispatcher()
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending: dict[str, PendingOrder] = {}

        self._register_handlers()

    @property
    def lots_manager(self) -> LotsManager:
        return LotsManager(self.account_holder.get())

    def _register_handlers(self) -> None:
        router = Router()
        router.message.filter(F.from_user.id.in_(config.TELEGRAM_ADMIN_IDS))
        router.callback_query.filter(F.from_user.id.in_(config.TELEGRAM_ADMIN_IDS))

        @router.message(Command("start"))
        async def cmd_start(message: Message) -> None:
            await message.answer(
                "🤖 Админ-панель FunPay бота\n\n"
                "/balance — баланс TON\n"
                "/lots — список лотов\n"
                "/setprice <размер> <цена> — обновить цену\n"
                "/pending — заказы на ручную выдачу"
            )

        @router.message(Command("balance"))
        async def cmd_balance(message: Message) -> None:
            if not isinstance(self.provider, FragmentDirectProvider):
                await message.answer("❌ Провайдер Fragment не подключён")
                return
            try:
                ton, usdt = await self.provider.get_balance()
                await message.answer(
                    f"💰 Баланс кошелька\n\n"
                    f"TON: {ton}\n"
                    f"USDT: {usdt}"
                )
            except Exception as e:
                await message.answer(f"❌ Ошибка: {e}")

        @router.message(Command("lots"))
        async def cmd_lots(message: Message) -> None:
            if not self.lot_ids:
                await message.answer("lot_ids.json пуст")
                return
            for size, lot_id in sorted(self.lot_ids.items()):
                await self._render_lot_card(message.chat.id, lot_id)

        @router.message(Command("pending"))
        async def cmd_pending(message: Message) -> None:
            if not self._pending:
                await message.answer("✅ Нет заказов на ручную выдачу")
                return
            for p in list(self._pending.values()):
                await self._send_pending_card(message.chat.id, p)

        @router.message(Command("setprice"))
        async def cmd_setprice(message: Message) -> None:
            parts = (message.text or "").split()
            if len(parts) != 3:
                await message.answer("Формат: /setprice <размер> <цена>\nПример: /setprice 50 79.5")
                return
            try:
                size = int(parts[1])
                price = float(parts[2])
            except ValueError:
                await message.answer("Ошибка: размер — целое число, цена — число")
                return

            lot_id = self.lot_ids.get(size)
            if lot_id is None:
                await message.answer(f"❌ Нет лота для размера {size}")
                return

            result = self.lots_manager.update_price(lot_id, price)
            if result.success:
                await message.answer(f"✅ Лот {size} звёзд: цена {result.old_price} -> {result.new_price}")
            else:
                await message.answer(f"❌ Ошибка: {result.note}")

        @router.callback_query(F.data.startswith("lot_toggle:"))
        async def cb_lot_toggle(cb: CallbackQuery) -> None:
            lot_id = int(cb.data.split(":", 1)[1])
            fields = self.account_holder.get().get_lot_fields(lot_id)
            if fields is None:
                await cb.answer("Лот не найден", show_alert=True)
                return
            new_active = not getattr(fields, "active", True)
            ok = self.lots_manager.set_active(lot_id, new_active)
            await cb.answer("Готово" if ok else "Ошибка", show_alert=not ok)
            if ok and cb.message:
                await self._render_lot_card(cb.message.chat.id, lot_id, edit_message=cb.message)

        @router.callback_query(F.data.startswith("order_done:"))
        async def cb_order_done(cb: CallbackQuery) -> None:
            order_id = cb.data.split(":", 1)[1]
            self._pending.pop(order_id, None)
            await cb.answer("Отмечено как выполненное")
            if cb.message:
                await cb.message.edit_text(cb.message.text + "\n\n✅ Обработано вручную")

        self.dp.include_router(router)

    async def _render_lot_card(self, chat_id: int, lot_id: int, edit_message: Message | None = None) -> None:
        size = next((s for s, lid in self.lot_ids.items() if lid == lot_id), "?")
        fields = self.account_holder.get().get_lot_fields(lot_id)
        price = self.lots_manager.get_price(lot_id)
        active = getattr(fields, "active", None) if fields else None
        status = "🟢 включён" if active else "🔴 выключен"
        text = f"⭐ {size} звёзд — лот {lot_id}\nЦена: {price}\nСтатус: {status}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Выключить" if active else "Включить",
                callback_data=f"lot_toggle:{lot_id}"
            )
        ]])
        if edit_message:
            await edit_message.edit_text(text, reply_markup=kb)
        else:
            await self.bot.send_message(chat_id, text, reply_markup=kb)

    async def _send_pending_card(self, chat_id: int, p: PendingOrder) -> None:
        text = (
            f"⚠️ Заказ #{p.order_id}\n"
            f"Покупатель: {p.buyer_username}\n"
            f"Количество: {p.quantity} звёзд\n"
            f"Причина: {p.note}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="✅ Выдано вручную",
                callback_data=f"order_done:{p.order_id}"
            )
        ]])
        await self.bot.send_message(chat_id, text, reply_markup=kb)

    # ---------------------------------------------------- публичный API

    def notify_new_order(self, order_id, quantity: int, recipient: str) -> None:
        self._schedule(self._notify_new_order(order_id, quantity, recipient))

    async def _notify_new_order(self, order_id, quantity, recipient) -> None:
        for admin_id in config.TELEGRAM_ADMIN_IDS:
            try:
                await self.bot.send_message(
                    admin_id,
                    f"🆕 Новый заказ #{order_id}\n{quantity} звёзд -> {recipient}"
                )
            except Exception as e:
                logger.error("Не удалось отправить уведомление админу %s: %s", admin_id, e)

    def notify_manual_needed(self, order_id: str, quantity: int, buyer_username: str, note: str) -> None:
        self._pending[order_id] = PendingOrder(order_id, quantity, buyer_username, note)
        self._schedule(self._notify_manual_needed_async(order_id))

    async def _notify_manual_needed_async(self, order_id: str) -> None:
        p = self._pending.get(order_id)
        if not p:
            return
        for admin_id in config.TELEGRAM_ADMIN_IDS:
            try:
                await self._send_pending_card(admin_id, p)
            except Exception as e:
                logger.error("Не удалось отправить уведомление админу %s: %s", admin_id, e)

    def notify_error(self, text: str) -> None:
        self._schedule(self._notify_error(text))

    async def _notify_error(self, text: str) -> None:
        for admin_id in config.TELEGRAM_ADMIN_IDS:
            try:
                await self.bot.send_message(admin_id, f"🔥 {text}")
            except Exception as e:
                logger.error("Не удалось отправить уведомление админу %s: %s", admin_id, e)

    def _schedule(self, coro) -> None:
        if self.loop is None:
            logger.warning("AdminBot.loop ещё не готов — уведомление потеряно")
            coro.close()
            return
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        logger.info("Telegram админ-бот запущен")
        try:
            await self.dp.start_polling(self.bot)
        except Exception as e:
            logger.error("Ошибка при запуске Telegram бота: %s", e)
            raise