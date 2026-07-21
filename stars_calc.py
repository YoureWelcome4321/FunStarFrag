#!/usr/bin/env python3
"""
stars_calc.py — калькулятор цены перепродажи Telegram Stars.

Что делает:
1. Получает цены конкурентов на FunPay (подкатегория "Звёзды Telegram",
   id 2418, funpay.com/lots/2418/) — там лоты продаются пакетами
   фиксированного размера (13, 21, 43, 50, 75, 85, 100, 150, 200, 250,
   300, 350, 500, 1000, 2500 звёзд), а цена в таблице — это цена ЗА ВЕСЬ
   ПАКЕТ в рублях. Скрипт находит минимальную цену пакета для каждого
   размера и считает цену за 1 звезду.

   Для получения цен есть 4 уровня надёжности (пробуются по очереди):
     a) Библиотека funpayparsers (pip install funpayparsers) — активно
        поддерживаемая, быстрая (Selectolax/Lexbor) библиотека парсеров
        FunPay. Её SubcategoryPageParser разбирает HTML именно страницы
        категории (funpay.com/lots/2418/) в структурированный объект.
        ГЛАВНЫЙ ПЛЮС: не требует авторизации — умеет парсить анонимный
        ответ FunPay, поэтому не нужен golden_key. Названия атрибутов
        результата могут отличаться между версиями библиотеки — код
        перебирает несколько вероятных вариантов и, если не найдёт,
        печатает список полей объекта для ручной донастройки.
     b) Библиотека FunPayAPI (pip install FunPayAPI) — неофициальная, но
        активно поддерживаемая обёртка над FunPay, которую использует
        куча реальных ботов-продавцов (FunPayCardinal и т.п.). Умеет
        доставать публичные лоты подкатегории методом
        account.get_subcategory_public_lots(...). Требует GOLDEN_KEY:
        cookie-токен твоего аккаунта FunPay (любого, не обязательно
        продавца). Достать его: залогинься на funpay.com -> F12 ->
        Application/Storage -> Cookies -> скопируй значение cookie
        "golden_key" и вставь в переменную ниже.
     c) Собственный запасной парсер на requests + BeautifulSoup (если
        ни funpayparsers, ни FunPayAPI не сработали).
     d) Ручной ввод цен, если все варианты выше не сработали (сайт может
        отдавать 403 без авторизованной сессии / другой User-Agent).

2. Берёт курс звезды на Fragment (себестоимость в TON -> переводит в USD
   через курс TON/USD с CoinGecko).
3. По заданному тобой курсу доллара (USD -> RUB) считает для каждого
   размера пакета в диапазоне 50–500 звёзд:
   - себестоимость пакета в рублях,
   - рекомендованную цену продажи (чуть выше минимальной цены конкурента
     на FunPay за такой же пакет, но не ниже себестоимости),
   - прибыль в рублях и в процентах.

Зависимости:
    pip install requests beautifulsoup4
    pip install funpayparsers   # опционально, но рекомендуется — см. пункт (a)
    pip install FunPayAPI       # опционально — см. пункт (b)
"""

import re
import sys
import requests
from bs4 import BeautifulSoup

try:
    from funpayparsers.parsers.page_parsers import SubcategoryPageParser
    FUNPAYPARSERS_AVAILABLE = True
except ImportError:
    FUNPAYPARSERS_AVAILABLE = False

try:
    from FunPayAPI import Account, enums as funpay_enums
    FUNPAYAPI_AVAILABLE = True
except ImportError:
    FUNPAYAPI_AVAILABLE = False

# ---------- настройки ----------

# Вставь сюда golden_key своего аккаунта FunPay, чтобы включить способ (b)
# через библиотеку FunPayAPI. Способу (a) — funpayparsers — golden_key не
# нужен, он умеет парсить анонимные (неавторизованные) ответы FunPay.
FUNPAY_GOLDEN_KEY = ""

# ID подкатегории "Звёзды Telegram" на FunPay (funpay.com/lots/2418/)
FUNPAY_STARS_SUBCATEGORY_ID = 2418

FUNPAY_URL = "https://funpay.com/lots/2418/"
FRAGMENT_URL = "https://fragment.com/stars"
COINGECKO_TON_PRICE_URL = (
    "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=usd"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

# Диапазон размеров пакета, который нас интересует (стандартные размеры
# лотов FunPay для Stars). Дополни/убери значения при необходимости.
PACKAGE_SIZES = [50, 75, 85, 100, 150, 200, 250, 300, 350, 500]

# Мин. шаг, на который наша цена должна быть ВЫШЕ минимальной цены
# конкурента на FunPay за такой же пакет (в рублях), чтобы не устраивать
# гонку демпинга "в ноль".
MIN_STEP_ABOVE_COMPETITOR_RUB = 0.01


# ---------- вариант (a): получение цен через библиотеку funpayparsers ----------
# Плюс этого способа — не нужен golden_key/авторизация, библиотека умеет
# парсить анонимный HTML страницы категории. Названия атрибутов результата
# в разных версиях библиотеки могут отличаться — код ниже перебирает
# несколько вероятных вариантов и печатает диагностику, если не найдёт.

def get_funpay_package_prices_via_funpayparsers():
    """
    Получает минимальные цены пакетов через SubcategoryPageParser из
    funpayparsers. Возвращает {размер_пакета: минимальная_цена_₽} или {}
    если библиотека не установлена или что-то пошло не так.
    """
    if not FUNPAYPARSERS_AVAILABLE:
        return {}

    try:
        resp = requests.get(FUNPAY_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        html = resp.text
    except requests.RequestException as e:
        print(f"[funpayparsers] Не удалось загрузить страницу: {e}")
        return {}

    try:
        page = SubcategoryPageParser(html).parse()
    except Exception as e:
        print(f"[funpayparsers] Ошибка парсинга страницы: {e}")
        return {}

    # Ищем список превью лотов на странице — в зависимости от версии
    # библиотеки атрибут может называться по-разному.
    offers = None
    for attr_name in ("offers", "offer_previews", "previews", "lots"):
        candidate = getattr(page, attr_name, None)
        if candidate:
            offers = candidate
            break

    if not offers:
        available_attrs = [a for a in dir(page) if not a.startswith("_")]
        print("[funpayparsers] Не нашёл список лотов в объекте страницы. "
              f"Доступные поля объекта: {available_attrs}. "
              "Поправь имя атрибута в get_funpay_package_prices_via_funpayparsers().")
        return {}

    best_price_by_size = {}
    for offer in offers:
        desc_text = (
            getattr(offer, "description", None)
            or getattr(offer, "title", None)
            or ""
        )
        size_match = re.search(r"(\d[\d\s]*)\s*зв[её]зд", desc_text, re.IGNORECASE)
        if not size_match:
            continue
        package_size = int(size_match.group(1).replace(" ", "").replace("\xa0", ""))
        if package_size not in PACKAGE_SIZES:
            continue

        price_value = getattr(offer, "price", None)
        if price_value is None:
            continue
        price_value = float(price_value)

        if package_size not in best_price_by_size or price_value < best_price_by_size[package_size]:
            best_price_by_size[package_size] = price_value

    if best_price_by_size:
        print(f"[funpayparsers] Получены цены для {len(best_price_by_size)} "
              f"размеров пакетов из {len(PACKAGE_SIZES)}.")
    else:
        print("[funpayparsers] Лоты получены, но ни один не подошёл под нужные "
              "размеры пакетов (50–500 звёзд) — возможно, изменился формат "
              "описания лотов.")

    return best_price_by_size


# ---------- вариант (b): получение цен через библиотеку FunPayAPI ----------

def get_funpay_package_prices_via_api():
    """
    Получает минимальные цены пакетов через библиотеку FunPayAPI.
    Возвращает {размер_пакета: минимальная_цена_₽} или {} если библиотека
    не установлена / нет golden_key / запрос не удался.
    """
    if not FUNPAYAPI_AVAILABLE:
        return {}
    if not FUNPAY_GOLDEN_KEY:
        print("[FunPayAPI] Библиотека установлена, но не задан GOLDEN_KEY "
              "— пропускаю этот способ (см. инструкцию в начале файла).")
        return {}

    try:
        acc = Account(FUNPAY_GOLDEN_KEY).get()
        lots = acc.get_subcategory_public_lots(
            funpay_enums.SubCategoryTypes.COMMON, FUNPAY_STARS_SUBCATEGORY_ID
        )
    except Exception as e:
        print(f"[FunPayAPI] Не удалось получить лоты: {e}")
        return {}

    best_price_by_size = {}
    for lot in lots:
        desc_text = getattr(lot, "description", None) or ""
        size_match = re.search(r"(\d[\d\s]*)\s*зв[её]зд", desc_text, re.IGNORECASE)
        if not size_match:
            continue
        package_size = int(size_match.group(1).replace(" ", "").replace("\xa0", ""))
        if package_size not in PACKAGE_SIZES:
            continue

        price_value = getattr(lot, "price", None)
        if price_value is None:
            continue
        price_value = float(price_value)

        if package_size not in best_price_by_size or price_value < best_price_by_size[package_size]:
            best_price_by_size[package_size] = price_value

    if best_price_by_size:
        print(f"[FunPayAPI] Получены цены для {len(best_price_by_size)} "
              f"размеров пакетов из {len(PACKAGE_SIZES)}.")
    else:
        print("[FunPayAPI] Лоты получены, но ни один не подошёл под нужные "
              "размеры пакетов (50–500 звёзд) — возможно, изменился формат "
              "описания лотов.")

    return best_price_by_size


# ---------- вариант (c): запасной парсер на requests + BeautifulSoup ----------

def get_funpay_package_prices_via_scraping():
    """
    Парсит funpay.com/lots/2418/ напрямую (без авторизации) и возвращает
    словарь {размер_пакета_в_звёздах: минимальная_цена_пакета_в_рублях}
    только для размеров из PACKAGE_SIZES.

    Каждая строка таблицы лотов выглядит примерно так:
        Описание: "300 звёзд, По username"
        Цена:     "422.00 ₽"   <- это цена за ВЕСЬ пакет из 300 звёзд.

    Менее надёжен, чем FunPayAPI (без сессии сайт может отдавать 403 или
    требовать JS), но не требует ни библиотеки, ни golden_key.
    Возвращает {} если распарсить не удалось.
    """
    try:
        resp = requests.get(FUNPAY_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[FunPay] Не удалось загрузить страницу: {e}")
        return {}

    soup = BeautifulSoup(resp.text, "html.parser")

    # Каждая строка лота на FunPay обычно — <a class="tc-item"> с внутренними
    # блоками .tc-desc-text (описание, напр. "300 звёзд, По username")
    # и .tc-price (цена, напр. "422.00 ₽").
    rows = soup.select("a.tc-item")

    best_price_by_size = {}

    for row in rows:
        desc_node = row.select_one(".tc-desc-text")
        price_node = row.select_one(".tc-price")
        if not desc_node or not price_node:
            continue

        desc_text = desc_node.get_text(strip=True)
        size_match = re.search(r"(\d[\d\s]*)\s*зв[её]зд", desc_text, re.IGNORECASE)
        if not size_match:
            continue

        package_size = int(size_match.group(1).replace(" ", "").replace("\xa0", ""))
        if package_size not in PACKAGE_SIZES:
            continue

        raw_price = price_node.get("data-s") or price_node.get_text(strip=True)
        price_match = re.search(r"[\d]+[.,]?\d*", raw_price.replace("\xa0", " "))
        if not price_match:
            continue

        price_value = float(price_match.group(0).replace(",", "."))

        if package_size not in best_price_by_size or price_value < best_price_by_size[package_size]:
            best_price_by_size[package_size] = price_value

    if not best_price_by_size:
        print("[FunPay] Лоты в нужном диапазоне (50–500 звёзд) не найдены — "
              "возможно, изменилась вёрстка сайта, или лоты подгружаются "
              "через JavaScript и недоступны в статичном HTML.")

    return best_price_by_size


# ---------- получение курса TON (для себестоимости Fragment) ----------

def get_ton_price_usd():
    """Курс TON к доллару через CoinGecko. Возвращает float или None."""
    try:
        resp = requests.get(COINGECKO_TON_PRICE_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return float(data["the-open-network"]["usd"])
    except Exception as e:
        print(f"[CoinGecko] Не удалось получить курс TON: {e}")
        return None


def get_fragment_stars_rate_ton():
    """
    Пытается распарсить курс звёзд на Fragment (сколько TON стоит
    определённое количество звёзд), чтобы вычислить цену 1 звезды в TON.
    Fragment активно использует JS для рендеринга, поэтому парсинг может
    не сработать без headless-браузера — тогда просим ввести вручную.
    Возвращает цену 1 звезды в TON, либо None.
    """
    try:
        resp = requests.get(FRAGMENT_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[Fragment] Не удалось загрузить страницу: {e}")
        return None

    text = resp.text

    # Ищем в HTML что-то вроде "1000 Stars ... 1234.56 TON" —
    # реальная разметка может отличаться, это лучшая попытка без JS.
    match = re.search(r'(\d[\d\s]*)\s*Stars[^0-9]{0,40}?([\d.]+)\s*TON', text, re.IGNORECASE)
    if not match:
        print("[Fragment] Не удалось найти курс в статичном HTML "
              "(страница, скорее всего, рендерится через JavaScript).")
        return None

    stars_amount = float(match.group(1).replace(" ", ""))
    ton_amount = float(match.group(2))

    if stars_amount <= 0:
        return None

    return ton_amount / stars_amount


# ---------- ручной ввод как запасной вариант ----------

def ask_float(prompt):
    while True:
        raw = input(prompt).strip().replace(",", ".")
        try:
            return float(raw)
        except ValueError:
            print("Введи число, например 1.35")


def get_funpay_package_prices_with_fallback():
    """
    Возвращает {размер_пакета: минимальная_цена_пакета_в_рублях}
    для всех размеров из PACKAGE_SIZES. Пробует по очереди:
      (a) funpayparsers (не требует авторизации, если библиотека установлена),
      (b) FunPayAPI (если установлена и задан GOLDEN_KEY),
      (c) requests + BeautifulSoup парсер,
      (d) ручной ввод для того, что так и не нашлось (Enter — пропустить
          размер и не считать его в отчёте).
    """
    prices = get_funpay_package_prices_via_funpayparsers()

    missing = [size for size in PACKAGE_SIZES if size not in prices]
    if missing:
        api_prices = get_funpay_package_prices_via_api()
        prices.update(api_prices)
        missing = [size for size in PACKAGE_SIZES if size not in prices]

    if missing:
        scraped = get_funpay_package_prices_via_scraping()
        prices.update(scraped)
        missing = [size for size in PACKAGE_SIZES if size not in prices]

    if not missing:
        return prices

    print("Не получилось автоматически найти цену конкурента для пакетов: "
          f"{', '.join(str(s) for s in missing)} звёзд.")
    print("Введи цены вручную (Enter — пропустить размер и не считать его в отчёте):")
    for size in missing:
        raw = input(f"  Минимальная цена конкурента за пакет {size} звёзд (₽): ").strip()
        if not raw:
            continue
        try:
            prices[size] = float(raw.replace(",", "."))
        except ValueError:
            print("  Не число — пропускаю этот размер.")

    return prices


def get_cost_price_usd_with_fallback():
    ton_per_star = get_fragment_stars_rate_ton()
    ton_price_usd = get_ton_price_usd()

    if ton_per_star is not None and ton_price_usd is not None:
        cost_usd = ton_per_star * ton_price_usd
        print(f"[Fragment] Курс: {ton_per_star:.6f} TON/звезда "
              f"× {ton_price_usd:.2f} $/TON = {cost_usd:.5f} $ за звезду")
        return cost_usd

    print("Не получилось спарсить курс Fragment автоматически.")
    return ask_float("Введи себестоимость 1 звезды на Fragment в долларах (например 0.015): ")


# ---------- основной расчёт ----------

def calculate_for_package(usd_rate_rub, cost_price_usd_per_star, competitor_price_rub, package_size):
    """
    Считает себестоимость, рекомендуемую цену продажи и прибыль
    для ОДНОГО пакета размера package_size.
    competitor_price_rub — минимальная цена конкурента ЗА ВЕСЬ ПАКЕТ.
    """
    cost_price_rub_per_star = cost_price_usd_per_star * usd_rate_rub
    cost_price_rub_package = cost_price_rub_per_star * package_size

    # Цена продажи: чуть выше минимальной цены конкурента за такой же
    # пакет, но не ниже себестоимости (чтобы не продавать в минус).
    sell_price_rub_package = competitor_price_rub + MIN_STEP_ABOVE_COMPETITOR_RUB
    note = None
    if sell_price_rub_package < cost_price_rub_package:
        sell_price_rub_package = cost_price_rub_package
        note = (
            "цена конкурента ниже себестоимости — цена продажи поднята "
            "до себестоимости, прибыль околонулевая"
        )

    profit_rub_package = sell_price_rub_package - cost_price_rub_package
    margin_pct = (profit_rub_package / sell_price_rub_package * 100) if sell_price_rub_package else 0

    return {
        "package_size": package_size,
        "cost_price_rub_package": cost_price_rub_package,
        "cost_price_rub_per_star": cost_price_rub_per_star,
        "competitor_price_rub_package": competitor_price_rub,
        "sell_price_rub_package": sell_price_rub_package,
        "sell_price_rub_per_star": sell_price_rub_package / package_size,
        "profit_rub_package": profit_rub_package,
        "margin_pct": margin_pct,
        "note": note,
    }


def print_report(results):
    print("\n" + "=" * 92)
    print("РЕЗУЛЬТАТ РАСЧЁТА ПО ПАКЕТАМ (50–500 звёзд)")
    print("=" * 92)
    header = (
        f"{'Пакет':>7} | {'Себестоим.':>11} | {'Конкурент':>10} | "
        f"{'Наша цена':>10} | {'Прибыль':>9} | {'Маржа':>7}"
    )
    print(header)
    print("-" * 92)
    for r in results:
        print(
            f"{r['package_size']:>5} ⭐ | "
            f"{r['cost_price_rub_package']:>9.2f} ₽ | "
            f"{r['competitor_price_rub_package']:>8.2f} ₽ | "
            f"{r['sell_price_rub_package']:>8.2f} ₽ | "
            f"{r['profit_rub_package']:>7.2f} ₽ | "
            f"{r['margin_pct']:>5.1f}%"
        )
        if r["note"]:
            print(f"        ⚠ {r['note']}")
    print("=" * 92)
    if results:
        avg_margin = sum(r["margin_pct"] for r in results) / len(results)
        print(f"Средняя маржа по всем пакетам: {avg_margin:.1f}%")


def main():
    print("Калькулятор цены перепродажи Telegram Stars (FunPay / Fragment)")
    print(f"Диапазон пакетов: {', '.join(str(s) for s in PACKAGE_SIZES)} звёзд\n")

    usd_rate_rub = ask_float("Введи текущий курс доллара (USD -> RUB), например 95.5: ")

    print("\nПолучаю данные с FunPay и Fragment...\n")
    competitor_prices = get_funpay_package_prices_with_fallback()
    cost_price_usd_per_star = get_cost_price_usd_with_fallback()

    results = []
    for size in PACKAGE_SIZES:
        if size not in competitor_prices:
            continue
        results.append(
            calculate_for_package(
                usd_rate_rub, cost_price_usd_per_star, competitor_prices[size], size
            )
        )

    if not results:
        print("\nНет данных ни по одному пакету — расчёт невозможен.")
        return

    print_report(results)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nПрервано пользователем.")
