#!/usr/bin/env python3
"""
debug_runner.py — ручной, "сырой" запрос к https://funpay.com/runner/,
в обход FunPayAPI, чтобы увидеть ПОЛНОЕ тело ответа сервера. Библиотека
кидает RequestFailedError с текстом запроса, но не показывает, что
конкретно ответил FunPay — а там наверняка есть внятное пояснение
(невалидный csrf, неверный формат tag, требуется другая кука и т.п.).

Запуск:
    python3 debug_runner.py
"""

from __future__ import annotations
import json

import requests
from FunPayAPI import Account

import config


def main() -> None:
    print("Авторизуюсь через FunPayAPI, чтобы получить свежий csrf_token и id...")
    account = Account(config.FUNPAY_GOLDEN_KEY).get()
    print(f"id={account.id}, username={account.username}")

    csrf_token = getattr(account, "csrf_token", None)
    print(f"csrf_token из Account: {csrf_token!r}")

    # Собираем payload максимально похожим на тот, что шлёт библиотека
    objects = [
        {"type": "orders_counters", "id": account.id, "tag": "00000000", "data": False},
        {"type": "chat_bookmarks", "id": account.id, "tag": "00000000", "data": False},
    ]
    payload = {
        "objects": json.dumps(objects),
        "request": "false",
        "csrf_token": csrf_token,
    }

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": "https://funpay.com/orders/trade",
        "Origin": "https://funpay.com",
    }

    cookies = {"golden_key": config.FUNPAY_GOLDEN_KEY}

    # Если у Account есть что-то похожее на PHPSESSID — добавим и его,
    # на случай если серверу нужна не только golden_key кука.
    for attr_name in dir(account):
        if attr_name.startswith("_"):
            continue
        if "sess" in attr_name.lower() or "phpsess" in attr_name.lower():
            try:
                value = getattr(account, attr_name)
            except Exception:
                continue
            if isinstance(value, str) and value:
                print(f"Нашёл возможную session-related строку: {attr_name} = {value[:12]}...")
                cookies[attr_name.upper()] = value

    print(f"\nCookies, которые шлём: {list(cookies.keys())}")
    print(f"Headers, которые шлём: {list(headers.keys())}")
    print(f"Payload: {payload}\n")

    print("Отправляю POST https://funpay.com/runner/ ...")
    resp = requests.post(
        "https://funpay.com/runner/",
        data=payload,
        headers=headers,
        cookies=cookies,
        timeout=15,
    )

    print(f"\n=== СТАТУС: {resp.status_code} ===")
    print("=== ЗАГОЛОВКИ ОТВЕТА ===")
    for k, v in resp.headers.items():
        print(f"  {k}: {v}")
    print("\n=== ТЕЛО ОТВЕТА (первые 3000 символов) ===")
    print(resp.text[:3000])

    golden_seal = resp.cookies.get("golden_seal")
    if not golden_seal:
        print("\nСервер не прислал golden_seal в этом ответе — повтор не делаю.")
        return

    print(f"\n\n=== Получена golden_seal={golden_seal[:20]}... — повторяю запрос с ней ===")
    cookies["golden_seal"] = golden_seal

    resp2 = requests.post(
        "https://funpay.com/runner/",
        data=payload,
        headers=headers,
        cookies=cookies,
        timeout=15,
    )
    print(f"\n=== СТАТУС ПОВТОРНОГО ЗАПРОСА: {resp2.status_code} ===")
    print("=== ТЕЛО ОТВЕТА ===")
    print(resp2.text[:3000])


if __name__ == "__main__":
    main()
