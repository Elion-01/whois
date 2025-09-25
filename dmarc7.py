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
import json
from datetime import datetime, timedelta, timezone, date
from imap_tools import MailBox, AND
from telegram import Bot
from telegram.error import TelegramError
from io import BytesIO
import gzip
import zipfile
import traceback
import sqlite3
import ftplib
from configparser import ConfigParser
from ipaddress import ip_network, ip_address


# Регистрируем адаптеры для корректной работы с датами в SQLite
def adapt_date(date_val):
    """Адаптер для преобразования datetime.date в строку ISO формата"""
    return date_val.isoformat()


def convert_date(s):
    """Конвертер для преобразования строки в datetime.date"""
    return date.fromisoformat(s.decode())


sqlite3.register_adapter(date, adapt_date)
sqlite3.register_converter("date", convert_date)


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
    'enterprise.protection.outlook.com',
    'postmaster@yandex.ru',
    'dmarc@yahoo.com',
    'noreply@ru-metrics.com',
    'report@',
    'dmarc@'
]
FOLDERS_TO_SEARCH = ['INBOX']  # Только папка INBOX
DEBUG = True  # Режим отладки с дополнительной печатью
MAX_TELEGRAM_MESSAGE_LENGTH = 4096  # Максимальная длина сообщения в Telegram

# Константы для базы данных и FTP
DB_PATH = r"A:\db\dmarc.db"
DB_DIR = os.path.dirname(DB_PATH)
FTP_HOST = "192.168.50.49"
FTP_PORT = 20211
FTP_USER = "sqlite"
FTP_PASS = "Ss159263"
FTP_REMOTE_PATH = "/backup"

def check_ftp_connection():
    """Проверка подключения к FTP-серверу"""
    try:
        with ftplib.FTP() as ftp:
            ftp.connect(FTP_HOST, FTP_PORT)
            ftp.login(FTP_USER, FTP_PASS)
            ftp.set_pasv(True)
            debug_print("Успешное подключение к FTP-серверу")
            return True
    except Exception as e:
        debug_print(f"Ошибка подключения к FTP-серверу: {str(e)}")
        return False

# Функция загрузки описаний IP-адресов
def load_ip_descriptions():
    """Загрузка описаний IP-адресов из файла ip.txt"""
    ip_descriptions = {}
    try:
        if os.path.exists('ip.txt'):
            with open('ip.txt', 'r', encoding='utf-8') as f:
                data = json.load(f)

                for description, ips in data.items():
                    if isinstance(ips, str):
                        # Одиночный IP
                        ip_descriptions[ips] = description
                    elif isinstance(ips, list):
                        # Несколько IP для одного описания
                        for ip in ips:
                            ip_descriptions[ip] = description
            print(f"[INFO] Загружено {len(ip_descriptions)} описаний IP-адресов")
        else:
            print("[WARNING] Файл ip.txt не найден, расшифровка IP отключена")
    except Exception as e:
        print(f"[ERROR] Ошибка загрузки описаний IP: {str(e)}")
        traceback.print_exc()
    return ip_descriptions


# Загрузка IP-описаний при старте
IP_DESCRIPTIONS = load_ip_descriptions()


def debug_print(message):
    if DEBUG:
        print(f"[DEBUG][{datetime.now(timezone.utc)}] {message}")


def get_ip_description(ip):
    """Получение описания для IP-адреса с пометкой неизвестных как опасных"""
    # Прямое совпадение
    if ip in IP_DESCRIPTIONS:
        return IP_DESCRIPTIONS[ip]

    # Проверка без порта (если IP указан с портом)
    if ':' in ip:
        base_ip = ip.split(':')[0]
        if base_ip in IP_DESCRIPTIONS:
            return IP_DESCRIPTIONS[base_ip]

    # Помечаем неопознанные IP как потенциально опасные
    return "⚠️ неизвестно (потенциально опасный!)"


class DMARCDatabase:
    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.init_database()

    def init_database(self):
        """Инициализация базы данных"""
        # Создаем директорию для БД если ее нет
        if not os.path.exists(DB_DIR):
            os.makedirs(DB_DIR)
            debug_print(f"Создана директория для БД: {DB_DIR}")

        # Используем detect_types для корректной работы с датами
        with sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES) as conn:
            cursor = conn.cursor()

            # Создаем таблицу если она не существует
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS ip_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date DATE NOT NULL,
                    ip_address TEXT NOT NULL,
                    attempts INTEGER,
                    domains TEXT,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Создаем индексы для быстрого поиска
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_ip_date ON ip_records(ip_address, date)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_date ON ip_records(date)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_ip ON ip_records(ip_address)')

            conn.commit()

    def add_ip_record(self, date, ip_address, attempts, domains, description):
        """Добавление записи об IP-адресе"""
        if isinstance(domains, list):
            domains = ','.join(domains)

        # Используем detect_types для корректной работы с датами
        with sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES) as conn:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO ip_records (date, ip_address, attempts, domains, description) VALUES (?, ?, ?, ?, ?)',
                (date, ip_address, attempts, domains, description)
            )
            conn.commit()

    def get_ip_history(self, ip_address, days=30):
        """Получение истории для IP-адреса за указанное количество дней"""
        # Используем detect_types для корректной работы с датами
        with sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES) as conn:
            cursor = conn.cursor()
            cutoff_date = (datetime.now() - timedelta(days=days)).date()
            cursor.execute(
                'SELECT date, attempts, domains FROM ip_records WHERE ip_address = ? AND date >= ? ORDER BY date DESC',
                (ip_address, cutoff_date)
            )
            return cursor.fetchall()

    def check_subnet_activity(self, subnet_mask=24):
        """Проверка активности IP-адресов из одной подсети"""
        subnet_counts = {}

        # Используем detect_types для корректной работы с датами
        with sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES) as conn:
            cursor = conn.cursor()
            # Получаем все уникальные IP за последний месяц
            month_ago = (datetime.now() - timedelta(days=30)).date()
            cursor.execute(
                'SELECT DISTINCT ip_address FROM ip_records WHERE date >= ?',
                (month_ago,)
            )
            ips = [row[0] for row in cursor.fetchall()]

            # Группируем IP по подсетям
            for ip in ips:
                try:
                    # Определяем подсеть
                    network = ip_network(f"{ip}/{subnet_mask}", strict=False)
                    subnet = str(network)

                    if subnet not in subnet_counts:
                        subnet_counts[subnet] = 0
                    subnet_counts[subnet] += 1
                except ValueError:
                    # Пропускаем некорректные IP
                    continue

            # Возвращаем только подсети с более чем 1 IP
            return {subnet: count for subnet, count in subnet_counts.items() if count > 1}

    def backup_database(self):
        """Создание резервной копии базы данных на FTP"""
        try:
            # Подключаемся к FTP
            with ftplib.FTP() as ftp:
                ftp.connect(FTP_HOST, FTP_PORT)
                ftp.login(FTP_USER, FTP_PASS)
                ftp.set_pasv(True)  # Пассивный режим

                # Проверяем существование директории
                try:
                    ftp.cwd(FTP_REMOTE_PATH)
                except ftplib.error_perm:
                    # Если директории нет, пытаемся создать
                    try:
                        ftp.mkd(FTP_REMOTE_PATH)
                        ftp.cwd(FTP_REMOTE_PATH)
                        debug_print(f"Создана директория {FTP_REMOTE_PATH} на FTP-сервере")
                    except ftplib.error_perm as e:
                        debug_print(f"Не удалось создать директорию {FTP_REMOTE_PATH}: {str(e)}")
                        # Пытаемся использовать домашнюю директорию пользователя
                        try:
                            ftp.cwd("/")
                            debug_print("Используем корневую директорию FTP-сервера")
                        except:
                            debug_print("Не удалось перейти в корневую директорию FTP-сервера")
                            return False

                # Создаем имя файла с датой
                backup_name = f"dmarc_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"

                # Загружаем файл
                try:
                    with open(self.db_path, 'rb') as f:
                        ftp.storbinary(f"STOR {backup_name}", f)
                    debug_print(f"Резервная копия создана: {backup_name}")
                    return True
                except ftplib.error_perm as e:
                    debug_print(f"Ошибка загрузки файла на FTP: {str(e)}")
                    # Пробуем альтернативное имя файла
                    try:
                        backup_name_alt = f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
                        with open(self.db_path, 'rb') as f:
                            ftp.storbinary(f"STOR {backup_name_alt}", f)
                        debug_print(f"Резервная копия создана с альтернативным именем: {backup_name_alt}")
                        return True
                    except Exception as alt_e:
                        debug_print(f"Ошибка загрузки с альтернативным именем: {str(alt_e)}")
                        return False

        except Exception as e:
            debug_print(f"Ошибка создания резервной копии: {str(e)}")
            return False


# Создаем глобальный экземпляр базы данных
db = DMARCDatabase()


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

            # Находим auth_results в разных вариантах
            auth_results = record.find('auth_results')
            if auth_results is None:
                auth_results = record.find('.//auth_results')

            # Проверяем наличие обязательных элементов
            if row is None or identifiers is None or policy_evaluated is None:
                debug_print("Пропущена запись record из-за отсутствия элементов")
                continue

            # Инициализация детальных статусов
            dkim_detail = None
            spf_detail = None

            # Извлекаем детальные результаты проверок из auth_results
            if auth_results is not None:
                # DKIM детали
                dkim_elem = auth_results.find('dkim')
                if dkim_elem is not None:
                    dkim_detail = find_text(dkim_elem, 'result', 'none')

                # SPF детали
                spf_elem = auth_results.find('spf')
                if spf_elem is not None:
                    spf_detail = find_text(spf_elem, 'result', 'none')

            # Извлекаем данные с обработкой отсутствующих тегов
            rec = {
                'source_ip': find_text(row, 'source_ip', 'Unknown'),
                'count': int(find_text(row, 'count', '0')),
                'disposition': find_text(policy_evaluated, 'disposition', 'none'),
                # Используем детальные статусы если они есть, иначе из policy_evaluated
                'dkim': dkim_detail if dkim_detail else find_text(policy_evaluated, 'dkim', 'none'),
                'spf': spf_detail if spf_detail else find_text(policy_evaluated, 'spf', 'none'),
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


def decode_dmarc_status(status):
    """Расшифровка статусов DMARC (только для ошибочных состояний)"""
    status = status.lower()
    status_descriptions = {
        'fail': 'ошибка',  # Изменено с "неудача" на "ошибка"
        'neutral': 'нейтрально',
        'policy': 'политика',
        'temperror': 'временная ошибка',
        'permerror': 'постоянная ошибка',
        'softfail': 'мягкая неудача',
        'unknown': 'неизвестный статус',
        'quarantine': 'карантин',
        'reject': 'отклонено'
    }

    # Расшифровываем только ошибочные статусы
    if status in status_descriptions:
        return f"{status} (*{status_descriptions[status]}*)"
    return status


async def check_dmarc_reports():
    """Проверка почты на DMARC-отчеты"""
    debug_print("=== Начало работы скрипта ===")
    # Проверяем подключение к FTP
    ftp_available = check_ftp_connection()
    if not ftp_available:
        debug_print("FTP-сервер недоступен, резервное копирование будет пропущено")

    now_utc = datetime.now(timezone.utc)

    # Определяем период поиска в зависимости от наличия данных в БД
    # Используем detect_types для корректной работы с датами
    with sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) FROM ip_records')
        record_count = cursor.fetchone()[0]

    if record_count == 0:
        # Если БД пустая, анализируем все доступные письма
        start_utc = now_utc - timedelta(days=365)  # Год назад
        debug_print("БД пустая - анализируем все доступные письма")
    else:
        # Иначе анализируем только последние сутки
        start_utc = now_utc - timedelta(hours=24)
        debug_print("БД не пустая - анализируем письма за последние 24 часа")

    debug_print(f"Поиск писем за период: {format_datetime(start_utc)} - {format_datetime(now_utc)}")

    try:
        with MailBox(IMAP_SERVER).login(IMAP_USERNAME, IMAP_PASSWORD) as mailbox:
            debug_print("Успешное подключение к почтовому ящику")

            # Глобальные переменные для сбора данных
            found_reports = []
            problem_ips = {}
            encountered_errors = set()  # Для отслеживания встреченных типов ошибок
            dmarc_senders = [parse_email_address(email) for email in DMARC_SENDER_EMAILS]

            # Перебор всех указанных папок
            for folder_name in FOLDERS_TO_SEARCH:
                try:
                    mailbox.folder.set(folder_name)
                    debug_print(f"\n🔍 Поиск в папке: {folder_name}")
                except Exception as e:
                    debug_print(f"⚠️ Не удалось открыть папку {folder_name}: {str(e)}")
                    continue

                # 1. Поиск по официальным отправителям DMARC
                for sender in dmarc_senders:
                    debug_print(f"  Поиск писем от {sender}...")
                    # Используем фильтр без даты
                    for msg in mailbox.fetch(AND(from_=sender)):
                        # Преобразуем дату письма в UTC
                        if msg.date.tzinfo:
                            msg_date = msg.date.astimezone(timezone.utc)
                        else:
                            # Если нет информации о часовом поясе, считаем что UTC
                            msg_date = msg.date.replace(tzinfo=timezone.utc)

                        # Проверяем попадает ли письмо в расширенный диапазон поиска
                        if not (start_utc <= msg_date <= now_utc):
                            debug_print(f"    Письмо вне диапазона: {format_datetime(msg_date)}")
                            continue

                        if not msg.attachments:
                            debug_print(f"    Письмо без вложений пропущено")
                            continue

                        debug_print(f"    Найдено письмо: {format_datetime(msg_date)} {msg.from_} {msg.subject}")
                        for att in msg.attachments:
                            debug_print(f"      Обработка вложения: {att.filename}")
                            report = process_attachment(att)
                            if report:
                                # Нормализуем адрес отправителя
                                normalized_sender = parse_email_address(msg.from_)

                                # Добавляем информацию об отправителе в отчет
                                report['sender'] = normalized_sender
                                report['folder'] = folder_name  # Сохраняем папку для отладки
                                found_reports.append(report)
                                debug_print(f"      Добавлен отчет для {report['domain']} от {normalized_sender}")

                # 2. Расширенный поиск по ключевым словам (для неизвестных отправителей)
                for keyword in ['report', 'dmarc', 'feedback']:
                    debug_print(f"  Поиск писем с темой '{keyword}'...")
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
                            debug_print(f"    Письмо без вложений пропущено")
                            continue

                        debug_print(
                            f"    Найдено письмо: {format_datetime(msg_date)} {normalized_sender} {msg.subject}")
                        for att in msg.attachments:
                            report = process_attachment(att)
                            if report:
                                report['sender'] = normalized_sender
                                report['folder'] = folder_name  # Сохраняем папку для отладки
                                found_reports.append(report)
                                debug_print(f"      Добавлен отчет для {report['domain']} от {normalized_sender}")

            # Анализ найденных отчетов
            if not found_reports:
                report_msg = "ℹ️ DMARC-отчеты за последние 72 часа не найдены"
                debug_print(report_msg)
                await send_telegram(report_msg)
                return

            # Реальный период отчета - последние 24 часа
            report_period_start = now_utc - timedelta(hours=24)

            report_msg = f"📊 DMARC отчеты за последние 24 часа\n"
            report_msg += f"({format_datetime(report_period_start)} - {format_datetime(now_utc)})\n\n"
            report_msg += f"Найдено отчетов: {len(found_reports)}\n\n"

            # Создаем структуру для группировки по доменам
            domain_stats = {}

            for report in found_reports:
                domain = report['domain']
                sender = report['sender']

                # Инициализация структуры домена
                if domain not in domain_stats:
                    domain_stats[domain] = {
                        'total': 0,
                        'failed': 0,
                        'senders': {}
                    }

                # Инициализация структуры отправителя внутри домена
                if sender not in domain_stats[domain]['senders']:
                    domain_stats[domain]['senders'][sender] = {
                        'org': report['org'],
                        'total': 0,
                        'failed': 0,
                        'issues': []
                    }

                sender_stats = domain_stats[domain]['senders'][sender]

                # Обработка записей отчета
                for record in report['records']:
                    count = record['count']
                    domain_stats[domain]['total'] += count
                    sender_stats['total'] += count

                    # Проверка на проблемы
                    if record['disposition'] != 'none' or record['dkim'] != 'pass' or record['spf'] != 'pass':
                        domain_stats[domain]['failed'] += count
                        sender_stats['failed'] += count

                        # Получаем описание IP
                        ip_desc = get_ip_description(record['source_ip'])

                        # Сохраняем IP в базу данных
                        db.add_ip_record(
                            date=datetime.now().date(),
                            ip_address=record['source_ip'],
                            attempts=record['count'],
                            domains=[record['header_from']],
                            description=ip_desc
                        )

                        # Форматируем статусы - расшифровываем только ошибки
                        dkim_status = record['dkim'] if record['dkim'] == 'pass' else decode_dmarc_status(
                            record['dkim'])
                        spf_status = record['spf'] if record['spf'] == 'pass' else decode_dmarc_status(record['spf'])
                        disposition = record['disposition'] if record['disposition'] == 'none' else decode_dmarc_status(
                            record['disposition'])

                        # Сохраняем встреченные типы ошибок
                        if record['dkim'] != 'pass':
                            encountered_errors.add(record['dkim'])
                        if record['spf'] != 'pass':
                            encountered_errors.add(record['spf'])
                        if record['disposition'] != 'none':
                            encountered_errors.add(record['disposition'])

                        issue_msg = (
                            f"• {record['count']} сообщений от {record['source_ip']} ({ip_desc})\n"
                            f"  DKIM: {dkim_status}, SPF: {spf_status}, Action: {disposition}\n"
                            f"  From: {record['header_from']}"
                        )
                        sender_stats['issues'].append(issue_msg)

                        # Сбор проблемных IP
                        ip = record['source_ip']
                        if ip not in problem_ips:
                            problem_ips[ip] = {'count': 0, 'domains': set(), 'description': ip_desc}
                        problem_ips[ip]['count'] += count
                        problem_ips[ip]['domains'].add(domain)

            # Формирование отчета с группировкой по доменам
            for domain, stats in sorted(domain_stats.items()):
                report_msg += f"\n=== Домен: {domain} ===\n"
                report_msg += f"Всего сообщений: {stats['total']}\n"
                report_msg += f"Не прошедших проверку: {stats['failed']}\n"

                if stats['failed'] > 0:
                    percent = (stats['failed'] / stats['total']) * 100
                    report_msg += f"Процент ошибок: {percent:.1f}%\n"

                # Добавляем данные по отправителям внутри домена
                for sender, sender_data in sorted(stats['senders'].items()):
                    # Упрощаем отображаемое имя отправителя
                    display_sender = sender.split('@')[-1] if '@' in sender else sender

                    report_msg += f"\n  🔹 Сервис: {display_sender} ({sender_data['org']})\n"
                    report_msg += f"  Всего сообщений: {sender_data['total']}\n"
                    report_msg += f"  Не прошедших проверку: {sender_data['failed']}\n"

                    if sender_data['failed'] > 0:
                        report_msg += "  Проблемы:\n"
                        for issue in sender_data['issues']:
                            # Добавляем отступ для вложенных пунктов
                            indented_issue = issue.replace('\n', '\n    ')
                            report_msg += f"    {indented_issue}\n"

                report_msg += "\n" + "-" * 50 + "\n"

            # После анализа добавляем проверку истории IP из БД
            if problem_ips:
                report_msg += "\n🛑 Проблемные IP-адреса:\n"
                sorted_ips = sorted(problem_ips.items(), key=lambda x: x[1]['count'], reverse=True)

                for ip, data in sorted_ips:
                    # Получаем историю IP из БД
                    ip_history = db.get_ip_history(ip, 30)
                    total_attempts = sum(row[1] for row in ip_history)
                    last_date = ip_history[0][0] if ip_history else "нет данных"

                    # Форматируем вывод
                    description = data['description']
                    if "⚠️ неизвестно" in description:
                        ip_display = f"🚨 {ip} ({description})"
                    else:
                        ip_display = f"• {ip} ({description})"

                    domains = ', '.join(data['domains'])
                    report_msg += f"{ip_display}: {data['count']} попыток (всего за 30 дней: {total_attempts}, последний раз: {last_date}, домены: {domains})\n"

                    # Добавляем информацию о предыдущих случаях
                    if len(ip_history) > 1:
                        prev_dates = ", ".join(set(str(row[0]) for row in ip_history[1:6]))  # 5 последних дат
                        report_msg += f"  📅 Ранее замечен: {prev_dates}\n"
            else:
                report_msg += "\n✅ Проблемные IP-адреса не обнаружены\n"

            # Проверяем активность подсетей
            subnet_activity = db.check_subnet_activity()
            if subnet_activity:
                report_msg += "\n🔍 Обнаружена активность из одной подсети (возможная бот-сеть):\n"
                for subnet, count in subnet_activity.items():
                    report_msg += f"• Подсеть {subnet}: {count} уникальных IP\n"

            # Добавляем информацию о папках
            folders_used = set(r['folder'] for r in found_reports)
            report_msg += f"\n📂 Отчеты найдены в папках: {', '.join(folders_used)}\n"

            # Добавляем пояснительный раздел только для встреченных ошибок
            if encountered_errors:
                report_msg += "\n🔍 Расшифровка встреченных статусов ошибок:\n"
                error_descriptions = {
                    'fail': 'ошибка',
                    'neutral': 'нейтрально',
                    'policy': 'политика',
                    'temperror': 'временная ошибка (например, недоступность DNS-серверов)',
                    'permerror': 'постоянная ошибка (критическая проблема конфигурации)',
                    'softfail': 'мягкая неудача (сомнительный результат)',
                    'unknown': 'неизвестный статус',
                    'quarantine': 'карантин',
                    'reject': 'отклонено'
                }

                for error in sorted(encountered_errors):
                    error_lower = error.lower()
                    if error_lower in error_descriptions:
                        report_msg += f"• *{error}*: {error_descriptions[error_lower]}\n"
                    else:
                        report_msg += f"• *{error}*: статус без расшифровки\n"
            else:
                report_msg += "\n✅ Все проверки прошли без ошибок\n"

            debug_print("\nИтоговый отчет:\n" + report_msg)
            await send_telegram(report_msg)

    except Exception as e:
        error_msg = f"❌ Критическая ошибка: {str(e)}\n\n{traceback.format_exc()}"
        debug_print(error_msg)
        await send_telegram(error_msg[:4096])  # Ограничение Telegram на длину сообщения
    finally:
        # Создаем резервную копию БД только если FTP доступен
        if ftp_available:
            backup_result = db.backup_database()
            if backup_result:
                debug_print("Резервная копия БД успешно создана")
            else:
                debug_print("Ошибка создания резервной копии БД")
        else:
            debug_print("Резервное копирование пропущено (FTP недоступен)")

        debug_print("=== Скрипт завершил работу ===")


if __name__ == "__main__":
    asyncio.run(check_dmarc_reports())