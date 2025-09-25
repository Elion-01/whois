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
from datetime import datetime, timedelta, timezone
from imap_tools import MailBox, AND
from telegram import Bot
from telegram.error import TelegramError
from io import BytesIO
import gzip
import zipfile
import traceback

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
DMARC_SENDER_EMAILS = [
    'noreply-dmarc-support@google.com',
    'dmarc_support@corp.mail.ru',
    'dmarcreport@microsoft.com',
    'enterprise.protection.outlook.com'
]
DEBUG = True  # Режим отладки с дополнительной печатью
MAX_TELEGRAM_MESSAGE_LENGTH = 4096  # Максимальная длина сообщения в Telegram


def debug_print(message):
    if DEBUG:
        print(f"[DEBUG][{datetime.now(timezone.utc)}] {message}")

async def send_telegram(message, retries=3):
    """Отправка сообщения в Telegram с повторными попытками и разбиением длинных сообщений"""

    async def _send_single_chunk(chunk):
        """Внутренняя функция для отправки одного фрагмента"""
        for attempt in range(retries):
            try:
                bot = Bot(token=TELEGRAM_BOT_TOKEN)
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=chunk)
                debug_print(f"Отправлен фрагмент ({len(chunk)} символов)")
                return True
            except TelegramError as e:
                debug_print(f"Ошибка отправки (попытка {attempt + 1}/{retries}): {str(e)}")
                if attempt < retries - 1:
                    await asyncio.sleep(5)
        return False

    # Если сообщение короткое - отправляем как есть
    if len(message) <= MAX_TELEGRAM_MESSAGE_LENGTH:
        return await _send_single_chunk(message)

    # Разбиваем длинное сообщение на части по 4000 символов (с запасом)
    CHUNK_SIZE = 4000
    chunks = []
    start = 0
    while start < len(message):
        end = start + CHUNK_SIZE
        chunks.append(message[start:end])
        start = end

    total_chunks = len(chunks)
    debug_print(f"Сообщение разбито на {total_chunks} частей")

    # Отправляем информационное сообщение о разбиении
    info_sent = await _send_single_chunk(f"⚠️ Сообщение слишком длинное. Отправляю {total_chunks} частей...")

    # Отправляем все части последовательно
    success = True
    for i, chunk in enumerate(chunks):
        # Формируем заголовок для части
        chunk_msg = f"📋 Часть {i + 1}/{total_chunks}:\n{chunk}"

        # Проверяем длину части с заголовком
        if len(chunk_msg) > MAX_TELEGRAM_MESSAGE_LENGTH:
            # Если заголовок сделал часть слишком длинной - обрезаем
            chunk_msg = chunk_msg[:MAX_TELEGRAM_MESSAGE_LENGTH]

        # Отправляем часть
        chunk_success = await _send_single_chunk(chunk_msg)
        success = success and chunk_success

    return success


def parse_email_address(addr_str):
    """Нормализация email-адреса"""
    # Удаляем угловые скобки и лишние пробелы
    addr = addr_str.strip()
    if addr.startswith('<') and addr.endswith('>'):
        addr = addr[1:-1]

    # Удаляем двойные кавычки
    addr = addr.replace('"', '')

    # Приводим к нижнему регистру
    return addr.strip().lower()


def parse_dmarc_xml(xml_content):
    """Парсинг XML отчета DMARC с поддержкой различных структур"""
    try:
        # Удаляем все известные объявления пространств имен
        cleaned_xml = xml_content
        namespaces = [
            b'xmlns="http://www.w3.org/2001/XMLSchema"',
            b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
            b'xmlns:xsd="http://www.w3.org/2001/XMLSchema"',
            b'xmlns="http://www.dmarc.org/schemas/dmarc-aggregate-report-1.0"'
        ]

        for ns in namespaces:
            cleaned_xml = cleaned_xml.replace(ns, b'')

        root = ET.fromstring(cleaned_xml)

        # Функция для безопасного извлечения текста
        def find_text(element, path, default='Unknown'):
            if element is None:
                return default

            elem = element.find(path)
            if elem is not None and elem.text is not None:
                return elem.text.strip()
            return default

        # Определяем корневые элементы в зависимости от структуры
        report_metadata = root.find('report_metadata')
        if report_metadata is None:
            report_metadata = root.find('.//report_metadata')

        policy_published = root.find('policy_published')
        if policy_published is None:
            policy_published = root.find('.//policy_published')

        if report_metadata is None or policy_published is None:
            debug_print("Неверная структура XML отчета: отсутствуют основные элементы")
            return None

        # Основная информация об отчете
        report = {
            'org': find_text(report_metadata, 'org_name'),
            'email': find_text(report_metadata, 'email'),
            'domain': find_text(policy_published, 'domain'),
            'records': []
        }

        # Находим все записи record в разных вариантах структуры
        records = root.findall('record')
        if not records:
            records = root.findall('.//record')

        for record in records:
            # Вариант 1: структура Google (row как прямой потомок)
            row = record.find('row')
            if row is None:
                # Вариант 2: структура Microsoft (row внутри record)
                row = record

            identifiers = record.find('identifiers')
            if identifiers is None:
                identifiers = record.find('.//identifiers')

            # Находим policy_evaluated в разных вариантах
            policy_evaluated = None
            if row is not None:
                policy_evaluated = row.find('policy_evaluated')
                if policy_evaluated is None:
                    policy_evaluated = row.find('.//policy_evaluated')

            # Проверяем наличие обязательных элементов
            if row is None or identifiers is None or policy_evaluated is None:
                debug_print("Пропущена запись record из-за отсутствия элементов")
                continue

            # Извлекаем данные с обработкой отсутствующих тегов
            rec = {
                'source_ip': find_text(row, 'source_ip', 'Unknown'),
                'count': int(find_text(row, 'count', '0')),
                'disposition': find_text(policy_evaluated, 'disposition', 'none'),
                'dkim': find_text(policy_evaluated, 'dkim', 'none'),
                'spf': find_text(policy_evaluated, 'spf', 'none'),
                'header_from': find_text(identifiers, 'header_from', 'Unknown')
            }

            # Логирование для отладки
            debug_print(f"Добавлена запись: {rec['source_ip']} - {rec['count']} сообщений")
            report['records'].append(rec)

        debug_print(f"Успешно распарсен отчет: {report['org']} для {report['domain']}")
        return report

    except ET.ParseError as pe:
        debug_print(f"Ошибка разбора XML: {str(pe)}")
        return None
    except Exception as e:
        debug_print(f"Критическая ошибка парсинга XML: {str(e)}")
        traceback.print_exc()
        return None


def process_attachment(attachment):
    """Обработка вложений (ZIP/GZ/XML) с улучшенной поддержкой имен файлов"""
    try:
        content = attachment.payload
        filename = attachment.filename
        debug_print(f"Обработка вложения: {filename}")

        # Приводим имя файла к нижнему регистру для проверки
        filename_lower = filename.lower()

        # Улучшенное распознавание ZIP-архивов
        if filename_lower.endswith('.zip') or '.zip' in filename_lower:
            try:
                with zipfile.ZipFile(BytesIO(content)) as z:
                    for fileinfo in z.infolist():
                        fname = fileinfo.filename.lower()
                        if fname.endswith('.xml'):
                            with z.open(fileinfo) as f:
                                xml_data = f.read()
                                report = parse_dmarc_xml(xml_data)
                                if report:
                                    debug_print(f"Найден XML в ZIP: {fileinfo.filename}")
                                    return report
            except zipfile.BadZipFile as zbe:
                debug_print(f"Ошибка обработки ZIP-архива: {str(zbe)}")
                # Пробуем обработать как XML напрямую
                try:
                    return parse_dmarc_xml(content)
                except:
                    pass

        # Улучшенное распознавание GZ-архивов
        elif filename_lower.endswith('.gz') or '.gz' in filename_lower or filename_lower.endswith('.gzip'):
            try:
                with gzip.GzipFile(fileobj=BytesIO(content)) as gz:
                    xml_data = gz.read()
                    return parse_dmarc_xml(xml_data)
            except gzip.BadGzipFile as gze:
                debug_print(f"Ошибка обработки GZ-архива: {str(gze)}")
                # Пробуем обработать как обычный XML
                try:
                    return parse_dmarc_xml(content)
                except:
                    pass

        # Обработка XML-файлов
        elif filename_lower.endswith('.xml') or '.xml' in filename_lower:
            return parse_dmarc_xml(content)

        # Попытка автоматического определения формата
        else:
            # Пробуем распознать как ZIP по сигнатуре
            if len(content) > 4 and content[:4] == b'PK\x03\x04':
                try:
                    with zipfile.ZipFile(BytesIO(content)) as z:
                        for fileinfo in z.infolist():
                            if fileinfo.filename.lower().endswith('.xml'):
                                with z.open(fileinfo) as f:
                                    return parse_dmarc_xml(f.read())
                except zipfile.BadZipFile:
                    pass

            # Пробуем распознать как GZIP по сигнатуре
            if len(content) > 2 and content[:2] == b'\x1f\x8b':
                try:
                    with gzip.GzipFile(fileobj=BytesIO(content)) as gz:
                        return parse_dmarc_xml(gz.read())
                except gzip.BadGzipFile:
                    pass

            # Пробуем обработать как XML напрямую
            try:
                return parse_dmarc_xml(content)
            except ET.ParseError:
                pass

        debug_print(f"Не удалось обработать вложение: {filename}")

    except Exception as e:
        debug_print(f"Ошибка обработки вложения {filename}: {str(e)}")
        traceback.print_exc()
    return None


def format_datetime(dt):
    """Форматирование даты-времени для отображения"""
    return dt.strftime('%Y-%m-%d %H:%M:%S UTC')


# ... (остальной код без изменений до функции check_dmarc_reports) ...

# ... (начало скрипта без изменений) ...

async def check_dmarc_reports():
    """Проверка почты на DMARC-отчеты за последние 24 часа"""
    debug_print("=== Начало работы скрипта ===")
    now_utc = datetime.now(timezone.utc)
    # Расширяем диапазон поиска до 48 часов для покрытия всех часовых поясов
    start_utc = now_utc - timedelta(hours=48)

    debug_print(f"Поиск писем за период: {format_datetime(start_utc)} - {format_datetime(now_utc)}")

    try:
        with MailBox(IMAP_SERVER).login(IMAP_USERNAME, IMAP_PASSWORD, initial_folder='INBOX') as mailbox:
            debug_print("Успешное подключение к почтовому ящику")
            found_reports = []

            # Глобальный словарь для проблемных IP
            problem_ips = {}

            # Используем глобальный список отправителей
            dmarc_senders = [parse_email_address(email) for email in DMARC_SENDER_EMAILS + ['postmaster@mail.ru']]

            # 1. Поиск по официальным отправителям DMARC
            for sender in dmarc_senders:
                debug_print(f"Поиск писем от {sender} за последние 48 часов...")
                # Используем фильтр без даты, так как date_gte не работает с datetime
                for msg in mailbox.fetch(AND(from_=sender)):
                    # Преобразуем дату письма в UTC
                    if msg.date.tzinfo:
                        msg_date = msg.date.astimezone(timezone.utc)
                    else:
                        # Если нет информации о часовом поясе, считаем что UTC
                        msg_date = msg.date.replace(tzinfo=timezone.utc)

                    # Проверяем попадает ли письмо в расширенный диапазон поиска
                    if not (start_utc <= msg_date <= now_utc):
                        debug_print(f"Письмо от {sender} вне диапазона: {format_datetime(msg_date)}")
                        continue

                    if not msg.attachments:
                        debug_print(f"Письмо от {sender} без вложений пропущено")
                        continue

                    debug_print(f"Найдено письмо: {format_datetime(msg_date)} {msg.from_} {msg.subject}")
                    for att in msg.attachments:
                        debug_print(f"Обработка вложения: {att.filename}")
                        report = process_attachment(att)
                        if report:
                            # Нормализуем адрес отправителя
                            normalized_sender = parse_email_address(msg.from_)

                            # Добавляем информацию об отправителе в отчет
                            report['sender'] = normalized_sender
                            found_reports.append(report)
                            debug_print(f"Добавлен отчет для {report['domain']} от {normalized_sender}")

            # 2. Расширенный поиск по ключевым словам (для неизвестных отправителей)
            for keyword in ['report', 'dmarc', 'feedback']:
                debug_print(f"Поиск писем с темой '{keyword}' за последние 48 часов...")
                # Используем фильтр без даты
                for msg in mailbox.fetch(AND(subject=keyword)):
                    # Преобразуем дату письма в UTC
                    if msg.date.tzinfo:
                        msg_date = msg.date.astimezone(timezone.utc)
                    else:
                        msg_date = msg.date.replace(tzinfo=timezone.utc)

                    # Проверяем попадает ли письмо в расширенный диапазон поиска
                    if not (start_utc <= msg_date <= now_utc):
                        continue

                    # Нормализуем адрес отправителя
                    normalized_sender = parse_email_address(msg.from_)

                    # Пропускаем уже обработанных отправителей
                    if normalized_sender in dmarc_senders:
                        continue

                    if not msg.attachments:
                        debug_print(f"Письмо с темой '{keyword}' без вложений пропущено")
                        continue

                    debug_print(f"Найдено письмо: {format_datetime(msg_date)} {normalized_sender} {msg.subject}")
                    for att in msg.attachments:
                        report = process_attachment(att)
                        if report:
                            report['sender'] = normalized_sender
                            found_reports.append(report)
                            debug_print(f"Добавлен отчет для {report['domain']} от {normalized_sender}")

            # Анализ найденных отчетов
            if not found_reports:
                report_msg = "ℹ️ DMARC-отчеты за последние 24 часа не найдены"
            else:
                # Реальный период отчета - последние 24 часа
                report_period_start = now_utc - timedelta(hours=24)

                report_msg = f"📊 DMARC отчеты за последние 24 часа\n"
                report_msg += f"({format_datetime(report_period_start)} - {format_datetime(now_utc)})\n\n"

                # Группируем отчеты по домену и отправителю
                report_stats = {}

                for report in found_reports:
                    key = (report['domain'], report['sender'])
                    if key not in report_stats:
                        report_stats[key] = {
                            'org': report['org'],
                            'total': 0,
                            'failed': 0,
                            'issues': []
                        }

                    for record in report['records']:
                        report_stats[key]['total'] += record['count']

                        # Проверяем наличие проблем
                        if record['disposition'] != 'none' or record['dkim'] != 'pass' or record['spf'] != 'pass':
                            report_stats[key]['failed'] += record['count']
                            report_stats[key]['issues'].append(
                                f"• {record['count']} сообщений от {record['source_ip']}\n"
                                f"  DKIM: {record['dkim']}, SPF: {record['spf']}, Action: {record['disposition']}\n"
                                f"  From: {record['header_from']}"
                            )

                            # Собираем информацию о проблемных IP
                            ip = record['source_ip']
                            if ip not in problem_ips:
                                problem_ips[ip] = {'count': 0, 'domains': set()}
                            problem_ips[ip]['count'] += record['count']
                            problem_ips[ip]['domains'].add(report['domain'])

                # Сортируем отчеты по домену и отправителю
                sorted_keys = sorted(report_stats.keys(), key=lambda x: (x[0], x[1]))

                for key in sorted_keys:
                    domain, sender = key
                    stats = report_stats[key]

                    # Упрощаем отображаемое имя отправителя
                    display_sender = sender
                    if '@' in sender:
                        display_sender = sender.split('@', 1)[1]

                    report_msg += f"=== {domain} ({stats['org']}) [Отправитель: {display_sender}] ===\n"
                    report_msg += f"Всего сообщений: {stats['total']}\n"
                    report_msg += f"Не прошедших проверку: {stats['failed']}\n"

                    if stats['failed'] > 0:
                        percent = (stats['failed'] / stats['total']) * 100
                        report_msg += f"Процент ошибок: {percent:.1f}%\n"
                        if stats['issues']:
                            report_msg += "\nПроблемы:\n" + "\n".join(stats['issues']) + "\n\n"
                    else:
                        report_msg += "✅ Все сообщения прошли проверки успешно\n\n"

                # Добавляем секцию с проблемными IP
                if problem_ips:
                    report_msg += "\n🛑 Проблемные IP-адреса и количество попыток:\n"
                    # Сортируем по количеству попыток (по убыванию)
                    sorted_ips = sorted(problem_ips.items(), key=lambda x: x[1]['count'], reverse=True)
                    for ip, data in sorted_ips:
                        domains = ', '.join(data['domains'])
                        report_msg += f"• {ip}: {data['count']} попыток (домены: {domains})\n"
                else:
                    report_msg += "\n✅ Проблемные IP-адреса не обнаружены\n"

            debug_print("\nИтоговый отчет:\n" + report_msg)
            await send_telegram(report_msg)

    except Exception as e:
        error_msg = f"❌ Критическая ошибка: {str(e)}\n\n{traceback.format_exc()}"
        debug_print(error_msg)
        await send_telegram(error_msg)  # Ограничение Telegram на длину сообщения
    finally:
        debug_print("=== Скрипт завершил работу ===")



if __name__ == "__main__":
    asyncio.run(check_dmarc_reports())