#!/usr/bin/env python3
"""
check_session.py — быстрая диагностика перед тем, как копаться в 400 на runner/.

Проверяет:
  1. Валиден ли golden_key вообще (можно ли залогиниться и получить профиль).
  2. Не запущен ли уже другой процесс main.py с тем же golden_key
     (частая причина: bot запущен и через systemd, и вручную одновременно).

Запуск:
    python3 check_session.py
"""

from __future__ import annotations
import subprocess
import sys

import config
from FunPayAPI import Account
from FunPayAPI.common import exceptions as fp_exceptions


def check_golden_key() -> bool:
    print("1) Проверяю golden_key...")
    if not config.FUNPAY_GOLDEN_KEY:
        print("   ❌ FUNPAY_GOLDEN_KEY пустой — не задан в .env/переменных окружения.")
        return False

    try:
        account = Account(config.FUNPAY_GOLDEN_KEY).get()
    except fp_exceptions.UnauthorizedError:
        print("   ❌ golden_key НЕВАЛИДЕН (Unauthorized). Нужно зайти на funpay.com "
              "в браузере, залогиниться заново и взять свежий golden_key из cookies.")
        return False
    except fp_exceptions.RequestFailedError as e:
        print(f"   ❌ Не удалось авторизоваться: {e}")
        return False
    except Exception as e:
        print(f"   ❌ Неожиданная ошибка при авторизации: {e}")
        return False

    print(f"   ✅ golden_key рабочий. Авторизован как: {account.username} (id={account.id})")

    session_like = [
        a for a in dir(account)
        if not a.startswith("__") and "session" in a.lower()
    ]
    print(f"   ℹ️  Атрибуты Account, похожие на requests.Session: {session_like or 'не найдено'}")

    return True


def check_duplicate_process() -> None:
    print("\n2) Проверяю, не запущен ли ещё один экземпляр main.py...")
    try:
        result = subprocess.run(
            ["pgrep", "-af", "main.py"], capture_output=True, text=True
        )
    except FileNotFoundError:
        print("   ⚠️  Команда pgrep недоступна в этой системе, проверьте вручную: ps aux | grep main.py")
        return

    lines = [l for l in result.stdout.strip().splitlines() if l.strip()]
    if len(lines) > 1:
        print(f"   ❌ Найдено {len(lines)} процессов main.py — вероятно, бот запущен дважды:")
        for l in lines:
            print(f"      {l}")
        print("   Останови лишний: kill <PID>, либо systemctl stop funpay-bot, если он тоже крутится.")
    elif len(lines) == 1:
        print(f"   ✅ Запущен только один процесс: {lines[0]}")
    else:
        print("   ℹ️  main.py сейчас не запущен вообще (это нормально, если ты его сейчас не крутишь).")


if __name__ == "__main__":
    ok = check_golden_key()
    check_duplicate_process()
    sys.exit(0 if ok else 1)
