# -----------------------------------------------------------
# программа 
#
# 
# (C) 2025 Juriy Shmakov, Russia, Neftekamsk
# Released under. GNU Public License (GPL)
# email	Juriy.Shmakov@gmail.com
# -----------------------------------------------------------
# -*- coding: utf-8 -*-
from telebot import TeleBot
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


# Загрузка токена и ID чата из конфига
TG_TOKEN = config['telegram']['token']
TG_CHAT_ID = config['telegram']['chat_id']

# Создание бота
bot = TeleBot(TG_TOKEN)

# Отправка сообщения
try:
    bot.send_message(chat_id=TG_CHAT_ID, text="Тестовое сообщение", parse_mode='Markdown')
    print("Сообщение отправлено!")
except Exception as e:
    print("Ошибка:", e)