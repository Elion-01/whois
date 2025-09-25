# -----------------------------------------------------------
# программа 
# проверки истечения срока регистрации доменав
# с отправкой информации в чат-бот
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-

import whois
from telegram import Bot
import asyncio

# Конфигурация Telegram
TELEGRAM_BOT_TOKEN = '1170969650:AAE8Lf3zKGIE7D2MrYwcpWpvMbuPqRcJM94'
TELEGRAM_CHAT_ID = '1358389486'

# Настройки домена
DOMAIN_NAME = 'intech-b2b.com'

def get_whois_info(domain):
    """Получает информацию о домене через WHOIS."""
    try:
        w = whois.whois(domain)
        return w
    except Exception as e:
        print(f"Ошибка при получении WHOIS данных: {e}")
        return None

def check_domain_free_status(domain):
    """Проверяет, свободен ли домен через WHOIS."""
    try:
        w = whois.whois(domain)
        return 'No match for domain' in str(w)
    except Exception as e:
        print(f"Ошибка при проверке свободности домена: {e}")
        return None

def get_expiry_date(domain):
    """Получает дату истечения регистрации домена."""
    try:
        w = whois.whois(domain)
        expiry_date = w.get('registry_expiration_date', [])
        if not expiry_date:
            expiry_date = w.get('expiration_date', [])
        if not expiry_date:
            expiry_date = w.get('expires', [])
        return expiry_date
    except Exception as e:
        print(f"Ошибка при получении даты истечения: {e}")
        return None

async def send_telegram_message(message):
    """Отправляет сообщение в Telegram."""
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)

async def main():
    # Проверка свободности домена
    is_free = check_domain_free_status(DOMAIN_NAME)

    # Получение даты истечения
    expiry_date = get_expiry_date(DOMAIN_NAME)

    # Формируем сообщение
    message = f"Домен `{DOMAIN_NAME}`:\n"
    if is_free is not None:
        message += f"- Статус: {'Свободен' if is_free else 'Занят'}\n"
    else:
        message += "- Статус: Неизвестно\n"

    if expiry_date:
        message += f"- Дата истечения: {expiry_date}\n"
    else:
        message += "- Дата истечения: Не найдена\n"

    # Отправляем в Telegram
    await send_telegram_message(message)

    print("Сообщение отправлено в Telegram.")

if __name__ == "__main__":
    asyncio.run(main())