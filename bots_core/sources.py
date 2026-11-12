"""Адрес источника: одна правда для обоих ботов (с v0.7.0).

Источник вводит человек, и форма записи бывает любой: «https://t.me/name»,
«t.me/name», «@name», «name», «+hash», «https://vk.com/club123», «vk.ru/name/»,
«name?w=wall-1_2». До v0.7.0 max_parser разбирал её в четырёх местах
по-разному (сбор, парсер Telegram, парсер VK, кнопки), а экран источника
показывал как есть: у городов, заведённых короткой записью, ссылка не
открывалась (жалоба заказчика 09.11.2026).

Сейчас этим пользуется max_parser; news_parser переходит своим PR (у него
пока свой разбор в парсере VK).

`parse(тип, как ввели)` даёт три вещи, и только их берут все остальные:
  key   - по нему бот читает источник и сравнивает источники между собой;
  url   - полная ссылка для человека (экран источника, подтверждение);
  label - короткое имя для кнопки (без адреса сайта: тип виден по значку).

Ключ Telegram-канала входит в номер поста (`tg_<ключ>_<id>`): для записей,
которые работали до v0.7.0, он тот же, что давал прежний разбор (замер на
всех источниках max_parser 11.11.2026; тест `test_old_keys_are_kept`). Регистр имени не меняется: номера
постов уже записаны с ним. Для сравнения источников - `match`: имя канала и
группы без регистра (Telegram и VK его не различают), приглашение - с
регистром (в нём регистр значим), лента - адрес без схемы, «www.» и «/» в
конце.

Новая площадка - одна функция разбора в `_PARSERS`, остальное не меняется.
"""
import re
from typing import NamedTuple, Optional
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

LABEL_CHARS = 24          # имя на кнопке; длиннее MAX всё равно режет по ширине экрана


class SourceAddress(NamedTuple):
    type: str
    key: str
    url: str
    match: str


_HOSTS = {"telegram": ("t.me", "telegram.me", "telegram.dog"),
          "vk": ("vk.com", "vk.ru", "m.vk.com", "m.vk.ru", "new.vk.com", "vkontakte.ru", "vk.me")}
# Что может быть ключом (для проверки при добавлении, `problem`): имя канала
# Telegram (буквы, цифры, «_»; 4-32), приглашение (не одни цифры: «+7999...» -
# ссылка на телефон); имя или номер группы VK.
_TG_NAME = re.compile(r"[A-Za-z0-9_]{4,32}")
_TG_INVITE = re.compile(r"(?:\+|joinchat/)(?![0-9]+$)[A-Za-z0-9_-]{8,}")
_VK_NAME = re.compile(r"[A-Za-z0-9_.]{2,}")
# Служебные адреса площадок - не каналы и не группы (t.me/addlist/..., vk.com/feed)
_TG_SERVICE = {"addlist", "share", "boost", "proxy", "socks", "setlanguage", "iv", "c", "login",
               "joinchat", "s", "contact", "giftcode", "invoice", "m"}
_VK_SERVICE = re.compile(r"(?:id|app|board)\d+|feed|im|search|clubs|groups|friends|music|videos?|photos|docs"
                         r"|settings|wall-?\d+_\d+|note-?\d+_\d+|away\.php|login|apps|market|services|join"
                         r"|messages|clips|pages|ads|bugs|dev|games|support|edu", re.IGNORECASE)
_VK_NUMBERED = re.compile(r"(?:club|public|event)(\d+)", re.IGNORECASE)


def _host_part(raw: str) -> str:
    value = raw.strip().lower()
    for scheme in ("https://", "http://"):
        if value.startswith(scheme):
            value = value[len(scheme):]
    return value.removeprefix("www.")


def platform_of(raw: str):
    """Площадка по ссылке («telegram», «vk») или None (имя без сайта, лента).
    Для проверки при добавлении: выбран VK, а прислана ссылка Telegram."""
    value = _host_part(raw)
    return next((kind for kind, hosts in _HOSTS.items()
                 if any(value == h or value.startswith(h + "/") for h in hosts)), None)


def _foreign(source_type: str, raw: str):
    """Ссылка другой площадки под этим типом (источник заведён не тем типом):
    ключ - как ввели (так его и читал сбор до v0.7.0), ссылка - как ввели,
    чтобы её можно было открыть и исправить."""
    other = platform_of(raw)
    if other and other != source_type:
        value = raw.strip()
        return SourceAddress(source_type, value, value if "://" in value else f"https://{value}", value.lower())
    return None


def _strip(raw: str, hosts: tuple) -> str:
    """Схема, «www.», сайт площадки, «@» в начале, хвост «?…» и «#…»."""
    value = raw.strip()
    for scheme in ("https://", "http://"):
        if value.lower().startswith(scheme):
            value = value[len(scheme):]
    if value.lower().startswith("www."):
        value = value[4:]
    for host in hosts:
        if value.lower().startswith(host + "/"):
            value = value[len(host) + 1:]
            break
    return value.split("?", 1)[0].split("#", 1)[0].lstrip("@").strip("/")


def _telegram(raw: str) -> SourceAddress:
    foreign = _foreign("telegram", raw)
    if foreign:
        return foreign
    if raw.strip().lower().startswith("tg://"):               # ссылка приложения
        query = parse_qs(urlsplit(raw.strip()).query)
        if query.get("domain"):
            raw = query["domain"][0]
        elif query.get("invite"):
            raw = "+" + query["invite"][0]
    # «@» убирается везде: в имени канала его не бывает, а прежний разбор
    # (до v0.7.0) убирал любой - ключ должен остаться тем же
    value = _strip(raw.replace("@", ""), _HOSTS["telegram"])
    if value.lower().startswith("s/"):                  # веб-просмотр канала: t.me/s/name
        value = value[2:]
    if value.lower().startswith("joinchat/"):           # приглашение старого вида
        key = "joinchat/" + value.split("/")[1]
        match = "invite:" + key[9:]                     # «+hash» и «joinchat/hash» - одно приглашение
    elif value.startswith("+"):                          # приглашение
        key = value.split("/")[0]
        match = "invite:" + key[1:]
    else:                                                # имя канала; «name/123» - ссылка на пост
        key = value.split("/")[0]
        match = key.lower()
    return SourceAddress("telegram", key, f"https://t.me/{key}", match)


def _vk(raw: str) -> SourceAddress:
    foreign = _foreign("vk", raw)
    if foreign:
        return foreign
    value = _strip(raw, _HOSTS["vk"])
    key = value.split("/")[0]
    numbered = _VK_NUMBERED.fullmatch(key)               # club1, public1, event1 - одна группа 1
    match = f"id:{numbered.group(1)}" if numbered else key.lower()
    return SourceAddress("vk", key, f"https://vk.com/{key}", match)


def _split(url: str):
    """urlsplit и порт; неразборчивый адрес ([x, порт 99999) - None."""
    try:
        parts = urlsplit(url)
        return parts, parts.port
    except ValueError:
        return None, None


def _rss(raw: str) -> SourceAddress:
    """Лента: сайт без регистра, схемы и «www.»; путь и запрос - с регистром
    (/RSS и /rss - разные ленты), запрос - по параметрам после раскодирования
    (?text=Хабаровск и ?text=%D0%A5... - одна лента, ?text=a%26b и ?text=a&b -
    разные). Неразборчивый адрес сравнивается как есть."""
    value = raw.strip()
    url = value if "://" in value else f"https://{value}"
    parts, port = _split(url)
    if parts is None:
        return SourceAddress("rss", value, url, value.lower())
    host = (parts.hostname or "").removeprefix("www.")
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    match = host + (f":{port}" if port else "") + parts.path.rstrip("/") + ("?" + query if query else "")
    return SourceAddress("rss", value, url, match)


_PARSERS = {"telegram": _telegram, "vk": _vk, "rss": _rss}


def parse(source_type: str, raw: str) -> SourceAddress:
    """Адрес источника из того, как его ввели. Неизвестный тип - как есть."""
    parser = _PARSERS.get(source_type)
    raw = (raw or "").strip()
    if parser is None or not raw:
        return SourceAddress(source_type, raw, raw, raw.lower())
    return parser(raw)


def problem(source_type: str, raw: str) -> Optional[str]:
    """Почему этот адрес не годится как источник, словами для админа, или None.
    Проверяется только при добавлении: что уже в базе, читается как прежде."""
    other = platform_of(raw)
    if other and other != source_type:
        return f"wrong_platform:{other}"
    key = parse(source_type, raw).key
    if source_type == "telegram" and (key.lower() in _TG_SERVICE
                                      or not (_TG_NAME.fullmatch(key) or _TG_INVITE.fullmatch(key))):
        return "not_an_address"
    if source_type == "vk" and (_VK_SERVICE.fullmatch(key) or not _VK_NAME.fullmatch(key)):
        return "not_an_address"
    if source_type == "rss":
        parts, _ = _split(raw if "://" in raw else f"https://{raw}")
        if parts is None or not parts.hostname:
            return "not_an_address"
    return None


def safe_for_log(source_type: str, raw: str) -> str:
    """Адрес для лога: у ленты без логина и пароля (user:pw@)."""
    if source_type != "rss" or "@" not in raw:
        return raw
    parts, port = _split(raw if "://" in raw else f"https://{raw}")
    if parts is None:
        return raw.rsplit("@", 1)[-1]                    # неразборчиво: всё до последнего «@» - вон
    host = (parts.hostname or "") + (f":{port}" if port else "")
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def label(source_type: str, raw: str) -> str:
    """Короткое имя для кнопки: имя канала или группы; у ленты - сайт, у ленты
    поиска Яндекс- и Google-новостей - слова поиска (max_parser #140).
    Не разобралось - как ввели."""
    raw = (raw or "").strip()
    if source_type == "rss":
        url, _ = _split(raw if "://" in raw else f"https://{raw}")
        if url is None:                                    # неразборчивый адрес: как ввели
            name = raw
        else:
            query = parse_qs(url.query)
            words = query.get("text") or query.get("q")
            host = (url.hostname or "").removeprefix("www.")
            name = words[0] if words else (host or raw)
    else:
        other = platform_of(raw)                          # ссылка другой площадки: имя по её разбору
        name = parse(other if other and other != source_type else source_type, raw).key or raw
    return name if len(name) <= LABEL_CHARS else name[:LABEL_CHARS - 1] + "…"
