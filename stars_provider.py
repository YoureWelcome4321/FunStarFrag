"""
stars_provider.py — с очередью и асинхронной обработкой.
"""

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Dict, Any
import httpx
import time

logger = logging.getLogger(__name__)

@dataclass
class DeliveryResult:
    success: bool
    note: str = ""
    order_id: Optional[str] = None


class StarsProvider(ABC):
    @abstractmethod
    async def deliver(self, username: str, quantity: int) -> DeliveryResult:
        ...


class FragmentDirectProvider(StarsProvider):
    def __init__(self, jwt_token: str, base_url: str = "https://api.fragment-api.com"):
        if jwt_token and not jwt_token.startswith("JWT "):
            jwt_token = f"JWT {jwt_token}"
        self.jwt_token = jwt_token
        self.base_url = base_url.rstrip("/")
        self._client: Optional[httpx.AsyncClient] = None
        self._queue = asyncio.Queue()
        self._worker_task: Optional[asyncio.Task] = None
        self._is_running = True
        self._lock = asyncio.Lock()
        
    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=120.0,  # увеличенный таймаут
                headers={
                    "Authorization": self.jwt_token,
                    "Content-Type": "application/json",
                }
            )
        return self._client

    async def get_balance(self) -> tuple[float, float]:
        try:
            client = await self._get_client()
            resp = await client.get(f"{self.base_url}/v1/misc/wallet/")
            if resp.status_code == 200:
                data = resp.json()
                balances = data.get("balances", [])
                ton_balance = 0.0
                usdt_balance = 0.0
                for b in balances:
                    currency = b.get("currency", "")
                    amount = float(b.get("amount", 0))
                    if currency == "ton":
                        ton_balance = amount
                    elif currency == "usdt_ton":
                        usdt_balance = amount
                return (ton_balance, usdt_balance)
            else:
                logger.error(f"Ошибка баланса: {resp.status_code}")
                return (0.0, 0.0)
        except Exception as e:
            logger.error(f"Ошибка получения баланса: {e}")
            return (0.0, 0.0)

    async def deliver(self, username: str, quantity: int) -> DeliveryResult:
        """Отправляет запрос на покупку с повторными попытками."""
        username = username.lstrip("@")
        logger.info(f"📦 Покупка {quantity} звёзд для @{username}...")

        # Проверяем баланс
        ton_balance, _ = await self.get_balance()
        if ton_balance <= 0:
            return DeliveryResult(success=False, note=f"Баланс {ton_balance} TON. Пополни кошелёк.")
        
        estimated_cost = quantity * 0.012 + 0.01
        if ton_balance < estimated_cost:
            return DeliveryResult(
                success=False,
                note=f"Недостаточно TON (нужно ~{estimated_cost:.2f}, доступно {ton_balance:.4f})"
            )

        # Повторные попытки с экспоненциальной задержкой
        max_retries = 5
        base_delay = 1
        
        for attempt in range(max_retries):
            try:
                client = await self._get_client()
                order_data = {
                    "username": username,
                    "quantity": quantity,
                    "show_sender": False,
                    "currency": "ton"
                }

                resp = await client.post(
                    f"{self.base_url}/v1/order/stars/",
                    json=order_data,
                    timeout=120.0
                )

                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("success") and data.get("status") == "COMPLETED":
                        order_id = data.get("id", "unknown")
                        logger.info(f"✅ Звёзды для @{username} куплены! Order: {order_id}")
                        return DeliveryResult(
                            success=True,
                            note=f"Звёзды доставлены (Order: {order_id})",
                            order_id=order_id
                        )
                    elif data.get("success") and data.get("status") == "PENDING":
                        logger.warning(f"⏳ Заказ в статусе PENDING, ждём...")
                        await asyncio.sleep(5)
                        continue
                    else:
                        error_data = data.get("error", {})
                        errors = error_data.get("errors", [])
                        error_msgs = [e.get("error", str(e)) for e in errors]
                        error_text = ", ".join(error_msgs) if error_msgs else "Неизвестная ошибка"
                        return DeliveryResult(success=False, note=f"Ошибка API: {error_text}")
                else:
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"HTTP ошибка {resp.status_code}, попытка {attempt+1}/{max_retries}, пауза {delay}с")
                    if attempt == max_retries - 1:
                        return DeliveryResult(success=False, note=f"HTTP {resp.status_code}")
                    await asyncio.sleep(delay)

            except (httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"Таймаут, попытка {attempt+1}/{max_retries}, пауза {delay}с: {e}")
                if attempt == max_retries - 1:
                    return DeliveryResult(success=False, note=f"Таймаут: {e}")
                await asyncio.sleep(delay)

            except Exception as e:
                logger.error(f"Ошибка: {e}")
                return DeliveryResult(success=False, note=str(e)[:150])

        return DeliveryResult(success=False, note="Неизвестная ошибка")

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None


class ManualNotifyProvider(StarsProvider):
    def __init__(self, notify_callback=None):
        self.notify_callback = notify_callback

    async def deliver(self, username: str, quantity: int) -> DeliveryResult:
        text = f"⚠️ Нужна ручная отправка: {quantity} звёзд на @{username}"
        logger.warning(text)
        if self.notify_callback:
            await self.notify_callback(text)
        return DeliveryResult(success=False, note="Ожидает ручной отправки")


def get_provider(config) -> StarsProvider:
    if hasattr(config, 'FRAGMENT_API_JWT') and config.FRAGMENT_API_JWT:
        logger.info("✅ Использую FragmentDirectProvider (прямые запросы с JWT).")
        return FragmentDirectProvider(
            jwt_token=config.FRAGMENT_API_JWT,
            base_url=getattr(config, 'FRAGMENT_API_BASE_URL', 'https://api.fragment-api.com')
        )
    else:
        logger.warning("⚠️ FRAGMENT_API_JWT не задан — ручной режим.")
        return ManualNotifyProvider()