# -----------------------------------------------------------
# программа 
#
# 
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-

import imaplib
import email
from datetime import datetime
import telebot
import os
import re

from configparser import ConfigParser

def load_config_ini():
    config = ConfigParser()
    config.read('post.ini')
    return {
        'imap': dict(config['imap']),
        'telegram': dict(config['telegram'])
    }

# Пример использования
config = load_config_ini()

# Получение настроек IMAP
IMAP_EMAIL = config['imap']['email']
IMAP_PASSWORD = config['imap']['password']
IMAP_SERVER = config['imap']['server']

# Получение настроек Telegram
TG_TOKEN = config['telegram']['token']
TG_CHAT_ID = config['telegram']['chat_id']

print(f"IMAP Server: {IMAP_SERVER}")
print(f"Telegram Chat ID: {TG_CHAT_ID}")

# Подключение к Telegram
bot = telebot.TeleBot(TG_TOKEN)


def get_logwatch_email():
    """Получает последний Logwatch отчет за сегодня"""
    today = datetime.now().strftime('%d-%b-%Y')
    subject_filter = 'Logwatch for mail.nftk.ru (Linux)'

    with imaplib.IMAP4_SSL(IMAP_SERVER) as mail:
        mail.login(IMAP_EMAIL, IMAP_PASSWORD)
        mail.select('inbox')

        # Поиск писем за сегодня с нужной темой
        result, data = mail.search(None,
                                   f'(SENTSINCE {today} SUBJECT "{subject_filter}")')

        if not data[0]:
            return None

        # Берем последнее письмо
        latest_email_id = data[0].split()[-1]
        result, data = mail.fetch(latest_email_id, '(RFC822)')

        raw_email = data[0][1]
        return email.message_from_bytes(raw_email)


def parse_logwatch(content):
    """Парсит текст отчета Logwatch"""
    report = {
        'amavis': {'scanned': 0, 'passed': 0},
        'postfix': {'accepted': 0, 'rejected': 0},
        'disk': {}
    }

    # Пример парсинга (адаптируйте под ваш формат отчета)
    amavis_section = re.search(r'Amavisd-new.*?Total messages scanned.*?(\d+)',
                               content, re.DOTALL)
    if amavis_section:
        report['amavis']['scanned'] = int(amavis_section.group(1))

    # Добавьте парсинг остальных секций

    return report


def send_telegram_report(report):
    """Отправляет отчет в Telegram"""
    message = f"""
    📊 Logwatch Report {datetime.now().date()}
    -------------------------
    Amavis:
    - Scanned: {report['amavis']['scanned']}
    - Passed: {report['amavis']['passed']}

    Postfix:
    - Accepted: {report['postfix']['accepted']}
    - Rejected: {report['postfix']['rejected']}

    Диск:
    - Корень: {report['disk'].get('/', 'N/A')}
    """

    bot.send_message(TG_CHAT_ID, message)


def main():
    email_msg = get_logwatch_email()
    if not email_msg:
        print("Письма не найдены")
        return

    # Извлекаем текст письма
    content = ""
    for part in email_msg.walk():
        if part.get_content_type() == 'text/plain':
            content += part.get_payload(decode=True).decode('utf-8')

    # Парсим и отправляем
    report = parse_logwatch(content)
    send_telegram_report(report)


if __name__ == "__main__":
    main()