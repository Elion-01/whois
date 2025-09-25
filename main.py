# -----------------------------------------------------------
# программа
#
#
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-


import whois
from tg_test import Bot
import asyncio

# Конфигурация Telegram
TELEGRAM_BOT_TOKEN = '1170969650:AAE8Lf3zKGIE7D2MrYwcpWpvMbuPqRcJM94'
TELEGRAM_CHAT_ID = '1358389486'

# Данные для мониторинга
DOMAIN_NAME = 'intech-b2b.com'
WHOIS_URL = f'https://www.nic.ru/whois/?searchWord= {DOMAIN_NAME}'


def get_whois_info(domain):
    """Получает информацию о домене через WHOIS."""
    try:
        w = whois.whois(domain)
        return w
    except Exception as e:
        print(f"Ошибка при получении WHOIS данных: {e}")
        return None


async def send_telegram_message(message):
    """Отправляет сообщение в Telegram."""
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)


async def check_domain_status():
    """Проверяет статус домена и отправляет уведомление."""
    whois_data = get_whois_info(DOMAIN_NAME)

    if whois_data is None:
        print("Не удалось получить данные WHOIS.")
        return

    # Проверяем дату истечения регистрации
    expiry_date = whois_data.get('registry_expiration_date', [])
    if not expiry_date:
        expiry_date = whois_data.get('expiration_date', [])
    if not expiry_date:
        expiry_date = whois_data.get('expires', [])
    if not expiry_date:
        print("Не найдена дата истечения регистрации.")
        return

    # Проверяем статус "Домен занят"
    domain_status = whois_data.get('status', [])
    is_domain_occupied = any('Домен занят' in status for status in domain_status)

    message = f"Дата истечения регистрации домена `{DOMAIN_NAME}`:\n{expiry_date}\n\n"
    message += f"Статус: {'Домен занят' if is_domain_occupied else 'Домен свободен'}\n"
    message += f"Подробнее: {WHOIS_URL}"

    await send_telegram_message(message)

    print("Сообщение отправлено в Telegram.")


if __name__ == "__main__":
    asyncio.run(check_domain_status())