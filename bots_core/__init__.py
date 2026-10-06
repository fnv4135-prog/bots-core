"""Общее ядро новостных ботов (max_parser, news_parser).

Что здесь: то, что у ботов одинаково - редакционная политика
(docs/editorial_policy.md), очистка текста постов, ИИ-фильтр. Что не здесь:
база, очереди, расписание, города и регионы, выбор модели - это у каждого
бота своё и передаётся в ядро на вход.
"""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("bots-core")
except PackageNotFoundError:          # запуск из исходников без установки
    __version__ = "0.0.0+source"
