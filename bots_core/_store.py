"""Общая база двух ботов (книжки tg_identity и vk_identity): соединение и
поведение при сбое.

Принцип 5 (docs/architecture.md): общий слой не роняет бота. Если файл базы
недоступен, занят дольше срока или повреждён, вызов книжки не бросает
исключение: книжка работает по памяти процесса (то, что этот процесс уже
читал и писал), бот видит это по счётчику сбоев (`failures`) и пишет в итог
цикла `shared_store=unavailable`. Сбой пишется в лог не чаще раза в минуту, с
меткой [SHARED_STORE]; возврат к базе - одной строкой. После сбоя база минуту
(RETRY_SECONDS) не трогается: вызовы синхронные, и занятая база иначе держала
бы каждый на BUSY_SECONDS; отсюда и «не чаще раза в минуту» для строки. Схема после сбоя проверяется заново (файл могли
удалить или заменить).

Режим журнала - WAL (как у баз ботов, docs/backups.md): читатели не ждут
писателя. Ставится один раз на файл при первом соединении процесса.
"""
import logging
import os
import sqlite3
import time
from contextlib import contextmanager

logger = logging.getLogger(__name__)

SHARED_DIR = "/root/bots/shared"
BUSY_SECONDS = 5          # сколько ждать занятую базу; вызовы синхронные, дольше держать бота нельзя
RETRY_SECONDS = 60        # после сбоя база не трогается: каждый вызов иначе ждал бы BUSY_SECONDS;
                          # поэтому и строка сбоя в логе - не чаще раза в RETRY_SECONDS


class Store:
    """Одна база книжки: путь из переменной окружения (тесты подставляют
    свой файл) или BOTS_SHARED_DIR/<имя>; схема создаётся при первом
    соединении."""

    def __init__(self, name: str, env_var: str, schema: list):
        self.name = name
        self.env_var = env_var
        self.schema = schema
        self.failures = 0             # сколько вызовов ответила память, а не база (сбой или пауза после него)
        self.ok = True                # последний вызов дошёл до базы
        self._ready = set()           # пути, где уже проверены WAL и схема
        self._down_since = None
        self._retry_at = 0.0          # до этого времени (monotonic) - сразу память, без базы

    def path(self) -> str:
        return os.environ.get(self.env_var) or os.path.join(
            os.environ.get("BOTS_SHARED_DIR", SHARED_DIR), f"{self.name}.db")

    @contextmanager
    def connect(self):
        path = self.path()
        conn = sqlite3.connect(path, timeout=BUSY_SECONDS)
        try:
            if path not in self._ready:
                conn.execute("PRAGMA journal_mode=WAL")
                for sql in self.schema:
                    conn.execute(sql)
                conn.commit()
                self._ready.add(path)
            yield conn
            conn.commit()
        finally:
            conn.close()

    def run(self, operation: str, work, fallback):
        """work(conn) в базе; при сбое базы - fallback() по памяти процесса.
        После сбоя база RETRY_SECONDS не трогается: занятая или пропавшая база
        иначе держала бы синхронным ожиданием каждый вызов."""
        now = time.monotonic()
        if now < self._retry_at:
            self.failures += 1
            self.ok = False
            return fallback()
        try:
            with self.connect() as conn:
                result = work(conn)
        except sqlite3.Error as error:
            self.failures += 1
            self.ok = False
            now = time.monotonic()
            self._retry_at = now + RETRY_SECONDS
            # файл могли удалить или заменить (старый модуль создаёт его без
            # новых таблиц): при следующем соединении схема проверится заново
            self._ready.discard(self.path())
            if self._down_since is None:
                self._down_since = now
            logger.warning(f"[SHARED_STORE] {self.name} unavailable ({operation}): "
                           f"{type(error).__name__}: {error}; working from process memory")
            return fallback()
        self.ok = True
        if self._down_since is not None:
            logger.info(f"[SHARED_STORE] {self.name} available again after "
                        f"{time.monotonic() - self._down_since:.0f}s")
            self._down_since = None
        return result
