"""bots_core.telegram: a deadline on every Telegram call (principle 9) and the
channel lookup through the shared book.

The fake client hangs the way the real one did on 12.10.2026: the call
never returns. Its methods take the same arguments as TelegramClient's."""
import asyncio
import logging
import time

import pytest
from telethon.errors import FloodWaitError
from telethon.tl.types import Channel, ChatPhotoEmpty, InputPeerChannel, User

from bots_core import telegram, tg_identity as ti


@pytest.fixture(autouse=True)
def fresh_book(tmp_path, monkeypatch):
    monkeypatch.setenv("TG_IDENTITY_DB", str(tmp_path / "tg_identity.db"))
    monkeypatch.setattr(ti._store, "_ready", set())
    monkeypatch.setattr(ti._store, "failures", 0)
    monkeypatch.setattr(ti._store, "_retry_at", 0.0)
    monkeypatch.setattr(ti._store, "ok", True)
    for memory in (ti._peers, ti._floods, ti._method_floods, ti._budget):
        memory.clear()


def run(coro):
    return asyncio.run(coro)


async def forever():
    await asyncio.Event().wait()


class FakeSession:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class FakeClient:
    """Only what the module calls, with TelegramClient's argument names."""

    def __init__(self, messages=(), hang=(), entity=None, error=None, partial=b""):
        self.messages = list(messages)
        self.hang = set(hang)            # which calls never return
        self.entity = entity
        self.error = error
        self.partial = partial           # bytes written before a download hangs
        self.session = FakeSession()
        self.calls = []

    async def iter_messages(self, entity, limit=None):
        self.calls.append(("iter_messages", entity, limit))
        for i, message in enumerate(self.messages[:limit]):
            if "iter_messages" in self.hang and i == 1:
                await forever()
            yield message

    async def download_media(self, message, file=None):
        self.calls.append(("download_media", message, file))
        path = file if file.endswith(".jpg") else file + ".mp4"
        with open(path, "wb") as f:
            f.write(self.partial or b"done")
        if "download_media" in self.hang:
            await forever()
        return path

    async def get_entity(self, entity):
        self.calls.append(("get_entity", entity))
        if "get_entity" in self.hang:
            await forever()
        if self.error:
            raise self.error
        return self.entity

    async def disconnect(self):
        self.calls.append(("disconnect",))
        if "disconnect" in self.hang:
            await forever()


def channel(**kw):
    return Channel(id=kw.get("id", 5), title=kw.get("title", "Новости"), photo=ChatPhotoEmpty(), date=None,
                   access_hash=kw.get("access_hash", 7), username=kw.get("username", "news"))


# --- within / Deadline ----------------------------------------------------------

def test_within_returns_the_answer():
    async def answer():
        return 42
    assert run(telegram.within(answer(), 1, "x")) == 42


def test_within_turns_its_own_deadline_into_tg_timeout(caplog):
    caplog.set_level(logging.WARNING, logger="bots_core.telegram")
    started = time.monotonic()
    with pytest.raises(telegram.TgTimeout) as error:
        run(telegram.within(forever(), 0.05, "read 30 messages"))
    assert time.monotonic() - started < 1
    assert error.value.what == "read 30 messages" and error.value.seconds == 0.05
    assert "[TG_TIMEOUT] read 30 messages: no answer in 0.05s" in caplog.text


def test_a_timeout_inside_the_call_is_not_ours():
    """Telethon raises its own TimeoutError on a network hiccup: that is the call's
    error (network), not our deadline."""
    async def telethon_timeout():
        raise TimeoutError("server did not answer")
    with pytest.raises(TimeoutError) as error:
        run(telegram.within(telethon_timeout(), 5, "x"))
    assert not isinstance(error.value, telegram.TgTimeout)


def test_other_errors_pass_through():
    async def broken():
        raise ConnectionError("reset")
    with pytest.raises(ConnectionError):
        run(telegram.within(broken(), 5, "x"))


def test_deadline_counts_down_on_its_own_clock():
    now = [100.0]
    deadline = telegram.Deadline(50, clock=lambda: now[0])
    assert deadline.left() == 50 and not deadline.expired()
    now[0] = 149.0
    assert deadline.left() == 1
    now[0] = 151.0
    assert deadline.left() == 0 and deadline.expired()


# --- read_messages / download_media -------------------------------------------

def test_read_messages_reads_up_to_the_limit():
    client = FakeClient(messages=["m1", "m2", "m3"])
    assert run(telegram.read_messages(client, "peer", 2)) == ["m1", "m2"]
    assert client.calls == [("iter_messages", "peer", 2)]


def test_a_hanging_read_ends_at_the_deadline():
    client = FakeClient(messages=["m1", "m2", "m3"], hang={"iter_messages"})
    with pytest.raises(telegram.TgTimeout):
        run(telegram.read_messages(client, "peer", 3, timeout=0.05))


def test_a_download_returns_its_path(tmp_path):
    client = FakeClient()
    path = run(telegram.download_media(client, "media", str(tmp_path / "abc"), timeout=1))
    assert path == str(tmp_path / "abc.mp4")


def test_a_hanging_download_leaves_no_partial_file(tmp_path):
    client = FakeClient(hang={"download_media"}, partial=b"half")
    keep = tmp_path / "abcdef_other.mp4"                    # another video's file: not touched
    keep.write_bytes(b"x")
    with pytest.raises(telegram.TgTimeout):
        run(telegram.download_media(client, "media", str(tmp_path / "abc"), timeout=0.05))
    assert not (tmp_path / "abc.mp4").exists() and keep.exists()
    with pytest.raises(telegram.TgTimeout):                 # a path with its extension
        run(telegram.download_media(client, "media", str(tmp_path / "photo.jpg"), timeout=0.05))
    assert not (tmp_path / "photo.jpg").exists()


def test_a_download_cut_from_outside_leaves_no_partial_file(tmp_path):
    """The channel or the cycle deadline cancels the download: the half file goes too."""
    client = FakeClient(hang={"download_media"}, partial=b"half")

    async def scenario():
        task = asyncio.create_task(telegram.download_media(client, "media", str(tmp_path / "abc"), timeout=60))
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    run(scenario())
    assert not (tmp_path / "abc.mp4").exists()


# --- reset_client ---------------------------------------------------------------

def test_reset_disconnects_and_closes_the_session():
    client = FakeClient()
    run(telegram.reset_client(client))
    assert ("disconnect",) in client.calls and client.session.closed == 1


class ShieldedClient(FakeClient):
    """Like TelegramClient: disconnect() runs the work as a separate task under
    asyncio.shield; cancelling the wait does not stop the work, which later
    writes to the session file."""

    def __init__(self):
        super().__init__()
        self.wrote_after_close = False

    async def _disconnect_coro(self):
        await asyncio.sleep(0.2)                         # a slow, but not endless, disconnect
        if self.session.closed:
            self.wrote_after_close = True               # _save_states_and_entities on a closed file

    def disconnect(self):
        return asyncio.shield(asyncio.get_running_loop().create_task(self._disconnect_coro()))


def test_a_slow_real_disconnect_is_really_stopped():
    client = ShieldedClient()

    async def scenario():
        await telegram.reset_client(client, timeout=0.05)
        await asyncio.sleep(0.3)                          # a shielded task would wake up here
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    left = run(scenario())
    assert client.session.closed == 1 and not client.wrote_after_close and left == []


def test_a_hanging_disconnect_still_frees_the_session_file():
    """Otherwise the next client on the same session file gets 'database is locked'
    (news_parser #16)."""
    client = FakeClient(hang={"disconnect"})
    started = time.monotonic()
    run(telegram.reset_client(client, timeout=0.05))
    assert time.monotonic() - started < 1 and client.session.closed == 1


# --- resolve_username --------------------------------------------------------------

def test_a_new_channel_is_resolved_once_and_shared():
    client = FakeClient(entity=channel(id=5, access_hash=7, title="Новости", username="News"))
    found = run(telegram.resolve_username(client, "@News", by="max_parser"))
    assert (found.outcome, found.title, found.username) == ("resolved", "Новости", "News")
    assert ti.get_cached_peer("news") == ti.CachedPeer(5, 7, "Новости")
    assert ti.bump_daily_budget() == 2                        # one resolve counted before

    again = run(telegram.resolve_username(client, "news", by="news_parser"))
    assert again.outcome == "cached" and again.peer == InputPeerChannel(channel_id=5, access_hash=7)
    assert [c for c in client.calls if c[0] == "get_entity"] == [("get_entity", "@News")]


def test_a_flood_wait_is_saved_and_the_next_call_waits_without_a_request():
    client = FakeClient(error=FloodWaitError(request=None, capture=600))
    found = run(telegram.resolve_username(client, "hot", by="max_parser"))
    assert (found.outcome, found.flood_seconds) == ("flood", 600)
    assert ti.is_in_flood_wait("hot")
    assert run(telegram.resolve_username(client, "hot", by="news_parser")).outcome == "waiting"
    assert len([c for c in client.calls if c[0] == "get_entity"]) == 1


def test_not_a_channel():
    client = FakeClient(entity=User(id=1))
    assert run(telegram.resolve_username(client, "someone", by="max_parser")).outcome == "not_channel"
    assert ti.get_cached_peer("someone") is None


def test_a_stale_record_is_skipped_on_request():
    ti.save_resolved("news", peer_id=1, access_hash=2, title="Старое", resolved_by="max_parser")
    client = FakeClient(entity=channel(id=5, access_hash=9))
    found = run(telegram.resolve_username(client, "news", by="max_parser", use_cache=False))
    assert found.outcome == "resolved" and ti.get_cached_peer("news").access_hash == 9


def test_a_hanging_resolve_ends_at_the_deadline_and_saves_nothing():
    client = FakeClient(hang={"get_entity"}, entity=channel())
    with pytest.raises(telegram.TgTimeout):
        run(telegram.resolve_username(client, "news", by="max_parser", timeout=0.05))
    assert ti.get_cached_peer("news") is None


def test_other_errors_are_the_bots_to_sort():
    client = FakeClient(error=ConnectionError("reset"))
    with pytest.raises(ConnectionError):
        run(telegram.resolve_username(client, "news", by="max_parser"))


def test_default_deadlines_are_read_at_call_time(monkeypatch):
    """A bot (or a test) changes REQUEST_SECONDS: the next call uses it."""
    monkeypatch.setattr(telegram, "REQUEST_SECONDS", 0.05)
    client = FakeClient(messages=["m1", "m2"], hang={"iter_messages", "get_entity"})
    started = time.monotonic()
    with pytest.raises(telegram.TgTimeout):
        run(telegram.read_messages(client, "peer", 2))
    with pytest.raises(telegram.TgTimeout):
        run(telegram.resolve_username(client, "news", by="max_parser"))
    assert time.monotonic() - started < 1
    monkeypatch.setattr(telegram, "DISCONNECT_SECONDS", 0.05)
    started = time.monotonic()
    run(telegram.reset_client(FakeClient(hang={"disconnect"})))
    assert time.monotonic() - started < 1


def test_no_blind_resolves_while_the_book_is_down(monkeypatch):
    """After a restart the process knows no channel: with the book down, every
    channel would cost a ResolveUsername and the shared account a FloodWait."""
    client = FakeClient(entity=channel())
    ti.save_resolved("known", peer_id=1, access_hash=2, title="Известный", resolved_by="max_parser")
    monkeypatch.setenv("TG_IDENTITY_DB", "/nonexistent-dir/tg.db")
    ti._store._ready.clear()
    assert run(telegram.resolve_username(client, "known", by="max_parser")).outcome == "cached"   # from memory
    assert run(telegram.resolve_username(client, "unknown", by="max_parser")).outcome == "waiting"
    assert [c for c in client.calls if c[0] == "get_entity"] == []
    assert ti.available() is False
