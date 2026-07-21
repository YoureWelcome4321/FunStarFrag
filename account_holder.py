"""
account_holder.py — единая потокобезопасная точка доступа к текущему
объекту FunPayAPI.Account на весь процесс.

ЗАЧЕМ ЭТО НУЖНО:
FunPay не любит два одновременных логина с одним и тем же golden_key —
это ровно та ситуация, о которой предупреждает check_session.py при
проверке на дублирующийся процесс main.py. Когда FunPay-слушатель
(order_watcher, в фоновом потоке) и Telegram-бот (админка) заводили себе
КАЖДЫЙ СВОЙ Account(golden_key).get(), получалось два параллельных входа
под одним аккаунтом — и часть запросов начинала возвращать пустое тело
вместо JSON (JSONDecodeError в get_lot_fields и т.п.), потому что одна
"сессия" перебивала csrf/cookies другой.

Решение: один Account на процесс. AccountHolder — это просто обёртка с
lock'ом вокруг ссылки на него, чтобы:
  - и watcher-поток, и Telegram-бот читали ОДИН И ТОТ ЖЕ Account;
  - если watcher когда-нибудь пересоздаст Account (реконнект после
    Unauthorized/сетевой ошибки — см. run_watcher_with_reconnect в
    main.py), он положит новый объект сюда через set(), и следующий же
    вызов из бота увидит уже свежий Account, а не протухший.
"""

from __future__ import annotations

import threading

from FunPayAPI import Account


class AccountHolder:
    def __init__(self, account: Account):
        self._account = account
        self._lock = threading.Lock()

    def get(self) -> Account:
        with self._lock:
            return self._account

    def set(self, account: Account) -> None:
        with self._lock:
            self._account = account
