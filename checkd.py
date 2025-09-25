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
import requests
import time
from datetime import datetime, timedelta

# Конфигурация Telegram
TELEGRAM_BOT_TOKEN = '1170969650:AAE8Lf3zKGIE7D2MrYwcpWpvMbuPqRcJM94'
TELEGRAM_CHAT_ID = '1358389486'

# Данные для мониторинга
DOMAIN_NAME = 'intech-b2b.com'
WHOIS_URL = f'https://www.nic.ru/whois/?searchWord= {DOMAIN_NAME}'
DOMAIN_TOOLS_URL = 'https://www.domaintools.com/whois/ ' + DOMAIN_NAME

# Файл для хранения предыдущего состояния
STATE_FILE = 'domain_state.txt'

def get_whois_info(domain):
    """Получает информацию о домене через WHOIS."""
    try:
        w = whois.whois(domain)
        return w
    except Exception as e:
        print(f"Ошибка при получении WHOIS данных: {e}")
        return None

def check_domain_free_status():
    """Проверяет, свободен ли домен через Domaintools."""
    try:
        response = requests.get(DOMAIN_TOOLS_URL, timeout=10)
        if "Domain is available" in response.text or "Domain is free" in response.text:
            return True
        elif "Domain is taken" in response.text or "Domain is registered" in response.text:
            return False
        else:
            print("Не удалось определить статус домена через Domaintools.")
            return None
    except Exception as e:
        print(f"Ошибка при проверке статуса домена: {e}")
        return None

def send_telegram_message(message):
    """Отправляет сообщение в Telegram."""
    url = f"https://api.telegram.org/bot {TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message
    }
    requests.post(url, data=payload)

def main():
    # Проверяем статус домена
    domain_free = check_domain_free_status()

    # Получаем данные WHOIS
    whois_data = get_whois_info(DOMAIN_NAME)
    expiry_date = None
    if whois_data:
        expiry_date = whois_data.get('registry_expiration_date', [])
        if not expiry_date:
            expiry_date = whois_data.get('expiration_date', [])
        if not expiry_date:
            expiry_date = whois_data.get('expires', [])
        if not expiry_date:
            expiry_date = "Не найдено"

    # Считываем предыдущее состояние из файла
    previous_state = {}
    try:
        with open(STATE_FILE, 'r') as f:
            for line in f:
                key, value = line.strip().split(':')
                previous_state[key] = value
    except FileNotFoundError:
        pass

    # Проверяем, изменилось ли состояние
    changed = False
    message = ""

    if domain_free is not None and domain_free != previous_state.get('free', 'unknown'):
        changed = True
        message += f"Статус домена '{DOMAIN_NAME}': {'Свободен' if domain_free else 'Занят'}\n"

    if expiry_date != previous_state.get('expiry', 'unknown'):
        changed = True
        message += f"Дата истечения регистрации: {expiry_date}\n"

    if changed:
        message += f"\nДополнительная информация: {WHOIS_URL}"
        send_telegram_message(message)

        # Обновляем файл состояния
        with open(STATE_FILE, 'w') as f:
            f.write(f"free:{domain_free}\n")
            f.write(f"expiry:{expiry_date}")

    # Вывод в консоль только при изменении
    if changed:
        print(message)

if __name__ == "__main__":
    main()