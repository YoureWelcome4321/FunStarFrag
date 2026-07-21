"""
lots_manager.py — управление лотами на FunPay: чтение текущих цен своих
лотов и обновление их под рекомендованную цену.

Основано на подтверждённых сигнатурах из открытого кода реальных ботов
на FunPayAPI (FunPayVertex, FunPayCardinal):

    lot_fields = account.get_lot_fields(lot_id)   # GET lots/offerEdit?offer=<id>
    lot_fields.active = True / False
    account.save_lot(lot_fields)                  # POST lots/offerSave

Имя атрибута с ЦЕНОЙ в LotFields я не смог подтвердить по исходникам
напрямую (не нашёл конкретную строку присваивания цены в открытых
фрагментах кода) — поэтому update_lot_price() перебирает несколько
вероятных названий (`price`, `fields['price']` и т.п.) и, если не
находит рабочий вариант, печатает все доступные поля объекта, чтобы
можно было сразу поправить один список PRICE_ATTR_CANDIDATES ниже.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from FunPayAPI import Account
from FunPayAPI import exceptions as fp_exceptions

logger = logging.getLogger(__name__)

# Вероятные имена атрибута цены в types.LotFields — первый найденный
# рабочий вариант будет использоваться. Поправь порядок/добавь варианты,
# если увидишь диагностику в консоли.
PRICE_ATTR_CANDIDATES = ("price", "cost", "amount")


@dataclass
class LotPriceUpdateResult:
    lot_id: int
    old_price: float | None
    new_price: float
    success: bool
    note: str = ""


class LotsManager:
    def __init__(self, account: Account):
        self.account = account

    def get_price(self, lot_id: int) -> float | None:
        """Возвращает текущую цену лота, либо None, если не удалось определить."""
        lot_fields = self.account.get_lot_fields(lot_id)
        if lot_fields is None:
            logger.error("Лот %s не найден на FunPay.", lot_id)
            return None

        for attr in PRICE_ATTR_CANDIDATES:
            if hasattr(lot_fields, attr):
                return getattr(lot_fields, attr)

        available = [a for a in dir(lot_fields) if not a.startswith("_")]
        logger.warning(
            "Не нашёл атрибут цены у LotFields лота %s. Доступные поля: %s. "
            "Поправь PRICE_ATTR_CANDIDATES в lots_manager.py.",
            lot_id, available,
        )
        return None

    def update_price(self, lot_id: int, new_price: float) -> LotPriceUpdateResult:
        """
        Обновляет цену лота на FunPay. Возвращает результат с флагом success,
        чтобы вызывающий код мог решить, что делать при неудаче (например,
        не публиковать лот с несогласованной ценой).
        """
        try:
            lot_fields = self.account.get_lot_fields(lot_id)
        except fp_exceptions.RequestFailedError as e:
            logger.error("Ошибка запроса лота %s: %s", lot_id, e)
            return LotPriceUpdateResult(lot_id, None, new_price, False, str(e))

        if lot_fields is None:
            return LotPriceUpdateResult(lot_id, None, new_price, False, "Лот не найден")

        old_price = None
        price_attr = None
        for attr in PRICE_ATTR_CANDIDATES:
            if hasattr(lot_fields, attr):
                price_attr = attr
                old_price = getattr(lot_fields, attr)
                break

        if price_attr is None:
            available = [a for a in dir(lot_fields) if not a.startswith("_")]
            note = f"Не нашёл атрибут цены. Доступные поля: {available}"
            logger.error(note)
            return LotPriceUpdateResult(lot_id, None, new_price, False, note)

        setattr(lot_fields, price_attr, new_price)

        try:
            self.account.save_lot(lot_fields)
        except fp_exceptions.LotSavingError as e:
            logger.error("Не удалось сохранить лот %s: %s", lot_id, e)
            return LotPriceUpdateResult(lot_id, old_price, new_price, False, str(e))

        logger.info("Лот %s: цена обновлена %s -> %s", lot_id, old_price, new_price)
        return LotPriceUpdateResult(lot_id, old_price, new_price, True)

    def update_many(self, lot_id_to_price: dict[int, float]) -> list[LotPriceUpdateResult]:
        """Обновляет несколько лотов подряд, возвращает список результатов."""
        results = []
        for lot_id, price in lot_id_to_price.items():
            results.append(self.update_price(lot_id, price))
        return results

    def set_active(self, lot_id: int, active: bool) -> bool:
        """
        Включает/выключает лот (например, снять с продажи, если закончился
        товар или курс сделал продажу невыгодной).
        """
        lot_fields = self.account.get_lot_fields(lot_id)
        if lot_fields is None:
            logger.error("Лот %s не найден.", lot_id)
            return False
        lot_fields.active = active
        try:
            self.account.save_lot(lot_fields)
        except fp_exceptions.LotSavingError as e:
            logger.error("Не удалось изменить активность лота %s: %s", lot_id, e)
            return False
        return True
