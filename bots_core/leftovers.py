"""Строки с признаками мусора, которые выжили после очистки (bots-core #11).

Зачем. Очиститель режет строки по назначению (docs/architecture.md,
«Очиститель»), но редкое ускользает: призыв, который источник написал один
раз, подводка к вырезанной ссылке, строка о своём канале в MAX. Этот модуль
ищет такие строки по словам-признакам. Человек решает, мусор ли это; мусор
становится правилом очистителя с тестом и замером. Автоматически ничего не
режется.

Один механизм на два случая:
- scan_raw - сырые тексты постов (ежемесячная проверка по выгрузке,
  scripts/leftovers_scan.py, docs/maintenance.md): текст очищается здесь, с
  источником поста;
- scan_clean - тексты, которые бот уже очистил и сохранил (ежедневные
  проверки ботов по своей базе: max_parser - раздел 6 scripts/daily_check.py;
  news_parser - план): второй раз не очищаются. Рекламу по маркировке боты
  отсеивают ещё при сборе, по сырому тексту, в базу она не попадает.

Результат обоих: {класс: [(сколько, id поста-примера, строка), ...]} -
одинаковые строки (цифры схлопнуты в #) вместе, частые первыми; класс без
находок не попадает в результат. Посты с маркировкой рекламы пропускаются:
бот их не берёт.

Замер 22.10.2026 (8675 постов max_parser и 10840 news_parser): на v0.4.1 -
около 300 разных строк, мусора паблика среди них около 60 (вошли в v0.4.2);
после v0.4.2 - 64 и 65 строк, в основном новости со словами-признаками и
реклама без маркировки. Самые частые слова-признаки новостей («переходила
дорогу», «подписка о невыезде», «рекламный щит») отсеяны в _RE_NEWS.
"""
import re
from collections import Counter
from collections.abc import Iterable

from bots_core import _address as address
from bots_core import cleaner

# «Макс» кириллицей - площадка только после «в», «на», «из»: «…, Дмитрий, Макс и
# Тимофей:» - список имён (замер 10.11.2026, v0.8.0).
_PLATFORM = (r"(?:max|(?:(?<=\bв\s)|(?<=\bна\s)|(?<=\bиз\s))макс(?!им)\w*|мах|телеграм\w*|telegram|тг|tg|вк|vk"
             r"|вконтакт\w*|дзен\w*)")
# Адрес - общее правило ядра с очистителем (bots_core/_address.py, с v0.8.0):
# что поиск считает адресом, то очиститель и вырезает.
_ADDRESS = address.FOUND

# Порядок важен: строка попадает в первый подходящий класс. «Адрес» первым:
# по решению владельца 21.10.2026 адрес в тексте вырезается всегда, значит
# любой найденный - ошибка очистителя, а не повод разбираться, новость ли это.
# @имя не ищется: очиститель намеренно оставляет его внутри предложения
# («В военкомате @e1_news ответили…», docs/architecture.md, «Очиститель»).
CLASSES = {
    "address": _ADDRESS,
    "platform": rf"(?:\b(?:мы|нас|наш\w*)\b.{{0,40}}\b{_PLATFORM}\b|\b{_PLATFORM}\b.{{0,30}}(?:👉|👇|⬇|➡|\bтут\b|\bздесь\b|:\s*$))",
    "send_news": r"присылай|пришлите|предложк|пишите нам|напишите нам|свяжитесь с нами|стали очевидц"
                 r"|поделит\w* с нами|отправ\w* нам|жд[её]м ваш|в личные сообщения|в лс\b|в личку",
    "pointer_end": r"(?:👉|👇|⬇️?|➡️?|⤵️?|🔽)\s*$",
    "link_word": r"\bссылк\w*\W*$|^\W*ссылки\W*$|^\W*подробнее\W*$|вот тут\W*$|\bпереходи\b|\bжми\b|кликай",
    "subscribe": r"подпис(?:ывайся|ывайтесь|аться|ка на|ку\b|чик\w* канала)|подпишись|подпишитесь|за подписку",
    "ads": r"реклам\w*|рекламодател|erid|по вопросам|промокод",
}
_RE_CLASSES = {name: re.compile(rx, re.IGNORECASE) for name, rx in CLASSES.items()}

# Слова-признаки в обычных новостях (замер 22.10.2026). На «адрес» не
# действует: адрес не бывает новостью.
_RE_NEWS = re.compile(
    r"переход\w* (?:дорог|проезж)|переходил|переходивш|подписк\w* о невыезде|подписал|подписан"
    r"|реклам\w* (?:щит|конструкц|займ|запрещ)|ссылк\w* (?:в|из|на) |не переходите",
    re.IGNORECASE)
LINE_MAX_CHARS = 220          # длинная строка - почти всегда новость; призыв в ней режет этап предложений

Result = dict[str, list[tuple[int, object, str]]]


def classify(line: str):
    """Класс строки или None. Пустая, длинная или новостная строка - None;
    адрес находится в строке любой длины."""
    s = line.strip()
    if not s:
        return None
    if _RE_CLASSES["address"].search(s):
        return "address"
    if len(s) > LINE_MAX_CHARS or _RE_NEWS.search(s):
        return None
    for name, regex in _RE_CLASSES.items():        # «адрес» здесь уже не найдётся
        if regex.search(s):
            return name
    return None


def scan_clean(posts: Iterable[tuple[object, str]]) -> Result:
    """Тексты, уже очищенные ботом: (id поста, текст). Очистка не повторяется."""
    count = {name: Counter() for name in CLASSES}
    example = {}
    for post_id, text in posts:
        if not text or not text.strip() or cleaner.is_ad_post(text):
            continue
        for line in text.split("\n"):
            name = classify(line)
            if name is None:
                continue
            s = line.strip()
            key = re.sub(r"\d+", "#", cleaner._fold(s))
            count[name][key] += 1
            example.setdefault(key, (post_id, s))
    return {name: [(n, *example[key]) for key, n in c.most_common()] for name, c in count.items() if c}


def scan_raw(posts: Iterable[tuple[object, str, cleaner.Source]]) -> Result:
    """Сырые тексты: (id поста, текст, источник). Каждый очищается здесь, как
    его очистил бы бот, - и дальше как scan_clean."""
    return scan_clean((post_id, cleaner.clean_text(text, source))
                      for post_id, text, source in posts
                      if text and text.strip() and not cleaner.is_ad_post(text))
