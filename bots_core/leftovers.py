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

from bots_core import cleaner

_PLATFORM = r"(?:max|макс(?!им)\w*|мах|телеграм\w*|telegram|тг|tg|вк|vk|вконтакт\w*|дзен\w*)"
# Адрес, который очиститель оставил. Признак - вид адреса, а не список
# окончаний: (1) https:// и www.; (2) что угодно с точкой и путём
# («onelink.to/ujk2hq», «vk.com/club1»); (3) голый домен из двух и больше
# частей с настоящим окончанием - код страны (_CC, ISO 3166 и su/eu/uk/ac) или
# общее (_GTLD), кириллицей - кириллическое, - и в конце предложения перед
# точкой. Регистр: окончание и все части, кроме первой буквы, строчные
# («yakutia.click», «Onelink.to», «Wink.tv» в начале строки или в названии -
# адрес), или домен целиком заглавными («URA.NEWS», «СК.РФ»). Не адрес: смесь
# («Yandex.Pro», «школу.Life» без пробела) - название или опечатка; имя
# аккаунта с точкой («vlados.eskimos», «stomatolog.kate») и большинство имён
# файлов («отчёт.pdf», «node.js») - окончание не настоящее; почта
# («hr.pro@mail.ru»). Имя файла с окончанием-страной («readme.md», «main.py»)
# найдётся - в постах городских пабликов таких не бывает (0 на 10559 постах).
# Замер 10.11.2026 (10559 постов max_parser): без проверки окончания из 14
# находок 5 были именами аккаунтов.
_CC = ("ac ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bm bn bo br bs bt bw"
       " by bz ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg er es et"
       " eu fi fj fk fm fo fr ga gb gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id"
       " ie il im in io iq ir is it je jm jo jp ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu"
       " lv ly ma mc md me mg mh mk ml mm mn mo mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np"
       " nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc sd se sg sh si sk"
       " sl sm sn so sr ss st su sv sx sy sz tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug uk us uy"
       " uz va vc ve vg vi vn vu wf ws ye yt za zm zw").split()
# Общие окончания, которые встречаются в постах городских пабликов;
# пополняется, если ежемесячная проверка увидит адрес с другим.
_GTLD = ("com net org info biz pro app dev online site website store shop club media news live life"
         " space tech world xyz top fun click link house city moscow tatar travel group agency studio"
         " center today blog cloud team work zone digital email photo guru expert art design family"
         " games taxi auto events school academy clinic health fitness education market").split()
_CYR = "рф москва онлайн сайт рус дети орг".split()


def _ends(words: list) -> str:
    """Окончания строчными и заглавными; длинные первыми (com раньше co)."""
    words = sorted(words, key=len, reverse=True)
    return "(?:" + "|".join(words) + ")", "(?:" + "|".join(w.upper() for w in words) + ")"


_LAT, _LAT_UP = _ends(_CC + _GTLD)
_RUS, _RUS_UP = _ends(_CYR)
_START = r"(?<![\w@.-])"              # не середина слова, не почта, не продолжение домена
_END = r"(?![\w@-])(?!\.\w)"          # дальше не слово, не почта; точка - только конец предложения
_ADDRESS = (
    r"https?://|\bwww\."
    rf"|{_START}[\w-]+(?:\.[\w-]+)*\.[a-z]{{2,12}}/[^\s/]"
    rf"|(?-i:{_START}[A-Za-z0-9][a-z0-9-]*[a-z0-9]\.(?:[a-z0-9][a-z0-9-]*[a-z0-9]\.)*{_LAT}{_END})"
    rf"|(?-i:{_START}(?:[A-Z0-9][A-Z0-9-]*[A-Z0-9]\.)+{_LAT_UP}{_END})"
    rf"|(?-i:{_START}[а-яёА-ЯЁ0-9][а-яё0-9-]*[а-яё0-9]\.(?:[а-яё0-9][а-яё0-9-]*[а-яё0-9]\.)*{_RUS}{_END})"
    rf"|(?-i:{_START}(?:[А-ЯЁ0-9][А-ЯЁ0-9-]*[А-ЯЁ0-9]\.)+{_RUS_UP}{_END})"
)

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
