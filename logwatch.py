# -----------------------------------------------------------
# программа получения и разбора отчетов postfix
# и отправки их в телеграм
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-


import re
import asyncio
from telegram import Bot
from telegram.error import TelegramError, RetryAfter
from imap_tools import MailBox, AND
from datetime import datetime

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
#IMAP_SERVER = 'your_imap_server.com'
#IMAP_USERNAME = 'your_email@example.com'
#IMAP_PASSWORD = 'your_email_password'
#TELEGRAM_BOT_TOKEN = 'your_telegram_bot_token'
#TELEGRAM_CHAT_ID = 'your_telegram_chat_id'
MAX_RETRIES = 3
RETRY_DELAY = 5
TIMEOUT = 30  # Таймаут выполнения в секундах


def fetch_latest_logwatch_email():
    """Получение последнего письма с логами"""
    try:
        with MailBox(IMAP_SERVER).login(IMAP_USERNAME, IMAP_PASSWORD) as mailbox:
            for msg in mailbox.fetch(AND(subject='Logwatch'), reverse=True, limit=1):
                if msg.text:
                    return msg.text
        return None
    except Exception as e:
        print(f"Ошибка при получении письма: {str(e)}")
        return None


def analyze_postfix_log(log_text):
    """Анализ логов Postfix"""
    report = {
        'status': 'OK',
        'issues': [],
        'stats': {}
    }

    if not log_text:
        report['issues'].append("Не удалось получить текст лога")
        report['status'] = 'ERROR'
        return report

    try:
        # Анализ статистики (как в предыдущих примерах)
        total_messages = re.search(r'(\d+)\s+Total messages scanned', log_text)
        if total_messages:
            report['stats']['total_messages'] = int(total_messages.group(1))

        # ... (остальной анализ логов)

    except Exception as e:
        report['issues'].append(f"Ошибка анализа: {str(e)}")
        report['status'] = 'ERROR'

    if report['issues']:
        report['status'] = 'WARNING' if report['status'] != 'ERROR' else 'ERROR'

    return report


async def send_telegram_message(bot, chat_id, text):
    """Отправка сообщения с повторными попытками"""
    for attempt in range(MAX_RETRIES):
        try:
            await bot.send_message(chat_id=chat_id, text=text)
            return True
        except RetryAfter as e:
            wait_time = e.retry_after + 1
            print(f"Лимит запросов. Ждем {wait_time} сек...")
            await asyncio.sleep(wait_time)
        except (TelegramError, asyncio.TimeoutError) as e:
            print(f"Ошибка отправки ({attempt + 1}/{MAX_RETRIES}): {str(e)}")
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY)
    return False


async def send_telegram_report(report):
    """Формирование и отправка отчета"""
    bot = Bot(token=TELEGRAM_BOT_TOKEN)

    message = f"{'✅' if report['status'] == 'OK' else '⚠️' if report['status'] == 'WARNING' else '❌'} Отчет Postfix\n"
    message += f"Статус: {report['status']}\n\n"

    if 'total_messages' in report['stats']:
        message += f"📨 Писем: {report['stats']['total_messages']}\n"
    if 'rejected' in report['stats']:
        message += f"❌ Отклонено: {report['stats']['rejected']}\n"

    if report['issues']:
        message += "\n⚠️ Проблемы:\n" + "\n".join([f"• {issue}" for issue in report['issues']])
    else:
        message += "\n🎉 Все системы работают нормально"

    return await send_telegram_message(bot, TELEGRAM_CHAT_ID, message)


async def main_async():
    """Основная асинхронная логика"""
    print(f"{datetime.now()} - Запуск мониторинга...")

    try:
        log_text = fetch_latest_logwatch_email()
        report = analyze_postfix_log(log_text)
        print(f"Отчет: {report}\n")


        success = await send_telegram_report(report)
        print("Отчет отправлен" if success else "Не удалось отправить отчет")

    except Exception as e:
        print(f"Ошибка: {str(e)}")
        try:
            bot = Bot(token=TELEGRAM_BOT_TOKEN)
            await send_telegram_message(bot, TELEGRAM_CHAT_ID, f"❌ Ошибка мониторинга: {str(e)}")
        except Exception as te:
            print(f"Не удалось отправить ошибку: {str(te)}")


async def run_with_timeout():
    """Запуск с таймаутом"""
    try:
        await asyncio.wait_for(main_async(), timeout=TIMEOUT)
    except asyncio.TimeoutError:
        print(f"Превышен таймаут ({TIMEOUT} сек)")
        try:
            bot = Bot(token=TELEGRAM_BOT_TOKEN)
            await send_telegram_message(bot, TELEGRAM_CHAT_ID, f"🕒 Мониторинг: превышен таймаут {TIMEOUT} сек")
        except Exception as e:
            print(f"Не удалось отправить timeout: {str(e)}")


def main():
    """Точка входа"""
    try:
        asyncio.run(run_with_timeout())
    except Exception as e:
        print(f"Фатальная ошибка: {str(e)}")


if __name__ == "__main__":
    main()