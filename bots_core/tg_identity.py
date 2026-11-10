"""Общая книжка каналов Telegram для news_parser и max_parser (с v0.6.0 - в
ядре; до этого /root/bots/shared/tg_identity.py вне git, max_parser #8,
news_parser #10).

Оба бота читают Telegram с одного аккаунта (один номер телефона), поэтому
access_hash, полученный одним, годится и другому: поиск канала по имени
(ResolveUsername, дорогой и ограниченный Telegram) делается один раз на оба
бота, а паузы после FloodWait видят оба.

Таблицы (файл и схема - те же, что до переноса; бот на старом модуле
работает с тем же файлом):
  identities     - имя канала -> (peer_id, access_hash, title);
  flood_wait     - имя канала -> до какого времени не искать (FloodWait);
  resolve_budget - дата (UTC) -> сколько поисков сделали оба бота за сутки;
  method_flood   - метод Telegram -> до какого времени не вызывать: лимит на
                   весь аккаунт, а не на канал (проверка приглашений: после
                   FloodWait любое приглашение получает отказ до одного и того
                   же момента, max_parser #38). Новая с v0.6.0.

Паузы хранятся в базе, а не в памяти процесса: переживают перезапуск и видны
второму боту (принцип 8). Если база недоступна, книжка работает по памяти
процесса и не роняет бота (принцип 5, bots_core/_store.py).

Путь к базе: TG_IDENTITY_DB или BOTS_SHARED_DIR/tg_identity.db
(по умолчанию /root/bots/shared/tg_identity.db).
"""
import datetime
import time
from typing import NamedTuple, Optional

from bots_core._store import Store

_store = Store("tg_identity", "TG_IDENTITY_DB", [
    """CREATE TABLE IF NOT EXISTS identities (
        username TEXT PRIMARY KEY, peer_id INTEGER NOT NULL,
        access_hash INTEGER NOT NULL, title TEXT,
        resolved_at TEXT NOT NULL, resolved_by TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS flood_wait (
        username TEXT PRIMARY KEY, until_ts REAL NOT NULL,
        last_seconds INTEGER, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS resolve_budget (
        date TEXT PRIMARY KEY, count INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS method_flood (
        method TEXT PRIMARY KEY, until_ts REAL NOT NULL,
        last_seconds INTEGER, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL)""",
])

# Память процесса: то, что этот процесс прочитал или записал. Чтение берёт и
# базу, и память (пауза - более долгая из двух, канал - из базы, а нет там -
# из памяти): запись могла не дойти до базы (занята, недоступна), а пауза,
# поставленная этим процессом, должна держать его в любом случае (принцип 5).
_peers: dict = {}
_floods: dict = {}
_method_floods: dict = {}
_budget: dict = {}


class CachedPeer(NamedTuple):
    peer_id: int
    access_hash: int
    title: Optional[str]


def _norm(username: str) -> str:
    return username.strip().lstrip('@').lower()


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def failures() -> int:
    """Сколько вызовов с начала процесса ответила память, а не база (сбой или
    минута паузы после него): бот сравнивает до и после цикла и пишет в итог
    `shared_store=unavailable`."""
    return _store.failures


def available() -> bool:
    """Последний вызов дошёл до базы. Нет - книжка знает только то, что этот
    процесс видел сам, и паузы второго бота ей не видны: искать новые каналы
    сейчас нельзя (telegram.resolve_username)."""
    return _store.ok


def init_schema() -> None:
    """Схема создаётся сама при первом обращении; оставлено для скриптов."""
    _store.run("init_schema", lambda conn: None, lambda: None)


def get_cached_peer(username: str) -> Optional[CachedPeer]:
    """Канал без похода в сеть, или None, если его ещё не находили."""
    key = _norm(username)

    def work(conn):
        row = conn.execute("SELECT peer_id, access_hash, title FROM identities WHERE username=?",
                           (key,)).fetchone()
        if row:
            _peers[key] = CachedPeer(*row)
        return _peers.get(key)
    return _store.run("get_cached_peer", work, lambda: _peers.get(key))


def delete_cached_peer(username: str) -> None:
    """Убирает устаревшую запись (канал по ней больше не читается)."""
    key = _norm(username)
    _peers.pop(key, None)
    _store.run("delete_cached_peer",
               lambda conn: conn.execute("DELETE FROM identities WHERE username=?", (key,)),
               lambda: None)


def is_in_flood_wait(username: str) -> bool:
    """Поиск канала на паузе после FloodWait (свой или второго бота)."""
    key = _norm(username)

    def work(conn):
        row = conn.execute("SELECT until_ts FROM flood_wait WHERE username=?", (key,)).fetchone()
        return max(row[0] if row else 0, _floods.get(key, 0)) > time.time()
    return _store.run("is_in_flood_wait", work, lambda: _floods.get(key, 0) > time.time())


def save_resolved(username: str, peer_id: int, access_hash: int,
                  title: Optional[str], resolved_by: str) -> None:
    """Канал найден: запись на оба бота; пауза по нему снимается."""
    key = _norm(username)
    _peers[key] = CachedPeer(peer_id, access_hash, title)
    _floods.pop(key, None)

    def work(conn):
        conn.execute(
            """INSERT INTO identities (username, peer_id, access_hash, title, resolved_at, resolved_by)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(username) DO UPDATE SET
                 peer_id=excluded.peer_id, access_hash=excluded.access_hash,
                 title=excluded.title, resolved_at=excluded.resolved_at, resolved_by=excluded.resolved_by""",
            (key, peer_id, access_hash, title, _now_iso(), resolved_by))
        conn.execute("DELETE FROM flood_wait WHERE username=?", (key,))
    _store.run("save_resolved", work, lambda: None)


def save_flood_wait(username: str, seconds: int, resolved_by: str) -> None:
    """Пауза поиска канала после FloodWait. Более короткая не укорачивает уже
    стоящую длинную."""
    key = _norm(username)
    until = time.time() + seconds
    _floods[key] = max(_floods.get(key, 0), until)

    def work(conn):
        conn.execute(
            """INSERT INTO flood_wait (username, until_ts, last_seconds, updated_at)
               VALUES (?,?,?,?)
               ON CONFLICT(username) DO UPDATE SET
                 until_ts=excluded.until_ts, last_seconds=excluded.last_seconds,
                 updated_at=excluded.updated_at
               WHERE excluded.until_ts > flood_wait.until_ts""",
            (key, until, seconds, _now_iso()))
    _store.run("save_flood_wait", work, lambda: None)


def method_paused_until(method: str) -> Optional[float]:
    """До какого времени (unix, UTC) метод на паузе, или None."""
    def work(conn):
        row = conn.execute("SELECT until_ts FROM method_flood WHERE method=?", (method,)).fetchone()
        if row:
            _method_floods[method] = max(_method_floods.get(method, 0), row[0])
        return memory()

    def memory():
        until = _method_floods.get(method, 0)
        return until if until > time.time() else None
    return _store.run("method_paused_until", work, memory)


def save_method_flood(method: str, seconds: int, by: str) -> None:
    """Пауза метода на весь аккаунт после FloodWait; видна обоим ботам и
    переживает перезапуск. Более короткая не укорачивает длинную."""
    until = time.time() + seconds
    _method_floods[method] = max(_method_floods.get(method, 0), until)

    def work(conn):
        conn.execute(
            """INSERT INTO method_flood (method, until_ts, last_seconds, updated_by, updated_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(method) DO UPDATE SET
                 until_ts=excluded.until_ts, last_seconds=excluded.last_seconds,
                 updated_by=excluded.updated_by, updated_at=excluded.updated_at
               WHERE excluded.until_ts > method_flood.until_ts""",
            (method, until, seconds, by, _now_iso()))
    _store.run("save_method_flood", work, lambda: None)


def bump_daily_budget() -> int:
    """+1 поиск за сегодня (UTC) на оба бота; возвращает новое значение.
    Без базы - счёт этого процесса."""
    today = _today()
    _budget[today] = _budget.get(today, 0) + 1

    def work(conn):
        conn.execute("""INSERT INTO resolve_budget (date, count) VALUES (?, 1)
                        ON CONFLICT(date) DO UPDATE SET count = count + 1""", (today,))
        return conn.execute("SELECT count FROM resolve_budget WHERE date=?", (today,)).fetchone()[0]
    return _store.run("bump_daily_budget", work, lambda: _budget[today])
