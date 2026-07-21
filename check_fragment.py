#!/usr/bin/env python3
"""
check_fragment.py — проверка Fragment API через прямой JWT.
Запуск: python3 check_fragment.py
"""

import asyncio
import sys
from config import FRAGMENT_API_JWT, FRAGMENT_API_BASE_URL
from stars_provider import FragmentDirectProvider

async def main():
    print("=" * 60)
    print("🔍 ПРОВЕРКА FRAGMENT API (ПРЯМЫЕ ЗАПРОСЫ С JWT)")
    print("=" * 60)
    
    # Проверяем наличие JWT
    if not FRAGMENT_API_JWT:
        print("\n❌ FRAGMENT_API_JWT не задан в .env")
        print("   Получи JWT токен на https://fragment-api.com/dashboard")
        print("   И добавь в .env: FRAGMENT_API_JWT=eyJhbGciOiJIUzI1NiIs...")
        sys.exit(1)
    
    print(f"\n✅ JWT токен найден (длина: {len(FRAGMENT_API_JWT)} символов)")
    print(f"✅ Base URL: {FRAGMENT_API_BASE_URL}")
    
    # Создаём провайдера
    provider = FragmentDirectProvider(
        jwt_token=FRAGMENT_API_JWT,
        base_url=FRAGMENT_API_BASE_URL
    )
    
    try:
        # 1. Проверяем баланс
        print("\n📊 Получаю баланс...")
        ton_balance, usdt_balance = await provider.get_balance()
        
        print(f"\n💰 БАЛАНС:")
        print(f"   TON:  {ton_balance}")
        print(f"   USDT: {usdt_balance}")
        
        if ton_balance > 0:
            print(f"\n✅ Баланс {ton_balance} TON! Можно покупать звёзды.")
            
            # 2. Тестовая покупка
            username = input("\n👤 Введите username для тестовой покупки (Enter=пропустить): ").strip()
            if username:
                quantity = 50
                print(f"\n📦 Покупаю {quantity} звёзд для @{username}...")
                result = await provider.deliver(username, quantity)
                
                if result.success:
                    print(f"\n✅ УСПЕШНО! {result.note}")
                else:
                    print(f"\n❌ ОШИБКА: {result.note}")
        else:
            print("\n⚠️ Баланс 0 TON. Пополни кошелёк на https://fragment-api.com/dashboard")
            
    except Exception as e:
        print(f"\n❌ Ошибка: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await provider.close()
        print("\n👋 Завершено")

if __name__ == "__main__":
    asyncio.run(main())