# -----------------------------------------------------------
# программа 
#
# 
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-
from datetime import datetime, date
from imap_tools import MailBox, AND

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
IMAP_USERNAME = config['imap']['email']
IMAP_PASSWORD = config['imap']['password']
IMAP_SERVER = config['imap']['server']

# Получение настроек Telegram
TELEGRAM_BOT_TOKEN = config['telegram']['token']
TELEGRAM_CHAT_ID = config['telegram']['chat_id']

print(f"IMAP Server: {IMAP_SERVER}")
print(f"Telegram Chat ID: {TELEGRAM_CHAT_ID}")


# Конфигурация
#IMAP_SERVER = 'mail.nftk.ru'
#IMAP_USERNAME = 'your_email@nftk.ru'
#IMAP_PASSWORD = 'your_password'
DEBUG = True

def debug_print(message):
    if DEBUG:
        print(f"[DEBUG][{datetime.now()}] {message}")

def check_dmarc_reports():
    """Поиск DMARC-отчетов за сегодня"""
    debug_print("=== Начало работы скрипта ===")
    today = date.today()
    debug_print(f"Поиск писем за {today}")

    try:
        with MailBox(IMAP_SERVER).login(IMAP_USERNAME, IMAP_PASSWORD) as mailbox:
            debug_print("Успешное подключение к почтовому ящику")
            found_emails = []
            total_processed = 0

            # Ищем письма от DMARC-отправителей с вложениями
            for msg in mailbox.fetch():
                total_processed += 1
                try:
                    # Проверяем критерии
                    is_dmarc = any(x in msg.from_.lower() for x in ['dmarc', 'report'])
                    has_attachments = bool(msg.attachments)
                    is_today = msg.date.date() == today if msg.date else False

                    if is_dmarc and has_attachments and is_today:
                        found_emails.append({
                            'from': msg.from_,
                            'subject': msg.subject,
                            'date': msg.date.strftime('%Y-%m-%d %H:%M:%S'),
                            'attachments': [att.filename for att in msg.attachments]
                        })

                except Exception as e:
                    debug_print(f"Ошибка обработки письма (тема: {getattr(msg, 'subject', '?')}): {str(e)}")
                    continue

            # Вывод результатов
            debug_print(f"\nОбработано писем: {total_processed}")
            if found_emails:
                debug_print(f"Найдено DMARC-отчетов: {len(found_emails)}")
                for i, email in enumerate(found_emails, 1):
                    debug_print(f"\nОтчет #{i}:")
                    debug_print(f"От: {email['from']}")
                    debug_print(f"Тема: {email['subject']}")
                    debug_print(f"Дата: {email['date']}")
                    debug_print(f"Вложения: {', '.join(email['attachments'])}")
            else:
                debug_print("DMARC-отчеты за сегодня не найдены")

    except Exception as e:
        debug_print(f"Критическая ошибка: {str(e)}")
    finally:
        debug_print("=== Скрипт завершил работу ===")

if __name__ == "__main__":
    check_dmarc_reports()