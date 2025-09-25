# -----------------------------------------------------------
# программа 
#
# 
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-
import sys

if __name__ == '__main__':
    if 'ssl' in sys.modules:
        del sys.modules['ssl']

import ssl
import socket
import configparser
from datetime import datetime, timezone
import requests
import time
from cryptography import x509
from cryptography.hazmat.backends import default_backend


def get_domains_from_config(config_path='ssl.ini'):
    """Чтение доменов и настроек из конфигурационного файла"""
    config = configparser.ConfigParser()
    config.read(config_path)

    domains = [domain for key, domain in config.items('domains')]
    telegram_cfg = {
        'token': config.get('telegram', 'token'),
        'chat_id': config.get('telegram', 'chat_id')
    }
    warning_days = config.getint('settings', 'warning_days', fallback=30)

    return domains, telegram_cfg, warning_days


def check_ssl_expiry(domain, port=443):
    """Проверка срока действия SSL-сертификата с использованием cryptography"""
    try:
        # Получаем сертификат в формате PEM
        cert_pem = ssl.get_server_certificate((domain, port))

        # Парсим сертификат с помощью cryptography
        cert = x509.load_pem_x509_certificate(cert_pem.encode(), default_backend())

        # Используем новый атрибут not_valid_after_utc вместо устаревшего not_valid_after
        expiry_date = cert.not_valid_after_utc

        now = datetime.now(timezone.utc)
        remaining = (expiry_date - now).days

        # Определяем статус сертификата
        valid = remaining > 0

        return {
            'domain': domain,
            'valid': valid,
            'expiry_date': expiry_date,
            'remaining_days': remaining,
            'error': None
        }

    except Exception as e:
        return {
            'domain': domain,
            'valid': False,
            'expiry_date': None,
            'remaining_days': -1,
            'error': str(e)
        }


def send_telegram_alert(message, token, chat_id):
    """Отправка сообщения в Telegram"""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        'chat_id': chat_id,
        'text': message,
        'parse_mode': 'HTML'
    }

    try:
        response = requests.post(url, data=payload, timeout=10)
        return response.status_code == 200
    except Exception as e:
        print(f"Ошибка отправки в Telegram: {e}")
        return False


def generate_report(results, warning_days):
    """Формирование отчета на основе результатов проверки"""
    valid_domains = []
    warning_domains = []
    expired_domains = []
    invalid_domains = []

    for res in results:
        if not res['valid'] and res['remaining_days'] < 0 and res['error'] is None:
            # Просроченные сертификаты (без ошибок подключения)
            expired_domains.append(res)
        elif not res['valid']:
            # Сертификаты с ошибками подключения
            invalid_domains.append(res)
        elif res['remaining_days'] <= warning_days:
            # Сертификаты, срок действия которых скоро истекает
            warning_domains.append(res)
        else:
            # Действительные сертификаты
            valid_domains.append(res)

    return valid_domains, warning_domains, expired_domains, invalid_domains


def main():
    # Загрузка конфигурации
    domains, telegram_cfg, warning_days = get_domains_from_config()

    # Проверка доменов
    results = []
    for domain in domains:
        print(f"Проверка {domain}...")
        result = check_ssl_expiry(domain)
        results.append(result)
        status = "🟢 Действителен" if result['valid'] else "🔴 Просрочен/Ошибка"
        print(f"Результат: {status}, Дней: {result['remaining_days']}")
        time.sleep(1)

    # Анализ результатов
    valid, warnings, expired, invalid = generate_report(results, warning_days)

    # Формирование сообщения
    message = "<b>📋 Отчет о SSL-сертификатах</b>\n\n"

    if expired:
        message += "🔴 <b>Просроченные сертификаты:</b>\n"
        for res in expired:
            expired_days = abs(res['remaining_days'])
            message += f"• {res['domain']}: истёк {expired_days} дней назад (с {res['expiry_date'].strftime('%d.%m.%Y')})\n"
        message += "\n"

    if invalid:
        message += "⚠️ <b>Не удалось проверить:</b>\n"
        for res in invalid:
            message += f"• {res['domain']}: {res['error']}\n"
        message += "\n"

    if warnings:
        message += "🟠 <b>Скоро истекают:</b>\n"
        for res in warnings:
            message += f"• {res['domain']}: {res['remaining_days']} дней (до {res['expiry_date'].strftime('%d.%m.%Y')})\n"
        message += "\n"

    if valid:
        message += "🟢 <b>Действительные сертификаты:</b>\n"
        for res in valid:
            message += f"• {res['domain']}: {res['remaining_days']} дней\n"

    # Отправка отчета в Telegram
    print("\nРезультаты проверки:\n" + message)
    send_telegram_alert(message, telegram_cfg['token'], telegram_cfg['chat_id'])


if __name__ == "__main__":
    main()