"""
bots_core.cleaner - очистка текста постов от чужих подписей, ссылок и
рекламных хвостов.

Перенесён из max_parser (utils/text_cleaner.py, коммит 943925b, PR #86);
тесты переехали вместе с ним (tests/test_cleaner.py). Решений "публиковать или
нет" не принимает - только вырезает строки (docs/editorial_policy.md, "Кто что
решает"). is_ad_post - отдельная проверка целого поста по маркировке рекламы
(«Реклама: … ИНН …», erid, #реклама). Любая правка правил - с замером
scripts/cleaner_diff.py на настоящих постах до выпуска.
"""

import re
from dataclasses import dataclass
from typing import List


# ---------------------------------------------------------------------------
# Паттерны
# ---------------------------------------------------------------------------

_RE_URL = re.compile(
    r'https?://\S+|t\.me/\S+|vk\.com/\S+|vk\.ru/\S+|vk\.cc/\S+|max\.ru/\S+|dzen\.ru/\S+'
    r'|\b\w[\w\-]*\.\s?(?:ru|com|net|org|info|рф)/\S*'
    r'|\b\w[\w\-]*\.\s?(?:ru|com|net|org|info|рф)\b',
    re.IGNORECASE
)

# Markdown-ссылки [текст](url) и [текст|url]
# Длина внутри скобок ограничена: строка вида «[x|» тысячи раз разбиралась
# минутами (ревью 21.10); настоящая подпись ссылки короче 300 знаков, адрес - 500.
_RE_MD_LINK_PAREN  = re.compile(r'\[([^\]\n]{1,300})\]\([^)\n]{1,500}\)')
_RE_MD_LINK_PIPE   = re.compile(r'\[([^\]|\n]{1,300})\|([^\]|\n]{1,300})(?:\|[^\]\n]{0,300})?\]')

_SIGNATURE_PHRASES = [
    r'источник\s*:',
    r'мы в макс', r'мы в max',
    r'мы в мах',
    r'читайте новости.{0,30}в max',
    r'читайте новости.{0,30}в мах',
    r'читайте новости.{0,30}в макс',
    r'новости.{0,20}с мест событий в',
    r'следите за новостями в max',
    r'следите за новостями в мах',
    r'вся правда о жизни в',
    r'если тг плохо грузит',
    r'если telegram плохо грузит',
    r'заходи в max',
    r'заходи в мах',
    r'для любителей экстрима.{0,30}мах',
    r'для любителей экстрима.{0,30}max',
    r'платим за эксклюзив',
    # «подписаться» - только куда: «Подписаться на рассылку МЧС можно на Госуслугах» -
    # новость (ревью 21.10)
    r'подписаться на (?:наш|нас|канал|групп|сообществ|max|мах|макс|тг|telegram|телеграм)',
    r'подписывайтесь', r'подпишись',
    r'поделиться новостью',
    r'читать далее', r'читать полностью',
    r'наш канал', r'наш сайт', r'главный канал', r'без цензуры',
    r'наш max', r'наш мах', r'наш макс',
    r'присоединяйтесь', r'(?<!не )переходите',          # «Не переходите по ссылкам» - предупреждение
    r'наш\w* канал\w* в (?:max|мах|макс|тг|telegram|телеграм\w*|вк)',   # «…через наш канал в MAX»
    r'(?:во время|на случай|без) блокировок',           # «Остаемся на связи даже во время блокировок»
    # --- новые ---
    r'к посту прикреплено видео',
    r'больше публикаций в нашем',
    r'все новости можно отследить в канале',
    r'подпишись,?\s+чтобы не пропустить',
    r'оперативн\w+\s+канал\w*\s+для\s+отслеживания',  # ед./мн. число
    r'радар\s*\d*\s*регион',
    r'мониторинг угроз',
    r'вс[её]\s+о\s+происшествиях',
    r'подписаться на канал',
    r'наши каналы есть в',
    r'дорогие подписчики',
    r'напоминаем,?\s+что наши',
    # --- 05.10, #53: строки, повторяющиеся в постах одного источника ---
    r'подпишитесь',                                  # «Подпишитесь на club…» (не «подпишите договор»)
    r'публикуем в нашем (?:max|макс)',               # «Больше ЖЕСТИ публикуем в нашем MAX»
    r'дублируем в (?:max|макс)',                     # «Всё дублируем в MAX — канал …»
    r'вс[её] посты уже в (?:max|макс)',
    r'пишите в (?:max|макс)',
    r'телеграм не грузится',
    r'вс[её] новости тут',
    r'присылайте свои фото',
    r'в наш (?:чат-?)?бот\b',                         # не «в наш ботанический сад»
    r'бот-предложк',
    r'ещ[её] больше вакансий',
    r'в посте есть вложения',
    r'будь в курсе \|',                              # «[Будь в курсе | Ярославль»
    r'есть что рассказать или показать',             # Вологда: «…городу, пишите - в тг или в…»
    r'^\W*видео в комментариях\W*$',                 # видео осталось в ВК, в MAX его нет
    # --- 06.10, #79: самореклама, которую раньше ловили слова "розыгрыш"/"выиграйте"
    r'в нашем (?:max|макс)\b',                       # "Розыгрыш в нашем МАКС", "Смотрите в нашем MAX"
]


# Подписи пишут вперемешку латиницей и кириллицей: «MAX», «мах», «Mах». Перед
# сравнением с фразами строка приводится к одному виду: нижний регистр, ё -> е,
# латинские буквы, похожие на русские, -> русские (max -> мах). Текст поста при
# этом не меняется. Фразы приводятся тем же способом при сборке, поэтому
# «max» в списке выше означает и «max», и «мах», и любую их смесь.
_LATIN_LOOKALIKES = str.maketrans('aceopxykmhtb', 'асеорхукмнтв')


def _fold(text: str) -> str:
    return text.lower().replace('ё', 'е').translate(_LATIN_LOOKALIKES)


def _fold_pattern(pattern: str) -> str:
    """Приводит фразу так же, как _fold, не трогая экранирование (\\b, \\s, \\W)."""
    return re.sub(r'(?<!\\)[A-Za-zА-ЯЁё]', lambda m: _fold(m.group()), pattern)


def _compile_folded(phrases: List[str]) -> 're.Pattern[str]':
    return re.compile('|'.join(_fold_pattern(p) for p in phrases))



# Фразы из списка выше, которые бывают и в новостях: в длинной строке (больше
# SIGNATURE_LINE_MAX_WORDS слов) они режут только своё короткое предложение
# (ревью 21.10: «Не переходите по ссылкам…», «…хотите помочь - присоединяйтесь к
# нашему движению!», «Источник: прокуратура области сообщила…» - v0.3.0 резал
# строку целиком). Остальные фразы бывают только в подписях и режут всю строку.
_WEAK_SIGNATURE_PHRASES = [
    r'источник\s*:', r'поделиться новостью',
    r'читать далее', r'читать полностью', r'наш канал', r'наш сайт', r'главный канал', r'без цензуры',
    r'присоединяйтесь', r'(?<!не )переходите', r'дорогие подписчики',
]
_RE_WEAK_SIGNATURE = _compile_folded(_WEAK_SIGNATURE_PHRASES)
_RE_STRONG_SIGNATURE = _compile_folded([p for p in _SIGNATURE_PHRASES if p not in _WEAK_SIGNATURE_PHRASES])

# Фразы, по которым строка - реклама, где бы она ни стояла. Только то, что в
# новостях почти не встречается, и только с начала слова (\b).
#
# 06.10 (#79, часть 1): раньше здесь были и общие слова - акция, купить,
# звоните, конкурс, приз, розыгрыш, запись на, на N месяцев, без процентов,
# продам, сдам, скидка, платёж по ипотеке. Замер на сыром тексте 2541 поста:
# из 123 вырезанных ими строк ~100 были новостями ("Реакция горожан...",
# "фракция", "победитель конкурса педагогов", "позвоните, если нашли
# бельчонка", "мошенники используют запись на приём"). Эти слова больше
# строку не режут. Рекламный пост целиком отсеивает ИИ-фильтр; рекламный
# хвост поста по-прежнему ловят ссылки, телефоны, стрелки и подписи.
_AD_PHRASES = [
    r'промокод',
    r'бесплатный замер', r'расч[её]т стоимости',
    r'рассрочк[аи]',
    r'первоначальный взнос',
    r'жд[её]м вас за покупками',
    r'гарантия лучшей цены',
    r'скидки до \d+',
    r'оставьте заявку',
    r'нашли .{0,30} дешевле',
    r'сделаем предложение',
    r'гарантия на .{0,20} устройств',
]
_RE_AD = _compile_folded([r'\b' + p for p in _AD_PHRASES])

_RE_PHONE = re.compile(r'[\+7|8][\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}')
_RE_HASHTAG_LINE = re.compile(r'^(\s*#\w+\s*)+$')

# Упоминание источника (@username) — самопиар вида "@news161ru пообщался с..."
_RE_MENTION = re.compile(r'@\w+')

# Строка заканчивается стрелкой/каналом — «Вам на А🔽», «Жми 👇» и т.п.
# За стрелкой может стоять невидимый модификатор оттенка кожи (👇🏻 = 👇 + 🏻)
# или вариационный селектор (☝️ = ☝ + U+FE0F); без них «👇🏻👇🏻👇🏻» не ловилось (05.10).
_RE_ARROW_TAIL = re.compile(r'(?:[🔽🔼👇👆👉➡⬇⬆▼▲☝][\U0001F3FB-\U0001F3FF\uFE0F]*)+\s*$')

# Внутренний адрес ВКонтакте: id2277318, club131652206, public123. По нему
# находится автор или группа, это та же ссылка на чужой канал. Вырезается
# только сам адрес, соседние слова остаются (05.10, #53).
_RE_VK_ADDRESS = re.compile(r'\b(?:id|club|public)\d+\b')

# После вырезания адреса от строки остались одни символы или одно слово с
# двоеточием («📸», «Фото:») — такая строка больше ничего не говорит.
_RE_EMPTY_REMAINDER = re.compile(r'^\W*(?:\w+\s*:)?\W*$')

# Последняя строка поста «источник СВЕТ💡Сургут ХМАО»: репостер называет чужой
# канал. Только последняя строка и только короткая: «Источник в полиции
# сообщил…» посреди новости остаётся, законченная фраза с точкой в конце тоже,
# «Источники …» тоже (05.10, #53). «Источник: …» с двоеточием режет
# _SIGNATURE_PHRASES в любом месте, как и раньше.
_RE_SOURCE_CREDIT = re.compile(r'^\W*источник\s')
SOURCE_CREDIT_MAX_CHARS = 60

# Подпись-авторство: «Фото: канал губернатора в MAX», «Видео: Вести Кузбасс»,
# «Скриншот из видео телеканала …», «От подписчицы», «Пост от подписчика».
# Решение владельца 09.10 (#79, docs/editorial_policy.md): вырезать всегда.
# Только короткая строка: «Видео опубликовали в соцсетях, на нём видно …» и
# «По словам наших подписчиков, хлопки были слышны …» - новости, остаются.
# Три вида, все - строка целиком, не больше CREDIT_MAX_WORDS слов:
# 1) «Фото: …», «Видео — …», «Автор фото: …»: слово, двоеточие или тире с пробелами;
# 2) «Снимок из архива …», «Фото от жителей ЖК»: без точки в конце - законченная
#    фраза «Снимок из космоса показал дым над Сибирью.» это новость;
# 3) читатель: «От подписчицы:», «Пост от подписчика», «Прислано подписчиком»,
#    «- сообщает подписчица.»; «Подписчики сообщают о хлопках» - новость.
_CREDIT_WORD = r'(?:(?:автор|источник),?\s+)?(?:фото(?:графия)?|видео|скриншот|кадры|съемка|снимок)(?:\s+и\s+(?:фото|видео))?'
_RE_CREDIT_HEAD = re.compile(r'^[\W_]*' + _CREDIT_WORD + r'\s*(?::|\s[—–-]\s)')
_RE_CREDIT_FROM = re.compile(
    r'^[\W_]*(?:фото|видео|скриншот|снимок)\s+(?:из|от|прислал\w*|сделал\w*|предоставлен\w*)\b[^.!?:]*$')
_RE_CREDIT_READER = re.compile(
    r'^[\W_]*(?:'
    r'(?:(?:сообщение|пост|вопрос|история)\s+)?(?:от\s+)?(?:наш\w*\s+)?подписчи\w*'
    r'|(?:прислан\w*|прислал\w*)\s+(?:наш\w*\s+)?подписчи\w*'
    r'|(?:сообщает|рассказывает|пишет|переживает|делится|спрашивает)\s+(?:наш\w*\s+)?подписчи\w*'
    r'|(?:за\s+фото\s+)?спасибо\s+(?:наш\w*\s+)?подписчи\w*'
    r')[\W_]*$')
CREDIT_MAX_WORDS = 8

# Защитные паттерны
_RE_PHOTO_CREDIT = re.compile(r'^📸')
_RE_LOCATION     = re.compile(r'^📍')

# Строка — разделитель «—» или «–» отдельно (после удаления подписей)
_RE_DASH_ONLY = re.compile(r'^\s*[—–-]{1,3}\s*$')

# Строка содержит только ссылку + источник-разделитель (Вести-Кузбасс | Новости | url)
_RE_SOURCE_LINE = re.compile(
    r'^[^a-zA-Zа-яА-Я0-9]*'           # необязательный мусор в начале
    r'[\w\s\-«»"\']+\|[\w\s\-|]+\|?\s*'  # "Источник | Раздел |"
    r'\S+\.(?:ru|com|net|org|info|рф)'  # домен в конце
    r'\s*$',
    re.IGNORECASE
)


def _is_source_credit(line: str) -> bool:
    s = line.strip()
    return (len(s) <= SOURCE_CREDIT_MAX_CHARS
            and not s.endswith(('.', '!', '?', '…'))         # законченная фраза — это новость
            and bool(_RE_SOURCE_CREDIT.match(_fold(s))))


def _is_credit(line: str) -> bool:
    s = _fold(line.strip())
    if len(s.split()) > CREDIT_MAX_WORDS:
        return False
    return bool(_RE_CREDIT_HEAD.match(s) or _RE_CREDIT_FROM.match(s) or _RE_CREDIT_READER.match(s))


def _is_protected(line: str) -> bool:
    s = line.strip()
    return bool(_RE_PHOTO_CREDIT.match(s) or _RE_LOCATION.match(s))


def _line_has_url(line: str) -> bool:
    return bool(_RE_URL.search(line) or _RE_MD_LINK_PAREN.search(line) or _RE_MD_LINK_PIPE.search(line))


def _line_word_count(line: str) -> int:
    """Количество слов в строке после удаления ссылок и спецсимволов."""
    clean = _RE_MD_LINK_PAREN.sub('', line)
    clean = _RE_MD_LINK_PIPE.sub('', clean)
    clean = _RE_URL.sub('', clean)
    return len(clean.split())


def _strip_links_inline(line: str) -> str:
    """Убирает ссылки из строки оставляя текст."""
    # [текст](url) → текст
    line = _RE_MD_LINK_PAREN.sub(r'\1', line)
    # [адрес|имя] (VK) → имя. До v0.4.0 оставался адрес и потом вырезался, а имя
    # пропадало: «Благодарим [vk.ru/…|Владимира Андреева], директора стадиона» -
    # «Благодарим, директора стадиона».
    line = _RE_MD_LINK_PIPE.sub(r'\2', line)
    # Прямые URL
    line = _RE_URL.sub('', line)
    # @упоминание вырезаем точечно, не всю строку целиком
    line = _RE_MENTION.sub('', line)
    # id123 / club123 / public123 — так же точечно
    line = _RE_VK_ADDRESS.sub('', line)
    # Хэштеги
    line = re.sub(r'#\w+', '', line)
    line = re.sub(r'\s{2,}', ' ', line)  # схлопываем двойной пробел после вырезания
    return line.strip()


# ---------------------------------------------------------------------------
# Фильтр рекламных постов
# ---------------------------------------------------------------------------

# Маркировка рекламы по закону: строка «Реклама: ИП …, ИНН …, ERID 2Vtz…» или
# токен erid (в том числе в ссылке «?erid=…»). 09.10 (#79): в 7754 постах
# max_parser 15 рекламных постов писали «ERID 2Vtz…» без двоеточия, прежнее
# правило их не узнавало, а промо-хвост вырезал строку маркировки, и пост шёл
# дальше рекламой без пометки.
# Токен erid - латиница и цифры, хотя бы одна цифра: «erid рекламодателя» в
# новости о маркировке токеном не считается. [^\S\n] - пробел без перевода строки.
_AD_POST_MARKERS = re.compile(
    r'\berid\b[^\S\n]*(?:[:：=—–-][^\S\n]*)?(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{6,}'   # erid: X, ERID X, Erid - X, ?erid=X
    r'|#реклама\b'
    r'|^[^\w\n]*реклама[.:]?[^\S\n]*$'                                       # «Реклама.» отдельной строкой
    r'|^[^\w\n]*реклама\b[^\n]{0,200}\b(?:инн|огрн)[^\w\n]{0,3}\d{10,15}',  # «Реклама: ООО …, ИНН 7606136796»
    re.IGNORECASE | re.MULTILINE
)

def is_ad_post(text: str) -> bool:
    """True, если пост помечен как реклама (маркировка по закону, #реклама)."""
    if not text:
        return False
    return bool(_AD_POST_MARKERS.search(text))


# Незакрытая markdown-ссылка в самом конце текста - "[текст](" без парной ")".
# Найдено 25.08 на живом посте: источник отправил рекламную ссылку, которую
# Telegram обрезал/смодерировал, мы честно скопировали обрубок. _RE_MD_LINK_PAREN
# требует закрывающую ")", поэтому такой обрубок не считается ссылкой вообще и
# проходит мимо всех правил ниже нетронутым. Ограничено концом текста намеренно -
# "[слово]" без открывающей "(" после могло быть легитимной пометкой источника.
_RE_MD_LINK_BROKEN_TAIL = re.compile(r'\[[^\]]*\]\(\s*$')



# ---------------------------------------------------------------------------
# Этапы очистки (v0.4.0, docs/architecture.md, «Очиститель»)
# ---------------------------------------------------------------------------
#
# Строка решается по назначению: куда ведёт её ссылка, есть ли в ней что-то,
# кроме ссылки, не название ли это источника, не призыв ли паблика. Длина
# абзаца и его место в посте признаками не служат: до v0.4.0 промо-подвал
# (_strip_promo_tail) и короткий хвост (_find_trailing_junk_lines) считали
# «короткий абзац со ссылкой или @ внизу» подписью и резали последнюю строку
# новостей (bots-core #5: «В самом военкомате @e1_news ответили…»).


@dataclass(frozen=True)
class Source:
    """Откуда пост: по нему очиститель узнаёт свои ссылки и своё имя.

    handle - короткое имя: имя канала Telegram без @ («news76») или номер
    группы VK со знаком («-57604288»). title - название, как его показывает
    площадка («Новости 24/7»). Пустое поле - этот признак не проверяется.
    """
    handle: str = ""
    title: str = ""


# Призывы паблика (этап 4): подписаться, прислать новость, читайте нас.
# Раньше это были маркеры промо-подвала (09.10): они работали только внизу поста
# и только со вторым признаком. Теперь строка решается где угодно, поэтому
# фразы, которые встречаются и в новостях («присылайте сведения в полицию»,
# «следите за новостями: воду дадут к вечеру»), срабатывают только в начале
# строки или с указанием, куда идти. Ревью 21.10: в середине поста резали
# «Новости тут же разлетелись…», «Полиция просит: присылайте…».
_CALL_ANYWHERE = [
    r'подпи(?:шись|шитесь|сывайтесь|сывайся)\b', r'подписк\w* на (?:наш|канал)', r'присоединяйся\b',
    r'присылать нам\b', r'присылайте нам\b', r'(?:прислать|предложить) (?:нам )?новост', r'предложка новост',
    r'пишите нам в (?:лс|личн|личк|бот|комментар|предложк|max|мах|макс|тг|телеграм|вк)',
    r'(?:в|на) нашем канале\b', r'публикуем(?: [\w-]+){0,3} в нашем\b',
    r'единственный настоящий канал',
    r'по вопросам (?:рекламы|сотрудничества|размещения рекламы)\b',
    r'следите за нами\b',
    r'следите за новостями\W{0,3}(?:[\w-]+\W+){0,2}(?:в|на)\s+(?:max|мах|макс|тг|telegram|телеграм|вк|нашем|нашей)\b',
]
_CALL_AT_START = [
    # «Присылайте нам…», «присылайте новости в бот»; «Присылайте показания счётчиков
    # до 25 числа» - объявление, не призыв паблика (ревью 21.10)
    r'присылайте\b(?=[^.!?\n]{0,60}\b(?:нам|новост\w*|бот\w*|предложк\w*|лс|личк\w*|личные|опубликуем)\b)',
    r'новости(?: [\w-]+){0,2} тут\b(?! же)\W*(?:[\w-]+\W*){0,2}$', r'в нашей группе\W*$', r'наш чат\W*$',
    # «Мы в Telegram 👉», «Мы в 📡 MAX, 💙 ВК. Не пропустите важные новости!» - дальше
    # только площадки; «Мы в ВК увидели жалобу жителей» - новость
    r'мы в(?:\W+(?:max|мах|макс|тг|telegram|телеграм\w*|вк|vk|вконтакте|ок|дзен\w*|и))+\W*(?:$|не пропустите)',
    r'отправить новость', r'расскажи свою новость(?!\s*[—–-])',
    r'читайте нас\b', r'вс[её] о\b.{0,30}[👉➡]',
    # «Больше видео происшествия в источнике: …», «Еще больше горячих новостей … в МАКС»
    # «Больше половины новостей в ВК — фейки» - новость: только «у нас», «в нашем»,
    # «в источнике»; «… в MAX» со стрелкой или двоеточием ловят площадки
    r'(?:ещ[её] )?больше(?! \d)\b.{0,40}\b(?:новост\w*|видео)\b.{0,50}'
    r'\b(?:в нашем|в нашей|у нас в|в источнике)\b',
]
_RE_SUBSCRIBE_START = _compile_folded([r'^[\W_]*подписаться\b'])
SUBSCRIBE_SHORT_WORDS = 4         # «ПОДПИСАТЬСЯ НА РАДАР»
_RE_CALL = _compile_folded([r'\b' + p for p in _CALL_ANYWHERE]
                           + [r'^[\W_]*' + p for p in _CALL_AT_START])

# Призыв в комментарии (решение 20.10) - отдельное предложение: «Дорожные службы
# перешли на зимний режим. А вы сменили резину? Делитесь в комментариях!» -
# вырезается только это предложение, вопрос к читателю остаётся.
_RE_COMMENT_CALL = _compile_folded([
    r'(?:^|[^\w])(?:пишите|напишите|делитесь|поделитесь|расскажите|рассказывайте|сообщайте|скидывайте|'
    r'оставляйте|присылайте)\b[^.!?\n]{0,60}\bв\s+коммент',
    r'\bв\s+коммент\w*\s*[👇⬇⤵]',
])

# «… в канале главы города в MAX:» - подводка к ссылке; призыв, только если
# строка кончается двоеточием или стрелкой. Предложение «рассказал в своём
# канале в «Макс» губернатор …» - новость.
_RE_CHANNEL_LEAD = _compile_folded([
    r'\b(?:в|на) канале\b.{0,60}\b(?:max|мах|макс|вконтакте|вк|telegram|телеграм|тг)\b',
])

# Площадки, где «есть» паблик. Строка - список площадок через разделитель
# («Telegram | MAX | ЧАТ | VK», «📲 БГ в MAX || БГ в VK») или короткая подводка,
# которая кончается «в MAX» и начинается с «мы/наш/нас» или 📲, либо кончается
# двоеточием, тире или стрелкой («Больше оперативных новостей – у нас в MAX:»).
# Заголовок о площадках («Мошенники атакуют пользователей в ВК и Телеграме»,
# «Губернатор Максим Егоров ответил жителям в ТГ») - новость (ревью 21.10).
_PLATFORM = _fold_pattern(
    r'(?:max|мах|макс(?:е|а|у|ом)?|вк|vk|вконтакте|telegram|телеграм\w*|тг|tg|ок|одноклассник\w*|дзен\w*)')
_RE_PLATFORM = re.compile(r'(?<![\w-])' + _PLATFORM + r'(?![\w-])')
_RE_ENDS_IN_PLATFORM = re.compile(r'\b(?:в|на)\s+' + _PLATFORM + r'(?![\w-])\W*$')
_RE_PLATFORM_SEPARATOR = re.compile(r'[|•·/]')
# В списке площадок, кроме самих площадок, - не больше стольких слов («⭐️
# Telegram | MAX | ЧАТ | VK», «Наши соцсети MAX|ВК|ОК»). «Telegram | MAX | VK —
# какой мессенджер выбрали россияне» - заголовок (ревью 21.10).
PLATFORM_LIST_OTHER_WORDS = 3
PLATFORM_SEGMENT_MAX_WORDS = 4    # «⚡️Че по Ростову: Telegram | Max | Связь» - пункты коротких списков
_RE_SMALL_WORD = re.compile(r'^(?:в|на|и|мы|нас|наш\w*|у|тут|здесь)$')
_RE_LEAD_END_NO_COLON = re.compile(r'(?:[—–-]|[☝👇👆👉👈➡⬇⬆🔽🔼▼▲⤵][\U0001F3FB-\U0001F3FF\uFE0F]*)\W*$')
PLATFORM_LINE_MAX_WORDS = 8
_RE_PROMO_HINT = re.compile(r'^\W*[📲📱]')
_RE_WE_HINT = re.compile(r'^\W*(?:мы|нас|наш\w*)\b')
WE_HINT_MAX_WORDS = 5             # «Наши новости в ВК:»; «Нас обманули, жалуются жители в ВК» - новость
# Строка из одних знаков («____», «[», «⠀») - мусор везде; из эмодзи - только в
# конце поста (украшение посреди текста остаётся).
_RE_NO_TEXT = re.compile(r'^[\W_]*$')
_RE_PICTOGRAPH = re.compile(r'[\U0001F000-\U0001FAFF☀-➿⬀-⯿⏩-⏺]')

_RE_LEAD_END = re.compile(r'(?::|[—–-]|[☝👇👆👉👈➡⬇⬆🔽🔼▼▲⤵][\U0001F3FB-\U0001F3FF️]*)\W*$')

# «Не грузится телеграм?», «Тормозит телеграм?», «ТГ нестабилен —» - подводка к
# ссылке на MAX. Только короткая строка-вопрос или восклицание: «В Москве начали
# замедлять телеграм» - новость.
_RE_TG_SLOW = _compile_folded([
    r'(?:тормозит|не грузится|не грузит|замедля\w*|нестабилен|плохо грузит)\W+(?:телеграм\w*|telegram|тг)\b',
    r'(?:не грузятся|не грузится)\W+видео|видео\W+не грузится',
    r'\b(?:телеграм\w*|telegram|тг)\W+(?:тормозит|не грузится|замедля\w*|нестабилен|плохо грузит)',
])
TG_SLOW_MAX_WORDS = 6

# «Подробнее тут», «Подробности на сайте», «Читайте далее на сайте» - отсылка
# без ссылки или с вырезанной ссылкой (этап 6).
_RE_READ_MORE = _compile_folded([
    r'^\W*(?:подробнее|подробности|детали|полная программа|полный текст)\b[^.!?]{0,30}'
    r'\b(?:тут|здесь|по ссылке|на (?:нашем )?сайте|в источнике|в нашем)\b\W*$',
    r'^\W*читайте (?:далее|полностью|подробнее|продолжение)\b[^.!?]{0,20}$',
    # «Продолжение на нашем сайте», «Подробнее об имуществе … читайте на нашем сайте»
    r'^\W*(?:продолжение|подробнее|подробности|полн\w+ (?:текст|верси\w+|список))\b[^.!?]{0,60}\bна нашем сайте\W*$',
    r'^\W*(?:или )?на нашем сайте\W*$', r'^\W*(?:читать|читайте) подробнее на сайте\W*$',
])
# Одно слово «Подробнее», «Ссылка» - огрызок только там, где была ссылка:
# «Подробности:» над списком без ссылки - заголовок списка.
_RE_LONE_REFERENCE = _compile_folded([r'^\W*(?:подробнее|подробности|читать далее|ссылка)\W*$'])
_RE_BRACKET_REFERENCE = _compile_folded([r'^\W*\[(?:ссылка|подробнее|читать|тут)\]\W*$'])  # «[Ссылка]» без адреса

# Ссылки в строке: [текст](url), [url|текст] (VK), голый адрес. Границы длины -
# против медленного разбора строк вида «[a](» тысячи раз (ревью 21.10).
_RE_LINK_TARGET = re.compile(
    r'\[[^\]\n]{0,300}\]\(([^)\s]{1,500})\)'
    r'|\[((?:https?://)?[^|\]\s]{1,500})\|'
    r'|(https?://\S+|(?:t|telegram)\.me/\S+|max\.ru/\S+|vk\.(?:com|ru|cc|me)/\S+)',
    re.IGNORECASE,
)
# Ссылки «к нам» у любого источника: MAX, приглашение, бот, переписка ВК. По
# ним подводка к вырезанной ссылке («Новости про работу и немного юмора:
# max.ru/…») узнаётся огрызком без слов-признаков (этап 6).
_RE_PROMO_TARGET = re.compile(
    r'max\.ru/|t\.me/\+|telegram\.me/\+|t\.me/joinchat|/join/|vk\.me/'
    r'|(?:t\.me|telegram\.me)/\w*bot\b|\?start=|\?startapp=',
    re.IGNORECASE,
)
# Подборка «читайте также» (этап 2, решение 20.10): DIGEST_MIN_LINES и больше
# подряд идущих строк-пунктов со ссылкой на свои посты - режется целиком. Пункт -
# заголовок, а не новость: не длиннее DIGEST_ITEM_MAX_WORDS слов. Новость со
# ссылкой «как мы писали ранее» внутри длиннее (ревью 21.10).
DIGEST_MIN_LINES = 3
DIGEST_ITEM_MAX_WORDS = 20
# Ссылка на отдельный пост любого канала или группы: t.me/имя/123, vk.ru/wall-1_2.
# Подборка чужих постов («🥂 [Безлимитное игристое к завтраку](t.me/…/123)», 3 и
# больше пунктов со значком, почти целиком из ссылки) - то же «читайте также»: в
# канале остаются заголовки без текста (замер 21.10).
_RE_ANY_POST = re.compile(r'(?:t|telegram)\.me/(?!c/)[\w-]+/\d+|wall-?\d+_\d+', re.IGNORECASE)
# Пункт подборки начинается со значка («🔘», «⏺», «•», «▪️», «➡️», «-») или почти
# весь - текст ссылки. Три коротких предложения подряд со ссылками «как мы писали»
# - это рассказ, а не подборка (ревью 21.10).
_RE_ITEM_MARKER = re.compile(r'^\s*(?:[^\w\s\[(«"]|-\s)')


def _visible_words(line: str) -> int:
    return len([w for w in _strip_links_inline(line).split() if re.search(r'\w', w)])


def _link_text_share(line: str) -> float:
    inside = sum(len(m.group(1).split()) for m in _RE_MD_LINK_PAREN.finditer(line))
    total = len(_strip_links_inline(line).split())
    return inside / total if total else 0.0

_RE_INVISIBLE = re.compile(r'[⠀​-‏⁠﻿]')


def _link_targets(line: str) -> List[str]:
    return [next(g for g in m.groups() if g) for m in _RE_LINK_TARGET.finditer(line)]


# Адреса каналов и площадок (не статей): t.me, max.ru, сокращатели VK, Дзен,
# страница VK без записи (vk.ru/club1, vk.ru/news76; vk.ru/wall-1_2 - запись).
_RE_CHANNEL_TARGET = re.compile(
    r'(?:t|telegram)\.me/(?![\w-]+/\d)|max\.ru/|vk\.(?:cc|me)/|dzen\.ru/|ok\.ru/'
    r'|vk\.(?:com|ru)/(?!wall-?\d|video-?\d|photo-?\d|album-?\d|@)',
    re.IGNORECASE,
)


_RE_VK_MENTION = re.compile(r'(?:id|club|public)\d+$')
_RE_LIST_ITEM = re.compile(r'^\s*(?:[-–—•▪▫◦*·]|\d+[.)])\s')     # «- Музей кружева», «2. Дом-музей»


def _is_foreign(url: str, source: Source) -> bool:
    """Ссылка на статью или запись чужого источника, или упоминание VK вида
    id123/club123 (у него в строке остаётся имя)."""
    return not (_RE_CHANNEL_TARGET.search(url) or _RE_PROMO_TARGET.search(url) or _is_own_post(url, source))


def _is_own_post(url: str, source: Source) -> bool:
    """Ссылка на отдельный пост своего источника: t.me/news76/123,
    vk.ru/wall-123_45; закрытый канал Telegram по номеру - t.me/c/123/45."""
    handle = source.handle.lower().lstrip('@')
    if not handle:
        return False
    u = url.lower()
    if handle.lstrip('-').isdigit():
        num = handle.lstrip('-')
        return bool(re.search(rf'wall-{num}_\d+|(?:t\.me|telegram\.me)/c/{num}/\d+', u))
    return bool(re.search(rf'(?:t\.me|telegram\.me)/{re.escape(handle)}/\d+', u))


def _name_key(text: str) -> str:
    """Название для сравнения: без регистра, эмодзи, знаков и невидимых символов."""
    s = _fold(_RE_INVISIBLE.sub('', text))
    return ' '.join(re.findall(r'[\w@]+', s)).replace('_', ' ').strip()


# После названия допускается только «в MAX», «в ТГ» («Что там в Калининграде в
# MAX»), но не обычные слова: «Великий Новгород встретил первый снег» - новость.
_RE_NAME_TAIL = re.compile(r'^(?:(?:в|на|и)\s+)?' + _PLATFORM + r'(?:\s+(?:и\s+)?' + _PLATFORM + r')*$')


def _is_own_name(line: str, source: Source) -> bool:
    """Строка - название источника («Жесть Курск -», «Новости 24/7⠀»). Название
    из одного слова - обычно город, им строка-подпись не узнаётся («Казань.» в
    конце поста - дата-строка, ревью 21.10); короче 4 букв - тоже нет."""
    key = _name_key(line)
    title = _name_key(source.title)
    if not key or len(title) < 4 or len(source.title.split()) < 2:   # «Ханты-Мансийск» - одно слово
        return False
    if key == title:
        return True
    return key.startswith(title + ' ') and bool(_RE_NAME_TAIL.match(key[len(title) + 1:]))


def _line_stage(line: str, source: Source) -> str:
    """Этап, который вырезает строку целиком, или '' - строка остаётся."""
    s = line.strip()
    if not s:
        return ''
    if _is_credit(s):                    # раньше защиты: «📸 Фото: от подписчика» тоже подпись
        return 'credit'
    folded = _fold(s)
    if _RE_SOURCE_LINE.match(s) or _RE_STRONG_SIGNATURE.search(folded):
        return 'signature'
    if _RE_AD.search(folded):
        return 'ad_phrase'
    if _matches_outside_quotes(_RE_COMMENT_CALL, s):    # раньше общих призывов: режется одно предложение
        return 'comment_call'
    if _RE_CALL.search(folded):          # раньше защиты: «📸 Прислать новость:»
        return 'call'
    if _RE_SUBSCRIBE_START.search(folded) and (_line_has_url(s) or _RE_LEAD_END.search(s) or '|' in s
                                               or len(s.split()) <= SUBSCRIBE_SHORT_WORDS):
        return 'call'                    # «Подписаться на ЧП Нижневартовск -», «🔴 Подписаться | …»
    if _RE_WEAK_SIGNATURE.search(folded):
        return 'signature_weak'
    if _is_protected(s):
        return ''
    if _RE_DASH_ONLY.match(s):
        return 'leftover'
    if _RE_PHONE.search(s):
        return 'phone'
    if _RE_HASHTAG_LINE.match(s):
        return 'hashtag'
    if _is_own_name(s, source):
        return 'own_name'
    if _RE_CHANNEL_LEAD.search(folded) and _RE_LEAD_END.search(s):
        return 'call'
    words = _line_word_count(s)
    if _RE_TG_SLOW.search(folded) and words <= TG_SLOW_MAX_WORDS and s.rstrip()[-1:] in '?!—–-:👇⬇👉':
        return 'call'
    if _RE_ARROW_TAIL.search(s) and words <= 4:
        return 'call'
    targets = _link_targets(s)
    visible = _fold(_strip_links_inline(s))              # текст ссылок остаётся, адреса - нет
    platforms = len(_RE_PLATFORM.findall(visible))
    vwords = re.findall(r'[\w-]+', visible)
    if platforms and len(vwords) <= PLATFORM_LINE_MAX_WORDS:
        others = [w for w in vwords if not _RE_PLATFORM.fullmatch(w) and not _RE_SMALL_WORD.match(w)]
        # «Глава региона ответил жителям в ТГ:» над цитатой - заголовок; двоеточие
        # считается подводкой только со ссылкой в строке (ссылку на следующей
        # строке ловит правило подводок в _clean_once)
        lead = bool(_RE_LEAD_END_NO_COLON.search(s)) or (s.rstrip().endswith(':') and bool(targets))
        segments = [x for x in _RE_PLATFORM_SEPARATOR.split(visible) if x.strip()]
        is_list = len(segments) >= 2 and all(len(re.findall(r'[\w-]+', x)) <= PLATFORM_SEGMENT_MAX_WORDS for x in segments)
        if ((platforms >= 2 and _RE_PLATFORM_SEPARATOR.search(visible)
             and (len(others) <= PLATFORM_LIST_OTHER_WORDS or is_list))
                or (_RE_ENDS_IN_PLATFORM.search(visible)
                    and (lead or _RE_PROMO_HINT.search(visible)
                         or (_RE_WE_HINT.search(visible) and len(vwords) <= WE_HINT_MAX_WORDS)))):
            return 'platform'
    if _RE_TG_SLOW.search(folded) and platforms >= 2:     # «ТГ нестабилен — … без сбоев в MAX»
        return 'platform'
    if _RE_NO_TEXT.match(s) and not _RE_PICTOGRAPH.search(s):   # «____», «[», «⠀»
        return 'leftover'
    if targets or _line_has_url(s):
        # Ссылка на чужую статью или упоминание VK с именем - слова ссылки часть
        # строки: «В Челябинске открыли [мост на Черкасской]» - заголовок. Ссылка на
        # канал, MAX, приглашение, бот или свой пост - её текст не считается: «[ПЛН
        # в MAX](max.ru/…)» - подпись (ревью 21.10; до v0.4.0 так считались все).
        if all(_is_foreign(u, source) for u in targets):
            words = len([w for w in _strip_links_inline(s).split() if re.search(r'\w', w)])
        # строка из упоминаний VK с именами («- [club…|Музей кружева]») - список, не подпись
        if words <= 3 and not (targets and all(_RE_VK_MENTION.match(u) for u in targets)
                               and _RE_LIST_ITEM.match(s)):
            return 'link'
    if _RE_MENTION.search(s) and len(_RE_MENTION.sub('', s).split()) <= 3:
        return 'link'
    if _RE_READ_MORE.search(folded) or _RE_BRACKET_REFERENCE.search(folded):
        return 'leftover'
    return ''


# Что осталось от строки после вырезания ссылок и адресов (этап 6):
# «Видео в Макс:», «Ранее:», «👁 Подробности в нашей группе:», «Фото .».
_RE_DANGLING_LEAD = re.compile(
    r'^[^\w]*[\w\s,«»"\'-]{0,60}(?::|\s[—–-]|[☝👇👆👉👈➡⬇⬆🔽🔼▼▲⤵])[^\w]*$')
DANGLING_MAX_WORDS = 6
DANGLING_PROMO_MAX_WORDS = 8      # подводка к ссылке на свой пост, в MAX или бот («И второй айфон за подписку вот тут 👉»)
# Подводка длиннее трёх слов - огрызок, только если говорит о ссылке, а не о
# событии: «Подробности вчерашнего инцидента в Сосновке:» - да, «Мэр Иванов
# объявил о повышении тарифов:» над списком - нет (ревью 21.10).
DANGLING_ANY_MAX_WORDS = 3
_RE_DANGLING_TOPIC = _compile_folded([
    r'\b(?:подробн\w*|видео|фото\w*|ссылк\w*|сайт\w*|тут|здесь|max|мах|макс\w*|тг|telegram|телеграм\w*|вк'
    r'|канал\w*|групп\w*|источник\w*|ранее|участвова\w*|купить|записаться|регистр\w*|заявк\w*|написать'
    r'|опрос|прочесть|прочитать|читайте|смотрите)\b',
])
_RE_LONE_MEDIA_WORD = re.compile(r'^\W*(?:фото|видео|ссылка|источник)\W*$')


def _is_leftover(stripped: str, had_link: bool, promo_link: bool = False) -> bool:
    if not had_link:
        return False
    s = stripped.strip()
    if _RE_EMPTY_REMAINDER.match(s):
        return True
    f = _fold(s)
    if _RE_LONE_MEDIA_WORD.match(f) or _RE_READ_MORE.search(f) or _RE_LONE_REFERENCE.search(f):
        return True
    if not _RE_DANGLING_LEAD.match(s):
        return False
    words = len([w for w in s.split() if re.search(r'\w', w)])
    return (words <= DANGLING_ANY_MAX_WORDS
            or (promo_link and words <= DANGLING_PROMO_MAX_WORDS)
            or (words <= DANGLING_MAX_WORDS and bool(_RE_DANGLING_TOPIC.search(f))))


# Конец предложения: знак и пробел или сразу заглавная («…ДТП.Пишите…»).
# Что вырезано под подводкой: ссылка «к нам» (канал, MAX, бот, свой пост),
# площадка, подборка, призыв со ссылкой. Ссылка на чужую статью - 'link_foreign'.
_LINK_STAGES = {'link', 'platform', 'digest', 'call_link'}


def _below_kind(stage: str, line: str, source: Source) -> str:
    targets = _link_targets(line)
    if stage == 'link' and targets and all(_is_foreign(u, source) for u in targets):
        return 'link_foreign'
    if stage == 'call':
        return 'call_link' if targets else 'call'
    return stage


def _is_lead_in(line: str) -> bool:
    s = line.strip()
    return (bool(s) and bool(_RE_DANGLING_LEAD.match(s))
            and len([w for w in s.split() if re.search(r'\w', w)]) <= DANGLING_MAX_WORDS)


# Конец предложения: знак и пробел или сразу заглавная («…ДТП.Пишите…»), но не
# после сокращения («на ул. Ленина», «г. Тюмень», «д. 5»).
_RE_SENTENCE_END = re.compile(
    r'(?<!\bул\.)(?<!\bпр\.)(?<!\bг\.)(?<!\bд\.)(?<!\bт\.)(?<!\bим\.)(?<!\bст\.)(?<!\bпос\.)(?<!\bобл\.)(?<!\bпл\.)'
    r'(?<=[.!?…])(?:\s+|(?=[А-ЯЁA-Z]))')
_RE_QUOTE = re.compile(r'«[^»\n]*»|"[^"\n]*"')
_RE_TRAILING_POINTER = re.compile(r'(?:\s*[☝👇👆👉👈➡⬇⬆🔽🔼▼▲⤵][\U0001F3FB-\U0001F3FF\uFE0F]*)+\s*$')


def _matches_outside_quotes(regex, text: str) -> bool:
    """Призыв в кавычках - цитата («Мэр ответил: «Пишите в комментариях»»)."""
    return bool(regex.search(_fold(_RE_QUOTE.sub(' ', text))))


def _drop_call_sentences(line: str, is_call=None, max_words: int = 0):
    """Строка без предложений-призывов, если в ней есть и другие предложения:
    «Дорожные службы перешли на зимний режим. А вы сменили резину? Делитесь в
    комментариях!» - остаются первые два. None - призыв занимает всю строку.
    max_words - режется только предложение не длиннее (0 - любое)."""
    if is_call is None:
        is_call = lambda x: _matches_outside_quotes(_RE_COMMENT_CALL, x)  # noqa: E731
    sentences = [x for x in _RE_SENTENCE_END.split(line.strip()) if x]
    keep = [x for x in sentences
            if not (is_call(x) and (not max_words or len(x.split()) <= max_words))]
    if not keep or len(keep) == len(sentences):
        return None
    return _RE_TRAILING_POINTER.sub('', ' '.join(keep))       # стрелка указывала на призыв


# Подпись - строка короткая. В длинной строке фраза подписи или призыва режет
# только своё короткое предложение, а внутри длинного предложения - ничего:
# «…сообщил губернатор Георгий Филимонов в своём канале в МАКС.» и «Не
# переходите по ссылкам…» - новости (ревью 21.10; v0.3.0 резал всю строку).
SIGNATURE_LINE_MAX_WORDS = 12


def _is_weak_signature(sentence: str) -> bool:
    return bool(_RE_WEAK_SIGNATURE.search(_fold(sentence)))


def _digest_lines(lines: List[str], source: Source) -> set:
    """Строки подборки «читайте также»: DIGEST_MIN_LINES и больше пунктов подряд
    (между ними могут быть пустые строки), пункт - строка со ссылкой на свой пост
    не длиннее DIGEST_ITEM_MAX_WORDS слов."""
    found: set = set()
    run: List[int] = []
    for i, line in enumerate(lines + ['-']):
        if not line.strip():
            continue
        targets = _link_targets(line)
        own = any(_is_own_post(u, source) for u in targets)
        other = any(_RE_ANY_POST.search(u) for u in targets)
        if ((own or other)
                and len(re.findall(r'\w+', _strip_links_inline(line))) <= DIGEST_ITEM_MAX_WORDS
                and ((own and (_RE_ITEM_MARKER.match(line) or _link_text_share(line) >= 0.5))
                     or (_RE_ITEM_MARKER.match(line) and _link_text_share(line) >= 0.5))):
            run.append(i)
            continue
        if len(run) >= DIGEST_MIN_LINES:
            found.update(run)
        run = []
    return found


def _clean_once(text: str, source: Source, trace) -> str:
    # Обрубленная в конце markdown-ссылка - режем сразу
    while _RE_MD_LINK_BROKEN_TAIL.search(text):
        text = _RE_MD_LINK_BROKEN_TAIL.sub('', text).rstrip()

    # Убираем Markdown bold/italic и одиночные **
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text, flags=re.DOTALL)
    text = re.sub(r'__(.+?)__', r'\1', text)
    text = re.sub(r'\*\*', '', text)

    lines = text.split('\n')
    digest = _digest_lines(lines, source)

    kept: List = [None] * len(lines)         # очищенная строка или None - вырезана
    stages: List[str] = [''] * len(lines)
    for i, line in enumerate(lines):
        if i in digest:
            trace.append(('digest', line))
            stages[i] = 'digest'
            continue
        stage = _line_stage(line, source)
        if stage == 'comment_call':
            rest = _drop_call_sentences(line)
            if rest is not None:         # призыв - одно предложение из нескольких; остальное не трогаем
                trace.append(('comment_call', line))
                line, stage = rest, ''
        elif stage == 'signature_weak':
            stage = 'signature'
            if _visible_words(line) > SIGNATURE_LINE_MAX_WORDS:
                rest = _drop_call_sentences(line, _is_weak_signature, SIGNATURE_LINE_MAX_WORDS)
                if rest is not None:
                    trace.append(('signature', line))
                line, stage = (rest if rest is not None else line), ''
        if stage:
            trace.append((stage, line))
            stages[i] = _below_kind(stage, line, source)
            continue
        had_link = bool(_line_has_url(line) or _RE_MENTION.search(line) or _RE_VK_ADDRESS.search(line))
        stripped = _strip_links_inline(line)
        promo_link = any(_RE_PROMO_TARGET.search(u) or _is_own_post(u, source) for u in _link_targets(line))
        if _is_leftover(stripped, had_link, promo_link):
            trace.append(('leftover', line))
            stages[i] = 'leftover'
            continue
        kept[i] = stripped
        stages[i] = 'kept'

    # Подводка к ссылкам на следующих строках: «Подробнее:» и под ней адрес. Все
    # строки под подводкой до конца абзаца вырезаны как ссылки - подводка тоже
    # огрызок. «Суббота:» над списком, где что-то осталось, - заголовок списка.
    for i, line in enumerate(kept):
        if line is None or not _is_lead_in(line):
            continue
        topic = bool(_RE_DANGLING_TOPIC.search(_fold(line)))
        start = i + 1
        if start < len(lines) and not lines[start].strip():
            # «Подробнее:», пустая строка, адрес - через пустую строку только подводка
            # со словом о ссылке: «Тем временем парк:» - подпись к фото над подписью канала
            if not topic:
                continue
            start = next((j for j in range(start, len(lines)) if lines[j].strip()), len(lines))
        below = []
        for j in range(start, len(lines)):
            if not lines[j].strip():
                break
            below.append(j)
        # без слова о ссылке - только над ссылками «к нам»: «Мэр сделал заявление:» и
        # под ним ссылка на чужой пост - заголовок (ревью 21.10)
        allowed = _LINK_STAGES | ({'link_foreign'} if topic else set())
        if below and all(stages[j] in allowed for j in below):
            trace.append(('leftover', lines[i]))
            kept[i] = None

    cleaned = [line for line in kept if line is not None]

    # Схлопываем множественные пустые строки
    result_lines: List[str] = []
    empty_count = 0
    for line in cleaned:
        if line.strip() == '':
            empty_count += 1
            if empty_count <= 1:
                result_lines.append('')
        else:
            empty_count = 0
            result_lines.append(line)

    while result_lines and (result_lines[-1].strip() == '' or _RE_NO_TEXT.match(result_lines[-1])):
        if result_lines[-1].strip():
            trace.append(('leftover', result_lines[-1]))    # «🙏», «😊😊😊» в конце поста
        result_lines.pop()

    # «источник …» последней строкой — чужой канал (см. _RE_SOURCE_CREDIT);
    # под ней может открыться следующая такая же
    while result_lines and _is_source_credit(result_lines[-1]):
        trace.append(('signature', result_lines.pop()))
        while result_lines and result_lines[-1].strip() == '':
            result_lines.pop()

    return '\n'.join(result_lines).strip()


# Вырезанная строка может открыть новую последнюю строку, а разметка внутри
# разметки («____🤔____») снимается за два прохода, поэтому очистка повторяется,
# пока текст меняется: clean_text(clean_text(x)) == clean_text(x) (#79, часть 2).
# Каждый проход только убирает, поэтому повторы кончаются; предел - на случай
# ошибки в правиле, на настоящих постах хватает двух проходов.
MAX_PASSES = 10


def explain(text: str, source: Source = Source()) -> list:
    """Вырезанные строки с этапом, который их вырезал: [(этап, строка), ...].
    Для scripts/cleaner_diff.py и разбора жалоб."""
    trace: list = []
    if text:
        _clean(text, source, trace)
    return trace


def _clean(text: str, source: Source, trace: list) -> str:
    for _ in range(MAX_PASSES):
        cleaned = _clean_once(text, source, trace)
        if cleaned == text:
            break
        text = cleaned
    return text


def clean_text(text: str, source: Source = Source()) -> str:
    """Очищает текст поста от подписей, ссылок, призывов и рекламных строк.

    source - откуда пост (Source): по нему узнаются подборка ссылок на свои
    посты и строка с названием источника. Без него эти два признака не
    проверяются, остальные работают.
    """
    if not text:
        return text
    return _clean(text, source, [])
