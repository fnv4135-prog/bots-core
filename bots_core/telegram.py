"""Доступ к Telegram для обоих ботов: срок у каждого вызова и поиск канала
через общую книжку (с v0.6.0; слой «Доступ к Telegram», docs/architecture.md).

Принцип 9: у каждого внешнего вызова есть срок. 12.10.2026 один запрос
Telethon без срока остановил сбор news_parser на трое суток. Здесь срок
ставится на запрос (чтение сообщений, поиск канала), на скачивание медиа и
на шаг (канал целиком); срок цикла задаёт бот (`Deadline`): циклы ботов
разной длины. Превышение - исключение `TgTimeout`, бот пишет исход канала
`timeout` и пересоздаёт клиента (`reset_client`): зависает обычно само
соединение, и следующий запрос на нём тоже не вернётся.

Сроки по замеру max_parser 27.10-10.11.2026 (344 цикла): цикл - медиана
14 мин, максимум 29,5 мин; канал целиком - максимум 204 с, дольше 300 с - ни
разу. Отдельные запросы и скачивания в логах не замерялись: каждое превышение
пишется строкой [TG_TIMEOUT], числа пересматриваются по ней.

Что остаётся у бота: превращение сообщений в посты, приглашения (у ботов
устроены по-разному), разбор ошибок - следующий шаг слоя.
"""
import asyncio
import glob
import logging
import os
import time
from typing import NamedTuple, Optional

from telethon.errors import FloodWaitError
from telethon.tl.types import Channel, InputPeerChannel

from bots_core import tg_identity

logger = logging.getLogger(__name__)

REQUEST_SECONDS = 60        # один запрос: прочитать сообщения канала, найти канал
PHOTO_SECONDS = 60          # скачать одно фото
VIDEO_SECONDS = 180         # скачать одно видео (до 3 мин длины, до лимита размера бота)
CHANNEL_SECONDS = 300       # канал целиком: чтение, медиа, загрузка в мессенджер
DISCONNECT_SECONDS = 15     # отключить зависший клиент


class TgTimeout(Exception):
    """Вызов Telegram не уложился в срок. Исход канала - `timeout`."""

    def __init__(self, what: str, seconds: float):
        super().__init__(f"timeout: {what} did not finish in {seconds:g}s")
        self.what = what
        self.seconds = seconds


async def within(awaitable, seconds: float, what: str):
    """awaitable со сроком. Своя ошибка вызова (в том числе внутренний
    TimeoutError Telethon) проходит как есть; TgTimeout - только наш срок."""
    try:
        async with asyncio.timeout(seconds) as scope:
            return await awaitable
    except TimeoutError:
        if scope.expired():
            logger.warning(f"[TG_TIMEOUT] {what}: no answer in {seconds:g}s")
            raise TgTimeout(what, seconds) from None
        raise


class Deadline:
    """Срок цикла (или любого шага из шагов): сколько осталось. Часы -
    монотонные, перевод системного времени срок не сдвигает."""

    def __init__(self, seconds: float, clock=time.monotonic):
        self._clock = clock
        self.seconds = seconds
        self.end = clock() + seconds

    def left(self) -> float:
        return max(0.0, self.end - self._clock())

    def expired(self) -> bool:
        return self.left() <= 0


async def read_messages(client, peer, limit: int, *, timeout: Optional[float] = None) -> list:
    """Последние limit сообщений канала (peer - Channel или InputPeerChannel).
    Срок по умолчанию - REQUEST_SECONDS на момент вызова."""
    async def read():
        return [message async for message in client.iter_messages(peer, limit=limit)]
    return await within(read(), REQUEST_SECONDS if timeout is None else timeout, f"read {limit} messages")


async def download_media(client, media, file: str, *, timeout: float) -> Optional[str]:
    """client.download_media со сроком. При сроке - своём или внешнем (срок
    канала, цикла: отмена) - недокачанный файл удаляется: по пути `file`, а
    если `file` без расширения - и `file.*` (Telethon пишет прямо в итоговый
    файл и сам дописывает расширение)."""
    try:
        return await within(client.download_media(media, file=file), timeout, "download media")
    except (TgTimeout, asyncio.CancelledError):
        leftovers = [file] + ([] if os.path.splitext(file)[1] else glob.glob(glob.escape(file) + ".*"))
        for path in leftovers:
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError as error:
                logger.warning(f"[TG_TIMEOUT] partial file {path} not removed: {error}")
        raise


async def reset_client(client, *, timeout: Optional[float] = None) -> None:
    """Отключает клиента после срока. Зависшее отключение не держит бота: по
    сроку файл сессии закрывается напрямую, иначе новый клиент на том же
    файле получит «database is locked» (news_parser #16).

    Telethon в disconnect() запускает работу отдельной задачей под
    asyncio.shield: срок отменил бы только ожидание, а задача продолжила бы и
    позже записала бы в файл сессии, уже открытый новым клиентом. Поэтому
    вызывается сама работа (_disconnect_coro, есть во всех 1.x) - срок её
    действительно останавливает."""
    disconnect = getattr(client, "_disconnect_coro", None) or client.disconnect
    try:
        await within(disconnect(), DISCONNECT_SECONDS if timeout is None else timeout, "disconnect")
    except Exception as error:
        logger.warning(f"[TG_TIMEOUT] disconnect failed: {type(error).__name__}: {error}")
    finally:
        session = getattr(client, "session", None)
        if session is not None:
            try:
                session.close()
            except Exception as error:
                logger.warning(f"[TG_TIMEOUT] session close failed: {type(error).__name__}: {error}")
    logger.info("[TG_TIMEOUT] client disconnected, a new one is created for the next request")


class Resolved(NamedTuple):
    """Итог поиска канала по имени.

    outcome: cached (из книжки, без сети) | resolved (найден сейчас) |
    waiting (пауза после FloodWait, без запроса) | flood (FloodWait сейчас) |
    not_channel (имя не канала). peer есть только у cached и resolved."""
    outcome: str
    peer: object = None
    title: Optional[str] = None
    username: Optional[str] = None
    flood_seconds: int = 0


async def resolve_username(client, username: str, *, by: str, use_cache: bool = True,
                           timeout: Optional[float] = None) -> Resolved:
    """Канал по имени через общую книжку: пауза - без запроса; есть в книжке -
    без запроса; книжка не отвечает - тоже без запроса (waiting: каналы и
    паузы второго бота не видны, принцип 5 - осторожно); иначе один
    ResolveUsername со сроком, найденное - в книжку на оба бота. use_cache=False - после того как канал по записи книжки не
    прочитался (запись устарела: бот удаляет её и ищет заново).

    Сетевые ошибки и прочие ответы Telegram бот разбирает сам; TgTimeout -
    срок."""
    if tg_identity.is_in_flood_wait(username):
        return Resolved("waiting")
    if use_cache:
        cached = tg_identity.get_cached_peer(username)
        if cached:
            return Resolved("cached", InputPeerChannel(channel_id=cached.peer_id, access_hash=cached.access_hash),
                            cached.title, username)
    if not tg_identity.available():
        # Книжка не ответила: канал, найденный вторым ботом или до перезапуска,
        # здесь не виден, и его пауза тоже. Искать вслепую - до поиска на
        # каждый канал за цикл и FloodWait на общий аккаунт; ждём книжку.
        return Resolved("waiting")
    try:
        entity = await within(client.get_entity(username), REQUEST_SECONDS if timeout is None else timeout,
                              "resolve channel")
    except FloodWaitError as error:
        tg_identity.save_flood_wait(username, error.seconds, resolved_by=by)
        return Resolved("flood", flood_seconds=error.seconds)
    if not isinstance(entity, Channel):
        return Resolved("not_channel")
    tg_identity.bump_daily_budget()
    tg_identity.save_resolved(username, entity.id, entity.access_hash, entity.title, resolved_by=by)
    return Resolved("resolved", entity, entity.title, entity.username or str(entity.id))
