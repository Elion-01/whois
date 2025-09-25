# -----------------------------------------------------------
# программа получения и разбора отчетов postfix
# и отправки их в телеграм
#
# 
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


config = load_config_ini()
IMAP_USERNAME = config['imap']['email']
IMAP_PASSWORD = config['imap']['password']
IMAP_SERVER = config['imap']['server']
TELEGRAM_BOT_TOKEN = config['telegram']['token']
TELEGRAM_CHAT_ID = config['telegram']['chat_id']

MAX_RETRIES = 3
RETRY_DELAY = 5
TIMEOUT = 30


# ВОССТАНОВЛЕННАЯ ФУНКЦИЯ ДЛЯ ПОЛУЧЕНИЯ ПОЧТЫ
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


def parse_logwatch_sections(log_text):
    """Разбивает отчет на секции по заголовкам"""
    sections = {}
    current_section = None
    lines = log_text.splitlines()

    for line in lines:
        stripped = line.strip()
        # Определяем начало секции
        if stripped.startswith('---------------------'):
            if 'Begin' in stripped:
                section_name = re.search(r'[-]+\s+(.*?)\s+Begin', stripped)
                if section_name:
                    current_section = section_name.group(1).strip()
                    sections[current_section] = []
            elif 'End' in stripped:
                current_section = None
        elif current_section:
            sections[current_section].append(stripped)

    return sections


def analyze_amavisd_section(lines):
    """Анализирует секцию Amavisd"""
    report = {'status': 'OK', 'issues': []}
    text = "\n".join(lines)

    # Блокированные письма
    if 'Blocked' in text:
        blocked = re.search(r'(\d+)\s+Blocked', text)
        if blocked and int(blocked.group(1)) > 0:
            report['issues'].append(f"🚫 Заблокировано писем: {blocked.group(1)}")
            report['status'] = 'WARNING'

    # Пропущенный спам
    spam_passed = re.search(r'(\d+)\s+Spam passed', text)
    if spam_passed and int(spam_passed.group(1)) > 0:
        report['issues'].append(f"⚠️ Пропущено спама: {spam_passed.group(1)}")
        report['status'] = 'WARNING'

    return report


def analyze_httpd_section(lines):
    """Анализирует секцию HTTPD"""
    report = {'status': 'OK', 'issues': []}
    text = "\n".join(lines)

    # Ошибки 500/503
    errors_500 = re.findall(r'500 Internal Server Error\s+([^:]+):\s+(\d+)', text)
    for error, count in errors_500:
        report['issues'].append(f"❌ HTTP 500: {error} ({count} раз)")
        report['status'] = 'ERROR'

    errors_503 = re.findall(r'503 Service Unavailable\s+([^:]+):\s+(\d+)', text)
    for error, count in errors_503:
        report['issues'].append(f"⚠️ HTTP 503: {error} ({count} раз)")
        report['status'] = 'WARNING' if report['status'] != 'ERROR' else 'ERROR'

    return report


def analyze_postfix_section(lines):
    """Анализирует секцию Postfix"""
    report = {'status': 'OK', 'issues': []}
    text = "\n".join(lines)

    # TLS SNI ошибки
    sni_errors = re.findall(r'TLS SNI (\S+).*?not matched', text)
    if sni_errors:
        domains = ", ".join(set(sni_errors))
        report['issues'].append(f"🔐 Ошибки TLS SNI: {len(sni_errors)} (домены: {domains})")
        report['status'] = 'WARNING'

    # Отклоненные письма
    rejects_5xx = re.search(r'(\d+)\s+5xx Reject', text)
    if rejects_5xx and int(rejects_5xx.group(1)) > 0:
        report['issues'].append(f"✉️ Отклонено писем (5xx): {rejects_5xx.group(1)}")
        report['status'] = 'WARNING'

    # FCRDNS ошибки
    fcrdns = re.search(r'(\d+)\s+Hostname verification errors \(FCRDNS\)', text)
    if fcrdns and int(fcrdns.group(1)) > 0:
        report['issues'].append(f"🌐 Ошибки FCRDNS: {fcrdns.group(1)}")
        report['status'] = 'WARNING'

    # Устаревшие базы данных
    old_db = re.search(r'(\d+)\s+\*Warning: Database is older than source file', text)
    if old_db and int(old_db.group(1)) > 0:
        report['issues'].append(f"🗃️ Устаревшие БД: {old_db.group(1)}")
        report['status'] = 'WARNING'

    return report


def analyze_sudo_section(lines):
    """Анализирует секцию Sudo"""
    report = {'status': 'OK', 'issues': []}
    text = "\n".join(lines)

    # Команды, выполняемые через sudo
    commands = re.findall(r'(\w+)\s+=>\s+(\w+).*?\/usr\/bin\/(\w+)', text)
    for user, target, cmd in commands:
        if cmd != 'certbot':  # Исключаем безопасные команды
            report['issues'].append(f"🛡️ Sudo: {user} -> {target} ({cmd})")
            report['status'] = 'WARNING'

    return report


def analyze_logwatch_report(log_text):
    """Анализирует полный отчет Logwatch"""
    report = {
        'status': 'OK',
        'issues': [],
        'sections': {}
    }

    if not log_text:
        report['issues'].append("❌ Не удалось получить текст лога")
        report['status'] = 'ERROR'
        return report

    try:
        sections = parse_logwatch_sections(log_text)

        # Анализ ключевых секций
        key_sections = {
            'Amavisd-new': analyze_amavisd_section,
            'httpd': analyze_httpd_section,
            'Postfix': analyze_postfix_section,
            'Sudo (secure-log)': analyze_sudo_section
        }

        for name, analyzer in key_sections.items():
            if name in sections:
                section_report = analyzer(sections[name])
                report['sections'][name] = section_report
                if section_report['status'] != 'OK':
                    # Повышаем статус всего отчета при обнаружении проблем
                    if report['status'] == 'OK':
                        report['status'] = section_report['status']
                    elif report['status'] == 'WARNING' and section_report['status'] == 'ERROR':
                        report['status'] = 'ERROR'
                    report['issues'].extend(section_report['issues'])

        # Проверка на отсутствие проблем
        if report['status'] == 'OK' and not report['issues']:
            report['issues'].append("✅ Все системы работают нормально")

    except Exception as e:
        report['issues'].append(f"❌ Ошибка анализа: {str(e)}")
        report['status'] = 'ERROR'

    return report


async def send_telegram_message(bot, chat_id, text):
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
    bot = Bot(token=TELEGRAM_BOT_TOKEN)

    # Формируем сообщение
    emoji = "✅" if report['status'] == 'OK' else "⚠️" if report['status'] == 'WARNING' else "❌"
    message = f"{emoji} Отчет сервера mail.nftk.ru\n"
    message += f"Статус: {report['status']}\n\n"

    # Добавляем проблемы
    if report['issues']:
        message += "🔍 Обнаруженные проблемы:\n" + "\n".join([f"• {issue}" for issue in report['issues']])

    return await send_telegram_message(bot, TELEGRAM_CHAT_ID, message)


async def main_async():
    print(f"{datetime.now()} - Запуск мониторинга...")
    try:
        log_text = fetch_latest_logwatch_email()  # Теперь функция определена
        if not log_text:
            print("Не удалось получить отчет из почты")
            return

        report = analyze_logwatch_report(log_text)
        print(f"Статус отчета: {report['status']}")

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
    try:
        asyncio.run(run_with_timeout())
    except Exception as e:
        print(f"Фатальная ошибка: {str(e)}")


if __name__ == "__main__":
    main()