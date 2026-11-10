"""Общая книжка групп VK и предохранитель от Flood control (с v0.6.0 - в
ядре; до этого /root/bots/shared/vk_identity.py вне git, max_parser #8,
news_parser #10).

Таблицы (файл и схема - те же, что до переноса):
  vk_groups         - короткое имя -> group_id. group_id публичный и не зависит
                      от токена, поэтому книжка общая для двух ботов даже при
                      разных токенах VK;
  vk_circuit        - пауза бота (токена) после Flood control (код 9): VK
                      режет весь токен, а не группу (14.09.2026), поэтому
                      пауза одна на бота, у каждого бота своя;
  vk_resolve_budget - поиски групп за сутки (UTC), по ботам.

Если база недоступна, книжка работает по памяти процесса и не роняет бота
(принцип 5, bots_core/_store.py). Путь: VK_IDENTITY_DB или
BOTS_SHARED_DIR/vk_identity.db.
"""
import datetime
import time
from typing import NamedTuple, Optional

from bots_core._store import Store

# VK не присылает срок ожидания для кода 9: своя осторожная пауза
DEFAULT_COOLDOWN_SECONDS = 3600

_store = Store("vk_identity", "VK_IDENTITY_DB", [
    """CREATE TABLE IF NOT EXISTS vk_groups (
        screen_name TEXT PRIMARY KEY, group_id INTEGER NOT NULL,
        name TEXT, resolved_at TEXT NOT NULL, resolved_by TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS vk_circuit (
        resolved_by TEXT PRIMARY KEY, blocked_until REAL NOT NULL,
        last_error TEXT, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS vk_resolve_budget (
        date TEXT NOT NULL, resolved_by TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (date, resolved_by))""",
])

# Память процесса - как в tg_identity: чтение берёт и базу, и память.
_groups: dict = {}
_circuits: dict = {}
_budget: dict = {}


class CachedGroup(NamedTuple):
    group_id: int  # положительный id группы, как в groups.getById; для wall.get owner_id = -group_id
    name: Optional[str]


def _norm(screen_name: str) -> str:
    return screen_name.strip().lstrip('@').lower()


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def failures() -> int:
    """Сколько вызовов ответила память, а не база (для итога цикла)."""
    return _store.failures


def init_schema() -> None:
    """Схема создаётся сама при первом обращении; оставлено для скриптов."""
    _store.run("init_schema", lambda conn: None, lambda: None)


def get_cached_group(screen_name: str) -> Optional[CachedGroup]:
    key = _norm(screen_name)

    def work(conn):
        row = conn.execute("SELECT group_id, name FROM vk_groups WHERE screen_name=?", (key,)).fetchone()
        if row:
            _groups[key] = CachedGroup(*row)
        return _groups.get(key)
    return _store.run("get_cached_group", work, lambda: _groups.get(key))


def save_resolved_group(screen_name: str, group_id: int, name: Optional[str], resolved_by: str) -> None:
    key = _norm(screen_name)
    _groups[key] = CachedGroup(group_id, name)
    _store.run("save_resolved_group", lambda conn: conn.execute(
        """INSERT INTO vk_groups (screen_name, group_id, name, resolved_at, resolved_by)
           VALUES (?,?,?,?,?)
           ON CONFLICT(screen_name) DO UPDATE SET
             group_id=excluded.group_id, name=excluded.name,
             resolved_at=excluded.resolved_at, resolved_by=excluded.resolved_by""",
        (key, group_id, name, _now_iso(), resolved_by)), lambda: None)


def is_circuit_open(resolved_by: str) -> bool:
    def work(conn):
        row = conn.execute("SELECT blocked_until FROM vk_circuit WHERE resolved_by=?", (resolved_by,)).fetchone()
        return max(row[0] if row else 0, _circuits.get(resolved_by, 0)) > time.time()
    return _store.run("is_circuit_open", work, lambda: _circuits.get(resolved_by, 0) > time.time())


def trip_circuit(resolved_by: str, reason: str, seconds: int = DEFAULT_COOLDOWN_SECONDS) -> None:
    """Пауза токена бота. Более короткая повторная не укорачивает длинную."""
    until = time.time() + seconds
    _circuits[resolved_by] = max(_circuits.get(resolved_by, 0), until)
    _store.run("trip_circuit", lambda conn: conn.execute(
        """INSERT INTO vk_circuit (resolved_by, blocked_until, last_error, updated_at)
           VALUES (?,?,?,?)
           ON CONFLICT(resolved_by) DO UPDATE SET
             blocked_until=excluded.blocked_until, last_error=excluded.last_error,
             updated_at=excluded.updated_at
           WHERE excluded.blocked_until > vk_circuit.blocked_until""",
        (resolved_by, until, reason, _now_iso())), lambda: None)


def reset_circuit(resolved_by: str) -> None:
    _circuits.pop(resolved_by, None)
    _store.run("reset_circuit",
               lambda conn: conn.execute("DELETE FROM vk_circuit WHERE resolved_by=?", (resolved_by,)),
               lambda: None)


def bump_daily_budget(resolved_by: str) -> int:
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    key = (today, resolved_by)
    _budget[key] = _budget.get(key, 0) + 1

    def work(conn):
        conn.execute("""INSERT INTO vk_resolve_budget (date, resolved_by, count) VALUES (?,?,1)
                        ON CONFLICT(date, resolved_by) DO UPDATE SET count = count + 1""",
                     (today, resolved_by))
        return conn.execute("SELECT count FROM vk_resolve_budget WHERE date=? AND resolved_by=?",
                            (today, resolved_by)).fetchone()[0]
    return _store.run("bump_daily_budget", work, lambda: _budget[key])
