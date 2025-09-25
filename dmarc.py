# -----------------------------------------------------------
# программа получения и разбора отчетов DMARC
# из почтового ящика и отправки в телеграм
# 
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-

import os
import xml.etree.ElementTree as ET
import asyncio
from datetime import datetime, date
from imap_tools import MailBox, AND, A
from telegram import Bot
from telegram.error import TelegramError
from io import BytesIO
import gzip
import zipfile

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

# Конфигурация
#IMAP_SERVER = 'your_imap_server.com'
#IMAP_USERNAME = 'your_email@example.com'
#IMAP_PASSWORD = 'your_email_password'
#TELEGRAM_BOT_TOKEN = 'your_telegram_bot_token'
#TELEGRAM_CHAT_ID = 'your_telegram_chat_id'
DMARC_SENDER_EMAILS = ['noreply-dmarc-support@google.com', 'dmarc_support@corp.mail.ru', 'dmarcreport@microsoft.com','enterprise.protection.outlook.com']
DEBUG = True  # Режим отладки с дополнительной печатью


def debug_print(message):
    if DEBUG:
        print(f"[DEBUG][{datetime.now()}] {message}")


async def send_telegram(message, retries=3):
    """Отправка сообщения в Telegram с повторными попытками"""
    for attempt in range(retries):
        try:
            bot = Bot(token=TELEGRAM_BOT_TOKEN)
            await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)
            debug_print("Сообщение отправлено в Telegram")
            return True
        except TelegramError as e:
            debug_print(f"Ошибка отправки в Telegram (попытка {attempt + 1}/{retries}): {str(e)}")
            if attempt < retries - 1:
                await asyncio.sleep(5)
    return False


def parse_dmarc_xml(xml_content):
    """Парсинг XML отчета DMARC"""
    try:
        root = ET.fromstring(xml_content)
        report = {
            'org': root.find('.//report_metadata/org_name').text if root.find(
                './/report_metadata/org_name') is not None else 'Unknown',
            'email': root.find('.//report_metadata/email').text if root.find(
                './/report_metadata/email') is not None else 'Unknown',
            'domain': root.find('.//policy_published/domain').text if root.find(
                './/policy_published/domain') is not None else 'Unknown',
            'records': []
        }

        for record in root.findall('.//record'):
            rec = {
                'source_ip': record.find('row/source_ip').text if record.find(
                    'row/source_ip') is not None else 'Unknown',
                'count': int(record.find('row/count').text) if record.find('row/count') is not None else 0,
                'disposition': record.find('row/policy_evaluated/disposition').text if record.find(
                    'row/policy_evaluated/disposition') is not None else 'none',
                'dkim': record.find('row/policy_evaluated/dkim').text if record.find(
                    'row/policy_evaluated/dkim') is not None else 'none',
                'spf': record.find('row/policy_evaluated/spf').text if record.find(
                    'row/policy_evaluated/spf') is not None else 'none',
                'header_from': record.find('identifiers/header_from').text if record.find(
                    'identifiers/header_from') is not None else 'Unknown'
            }
            report['records'].append(rec)

        return report
    except Exception as e:
        debug_print(f"Ошибка парсинга XML: {str(e)}")
        return None


def process_attachment(attachment):
    """Обработка вложений (ZIP/GZ/XML)"""
    try:
        content = attachment.payload
        filename = attachment.filename.lower()

        if filename.endswith('.zip'):
            with zipfile.ZipFile(BytesIO(content)) as z:
                for fileinfo in z.infolist():
                    if fileinfo.filename.endswith('.xml'):
                        with z.open(fileinfo) as f:
                            return parse_dmarc_xml(f.read())

        elif filename.endswith('.gz'):
            with gzip.GzipFile(fileobj=BytesIO(content)) as gz:
                return parse_dmarc_xml(gz.read())

        elif filename.endswith('.xml'):
            return parse_dmarc_xml(content)

    except Exception as e:
        debug_print(f"Ошибка обработки вложения {filename}: {str(e)}")
    return None


async def check_dmarc_reports():
    """Проверка почты на DMARC-отчеты за сегодня"""
    debug_print("=== Начало работы скрипта ===")
    today = date.today()
    debug_print(f"Поиск писем за {today}")

    try:
        with MailBox(IMAP_SERVER).login(IMAP_USERNAME, IMAP_PASSWORD, initial_folder='INBOX') as mailbox:
            debug_print("Успешное подключение к почтовому ящику")

            # Список отправителей DMARC-отчетов
            dmarc_senders = [
                'dmarc_support@corp.mail.ru',
                'noreply-dmarc-support@google.com',
                'postmaster@mail.ru',
                'dmarc@google.com',
                'enterprise.protection.outlook.com',
                'dmarcreport@microsoft.com'
            ]

            found_reports = []

            # Получаем границы сегодняшнего дня
            today_start = datetime.combine(today, datetime.min.time())
            today_end = datetime.combine(today, datetime.max.time())

            # Поиск по каждому отправителю отдельно
            for sender in dmarc_senders:
                debug_print(f"Поиск писем от {sender} за сегодня...")
                for msg in mailbox.fetch(AND(from_=sender, date_gte=today_start.date())):
                    # Проверяем что письмо действительно сегодняшнее
                    msg_date = msg.date.replace(tzinfo=None) if msg.date.tzinfo else msg.date
                    if not (today_start <= msg_date <= today_end):
                        continue

                    if not msg.attachments:
                        continue

                    debug_print(f"Найдено письмо: {msg.date} {msg.from_} {msg.subject}")

                    for att in msg.attachments:
                        debug_print(f"Обработка вложения: {att.filename}")
                        report = process_attachment(att)
                        if report:
                            found_reports.append(report)
                            debug_print(f"Добавлен отчет для {report['domain']}")

            # Дополнительный поиск по ключевым словам в теме за сегодня
            for keyword in ['report', 'dmarc', 'feedback']:
                debug_print(f"Поиск писем с темой '{keyword}' за сегодня...")
                for msg in mailbox.fetch(AND(subject=keyword, date_gte=today_start.date())):
                    # Проверяем что письмо действительно сегодняшнее
                    msg_date = msg.date.replace(tzinfo=None) if msg.date.tzinfo else msg.date
                    if not (today_start <= msg_date <= today_end):
                        continue

                    if not msg.attachments:
                        continue

                    debug_print(f"Найдено письмо: {msg.date} {msg.from_} {msg.subject}")

                    for att in msg.attachments:
                        debug_print(f"Обработка вложения: {att.filename}")
                        report = process_attachment(att)
                        if report:
                            found_reports.append(report)
                            debug_print(f"Добавлен отчет для {report['domain']}")

            # Анализ найденных отчетов
            if not found_reports:
                report_msg = f"ℹ️ DMARC-отчеты за {today} не найдены"
            else:
                report_msg = f"📊 DMARC отчеты за {today}\n\n"
                domain_stats = {}

                for report in found_reports:
                    domain = report['domain']
                    if domain not in domain_stats:
                        domain_stats[domain] = {
                            'org': report['org'],
                            'total': 0,
                            'failed': 0,
                            'issues': []
                        }

                    for record in report['records']:
                        domain_stats[domain]['total'] += record['count']
                        if record['disposition'] != 'none' or record['dkim'] != 'pass' or record['spf'] != 'pass':
                            domain_stats[domain]['failed'] += record['count']
                            domain_stats[domain]['issues'].append(
                                f"• {record['count']} сообщений от {record['source_ip']}\n"
                                f"  DKIM: {record['dkim']}, SPF: {record['spf']}, Action: {record['disposition']}\n"
                                f"  From: {record['header_from']}"
                            )

                for domain, stats in domain_stats.items():
                    report_msg += f"=== {domain} ({stats['org']}) ===\n"
                    report_msg += f"Всего сообщений: {stats['total']}\n"
                    report_msg += f"Не прошедших проверку: {stats['failed']}\n"

                    if stats['failed'] > 0:
                        percent = (stats['failed'] / stats['total']) * 100
                        report_msg += f"Процент ошибок: {percent:.1f}%\n"
                        report_msg += "\nПроблемы:\n" + "\n".join(stats['issues']) + "\n\n"
                    else:
                        report_msg += "Все сообщения прошли проверки успешно\n\n"

            debug_print("\nИтоговый отчет:\n" + report_msg)
            await send_telegram(report_msg)

    except Exception as e:
        error_msg = f"❌ Критическая ошибка: {str(e)}"
        debug_print(error_msg)
        await send_telegram(error_msg)
    finally:
        debug_print("=== Скрипт завершил работу ===")


if __name__ == "__main__":
    asyncio.run(check_dmarc_reports())