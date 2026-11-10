"""bots_core.tg_identity and vk_identity: the shared books of both bots (max_parser #8).

The eight scenarios of the old /root/bots/shared/test_tg_identity.py, plus
what moving them into the core fixed: a delete is saved, dates are UTC, the
file is in WAL mode, a broken store does not break the bot (principle 5), and
a pause for a whole Telegram method lives in the store (principle 8)."""
import datetime
import logging
import sqlite3
import time

import pytest

from bots_core import _store, tg_identity as ti, vk_identity as vi


@pytest.fixture(autouse=True)
def fresh_books(tmp_path, monkeypatch):
    monkeypatch.setenv("TG_IDENTITY_DB", str(tmp_path / "tg_identity.db"))
    monkeypatch.setenv("VK_IDENTITY_DB", str(tmp_path / "vk_identity.db"))
    for module in (ti, vi):
        monkeypatch.setattr(module._store, "_ready", set())
        monkeypatch.setattr(module._store, "failures", 0)
        monkeypatch.setattr(module._store, "_down_since", None)
        monkeypatch.setattr(module._store, "_retry_at", 0.0)
        monkeypatch.setattr(module._store, "ok", True)
    for memory in (ti._peers, ti._floods, ti._method_floods, ti._budget, vi._groups, vi._circuits, vi._budget):
        memory.clear()
    yield tmp_path


def rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def break_store(monkeypatch, module):
    """The shared file is unreachable: a directory that does not exist."""
    monkeypatch.setenv(module._store.env_var, "/nonexistent-dir/x.db")
    module._store._ready.clear()


# --- the eight scenarios of the old test ------------------------------------

def test_an_unknown_channel():
    assert ti.get_cached_peer("unknown_chan") is None
    assert ti.is_in_flood_wait("unknown_chan") is False


def test_a_resolved_channel_is_found_by_any_spelling():
    ti.save_resolved("PVN53", peer_id=111, access_hash=999, title="ПВН", resolved_by="news_parser")
    assert ti.get_cached_peer(" @pvn53 ") == ti.CachedPeer(111, 999, "ПВН")


def test_the_second_bot_updates_the_record():
    ti.save_resolved("pvn53", peer_id=111, access_hash=999, title="ПВН", resolved_by="news_parser")
    ti.save_resolved("pvn53", peer_id=111, access_hash=999, title="ПВН новое имя", resolved_by="max_parser")
    assert ti.get_cached_peer("pvn53").title == "ПВН новое имя"


def test_a_flood_wait_is_kept_and_a_shorter_one_does_not_shorten_it(fresh_books):
    ti.save_flood_wait("hot_channel", seconds=3600, resolved_by="news_parser")
    assert ti.is_in_flood_wait("hot_channel") is True
    ti.save_flood_wait("hot_channel", seconds=1, resolved_by="max_parser")
    (until,), = rows(fresh_books / "tg_identity.db", "SELECT until_ts FROM flood_wait WHERE username='hot_channel'")
    assert until > time.time() + 3000


def test_a_resolve_lifts_the_flood_wait():
    ti.save_flood_wait("hot_channel", seconds=3600, resolved_by="news_parser")
    ti.save_resolved("hot_channel", peer_id=222, access_hash=888, title="Горячий", resolved_by="news_parser")
    assert ti.is_in_flood_wait("hot_channel") is False


def test_an_expired_flood_wait_does_not_block():
    ti.save_flood_wait("expired_chan", seconds=-100, resolved_by="news_parser")
    assert ti.is_in_flood_wait("expired_chan") is False


def test_the_daily_budget_counts_both_bots():
    assert [ti.bump_daily_budget() for _ in range(3)] == [1, 2, 3]


# --- fixed by the move -------------------------------------------------------

def test_a_deleted_peer_stays_deleted(fresh_books):
    """The old module deleted without commit: the delete was rolled back on close."""
    ti.save_resolved("stale", peer_id=1, access_hash=2, title="t", resolved_by="max_parser")
    ti.delete_cached_peer("stale")
    assert rows(fresh_books / "tg_identity.db", "SELECT * FROM identities WHERE username='stale'") == []
    ti._peers.clear()
    assert ti.get_cached_peer("stale") is None


def test_the_budget_day_is_utc(fresh_books):
    ti.bump_daily_budget()
    today_utc = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    assert rows(fresh_books / "tg_identity.db", "SELECT date FROM resolve_budget") == [(today_utc,)]


def test_the_files_are_in_wal_mode(fresh_books):
    ti.get_cached_peer("x")
    vi.get_cached_group("x")
    assert rows(fresh_books / "tg_identity.db", "PRAGMA journal_mode") == [("wal",)]
    assert rows(fresh_books / "vk_identity.db", "PRAGMA journal_mode") == [("wal",)]


def test_the_old_schema_is_kept_and_a_new_table_added(fresh_books):
    """A bot still on the old module works with the same file."""
    old = sqlite3.connect(fresh_books / "tg_identity.db")
    old.execute("""CREATE TABLE identities (username TEXT PRIMARY KEY, peer_id INTEGER NOT NULL,
                   access_hash INTEGER NOT NULL, title TEXT, resolved_at TEXT NOT NULL, resolved_by TEXT NOT NULL)""")
    old.execute("INSERT INTO identities VALUES ('old', 5, 6, 'Старый', '2026-09-15', 'news_parser')")
    old.commit()
    old.close()
    assert ti.get_cached_peer("old") == ti.CachedPeer(5, 6, "Старый")
    tables = {name for (name,) in rows(fresh_books / "tg_identity.db", "SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"identities", "flood_wait", "resolve_budget", "method_flood"}


def test_a_method_pause_is_shared_and_survives_a_restart(fresh_books):
    assert ti.method_paused_until("invite") is None
    ti.save_method_flood("invite", 600, by="max_parser")
    ti._method_floods.clear()                                     # a restart: memory is gone
    until = ti.method_paused_until("invite")
    assert until and time.time() + 500 < until <= time.time() + 600
    ti.save_method_flood("invite", 5, by="news_parser")          # shorter: the long one stays
    ti._method_floods.clear()
    assert ti.method_paused_until("invite") > time.time() + 500
    ti.save_method_flood("other", -1, by="max_parser")            # expired: no pause
    assert ti.method_paused_until("other") is None


# --- principle 5: a broken store does not break the bot ----------------------

def test_without_the_store_the_book_works_from_memory(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="bots_core._store")
    ti.save_resolved("known", peer_id=1, access_hash=2, title="Известный", resolved_by="max_parser")
    ti.save_method_flood("invite", 600, by="max_parser")
    break_store(monkeypatch, ti)

    assert ti.get_cached_peer("known") == ti.CachedPeer(1, 2, "Известный")     # read before: from memory
    assert ti.get_cached_peer("never_seen") is None
    ti.save_flood_wait("hot", 600, resolved_by="max_parser")
    assert ti.is_in_flood_wait("hot") is True
    assert ti.method_paused_until("invite") is not None
    ti.save_resolved("new", peer_id=3, access_hash=4, title="Новый", resolved_by="max_parser")
    assert ti.get_cached_peer("new").peer_id == 3
    ti.delete_cached_peer("new")
    assert ti.get_cached_peer("new") is None
    assert ti.bump_daily_budget() == 1
    assert ti.failures() > 0
    warnings = [r for r in caplog.records if "[SHARED_STORE] tg_identity unavailable" in r.getMessage()]
    assert len(warnings) == 1                                    # not once per call


def test_a_peer_read_from_the_store_is_kept_for_an_outage(monkeypatch, fresh_books):
    """Found by the other bot: this process only read it - and still knows it when the store is down."""
    other = sqlite3.connect(fresh_books / "tg_identity.db")
    ti.get_cached_peer("warm")                                    # creates the file and schema
    other.execute("INSERT INTO identities VALUES ('by_news', 8, 9, 'Чужой', '2026-11-10', 'news_parser')")
    other.commit()
    other.close()
    assert ti.get_cached_peer("by_news") == ti.CachedPeer(8, 9, "Чужой")
    break_store(monkeypatch, ti)
    assert ti.get_cached_peer("by_news") == ti.CachedPeer(8, 9, "Чужой")


def test_the_store_coming_back_is_logged_once(monkeypatch, caplog, fresh_books):
    caplog.set_level(logging.INFO, logger="bots_core._store")
    monkeypatch.setattr(_store, "RETRY_SECONDS", 0)
    break_store(monkeypatch, ti)
    ti.get_cached_peer("x")
    monkeypatch.setenv("TG_IDENTITY_DB", str(fresh_books / "tg_identity.db"))
    ti.get_cached_peer("x")
    ti.get_cached_peer("x")
    back = [r for r in caplog.records if "[SHARED_STORE] tg_identity available again" in r.getMessage()]
    assert len(back) == 1


def test_after_a_failure_the_store_is_left_alone_for_a_while(fresh_books, monkeypatch):
    """A busy store would otherwise hold every synchronous call for BUSY_SECONDS."""
    ti.save_resolved("known", peer_id=1, access_hash=2, title="t", resolved_by="max_parser")
    break_store(monkeypatch, ti)
    ti.get_cached_peer("known")                                   # fails: the store rests now
    monkeypatch.setenv("TG_IDENTITY_DB", str(fresh_books / "tg_identity.db"))
    connects = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(_store.sqlite3, "connect", lambda *a, **k: connects.append(a) or real_connect(*a, **k))
    assert ti.get_cached_peer("known") == ti.CachedPeer(1, 2, "t")   # from memory
    assert connects == [] and ti.failures() == 2
    monkeypatch.setattr(ti._store, "_retry_at", 0.0)               # a minute later
    ti.get_cached_peer("known")
    assert len(connects) == 1


def test_a_replaced_file_gets_its_schema_again(fresh_books, monkeypatch):
    """The old module (news_parser until it switches) could recreate the file without method_flood."""
    monkeypatch.setattr(_store, "RETRY_SECONDS", 0)
    ti.save_method_flood("check_invite", 600, by="max_parser")
    (fresh_books / "tg_identity.db").unlink()
    old = sqlite3.connect(fresh_books / "tg_identity.db")        # recreated by the old module: no method_flood
    old.execute("CREATE TABLE identities (username TEXT PRIMARY KEY, peer_id INTEGER NOT NULL, "
                "access_hash INTEGER NOT NULL, title TEXT, resolved_at TEXT NOT NULL, resolved_by TEXT NOT NULL)")
    old.commit()
    old.close()
    ti.save_method_flood("check_invite", 600, by="max_parser")   # fails once: no such table
    ti.save_method_flood("check_invite", 600, by="max_parser")   # schema checked again: saved
    assert rows(fresh_books / "tg_identity.db", "SELECT method FROM method_flood") == [("check_invite",)]


def test_a_locked_store_answers_within_the_busy_time(fresh_books, monkeypatch):
    """Another process holds a write lock: the call gives up after BUSY_SECONDS, not forever."""
    monkeypatch.setattr(_store, "BUSY_SECONDS", 0.2)
    ti.get_cached_peer("warm")                                    # creates the file in WAL
    holder = sqlite3.connect(fresh_books / "tg_identity.db")
    holder.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        ti.save_flood_wait("hot", 600, resolved_by="max_parser")
        assert time.monotonic() - started < 2
        assert ti.failures() == 1 and ti.is_in_flood_wait("hot") is True   # memory keeps the pause
    finally:
        holder.rollback()
        holder.close()


# --- vk_identity --------------------------------------------------------------

def test_vk_groups_circuit_and_budget(fresh_books):
    assert vi.get_cached_group("Club_One") is None
    vi.save_resolved_group("@Club_One", 42, "Клуб", "news_parser")
    assert vi.get_cached_group("club_one") == vi.CachedGroup(42, "Клуб")
    vi.trip_circuit("news_parser", "flood", seconds=600)
    vi.trip_circuit("news_parser", "flood", seconds=1)            # shorter: the long one stays
    assert vi.is_circuit_open("news_parser") and not vi.is_circuit_open("max_parser")
    vi.reset_circuit("news_parser")
    assert not vi.is_circuit_open("news_parser")
    assert [vi.bump_daily_budget("news_parser") for _ in range(2)] == [1, 2]
    assert vi.bump_daily_budget("max_parser") == 1


def test_vk_without_the_store(monkeypatch):
    vi.save_resolved_group("club", 42, "Клуб", "news_parser")
    break_store(monkeypatch, vi)
    assert vi.get_cached_group("club") == vi.CachedGroup(42, "Клуб")
    vi.trip_circuit("news_parser", "flood", seconds=600)
    assert vi.is_circuit_open("news_parser")
    vi.reset_circuit("news_parser")
    assert not vi.is_circuit_open("news_parser")
    assert vi.bump_daily_budget("news_parser") == 1
    assert vi.failures() > 0


def test_importing_the_books_touches_no_file(tmp_path, monkeypatch):
    """The old vk_identity created its schema on import: importing must not need the server path."""
    import importlib
    monkeypatch.delenv("VK_IDENTITY_DB")
    monkeypatch.setenv("BOTS_SHARED_DIR", str(tmp_path / "nowhere"))
    importlib.reload(vi)
    importlib.reload(ti)
    assert not (tmp_path / "nowhere").exists()


def test_the_default_path_is_the_shared_dir(monkeypatch):
    monkeypatch.delenv("TG_IDENTITY_DB")
    monkeypatch.delenv("BOTS_SHARED_DIR", raising=False)
    assert ti._store.path() == "/root/bots/shared/tg_identity.db"
    monkeypatch.setenv("BOTS_SHARED_DIR", "/srv/shared")
    assert ti._store.path() == "/srv/shared/tg_identity.db"


def test_available_says_whether_the_last_call_reached_the_store(monkeypatch, fresh_books):
    ti.get_cached_peer("x")
    assert ti.available() is True
    break_store(monkeypatch, ti)
    ti.get_cached_peer("x")
    assert ti.available() is False
    ti.get_cached_peer("x")                                       # the pause: still memory
    assert ti.available() is False
    monkeypatch.setenv("TG_IDENTITY_DB", str(fresh_books / "tg_identity.db"))
    monkeypatch.setattr(ti._store, "_retry_at", 0.0)
    ti.get_cached_peer("x")
    assert ti.available() is True
