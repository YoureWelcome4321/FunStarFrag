"""
config.py — все настройки бота.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# --- FunPay ---
FUNPAY_GOLDEN_KEY = os.environ.get("FUNPAY_GOLDEN_KEY", "")
FUNPAY_STARS_SUBCATEGORY_ID = 2418
FUNPAY_RUNNER_DELAY = 6

# --- Общие настройки ---
PACKAGE_SIZES = [50, 75, 85, 100, 150, 200, 250, 300, 350, 500]

# --- Telegram-бот ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
_raw_admin_ids = os.environ.get("TELEGRAM_ADMIN_IDS", "")
TELEGRAM_ADMIN_IDS: list[int] = [
    int(x) for x in _raw_admin_ids.split(",") if x.strip().isdigit()
]

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")

# --- Fragment API (прямые запросы) ---
# JWT токен получаем на https://fragment-api.com/dashboard
FRAGMENT_API_JWT = os.environ.get("FRAGMENT_API_JWT", "")
FRAGMENT_API_BASE_URL = os.environ.get("FRAGMENT_API_BASE_URL", "https://api.fragment-api.com")