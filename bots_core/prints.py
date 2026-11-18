"""Отпечатки поста: точный и по словам - одна правда о повторах для обоих ботов (с v0.9.0).

Зачем. Источники города публикуют одну новость, пересказывая её своими
словами. До v0.9.0 боты ловили только копию буква в букву: хеш всего текста
различается от одного слова. Замер max_parser 11-18.11.2026 (10 109 постов,
33 города): каждый пятый собранный пост пересказывал уже взятый пост своего
города, одна новость выходила в канал дважды 19 раз за неделю.

Два отпечатка одного текста, каждый для своего:
  exact(text) - хеш текста без регистра, знаков и эмодзи: копия буква в
                букву. Считается так же, как до v0.9.0 в max_parser
                (`utils/dedup.py`): старые отпечатки бота остаются годными.
  words(text) - основы слов со счётом: пересказ. Похожесть двух постов -
                `similarity`, повтор - похожесть не ниже THRESHOLD.

Похожесть - косинус векторов, где слово весит тем больше, чем реже оно
встречается в постах (TF-IDF): «Каретников», «Узембаево», номер дома решают,
«Тюмень» и «ДТП» почти не весят. Частоты слов (`Weights`) бот считает по своим
отпечаткам за срок их хранения; ядро базы не знает.

Основа слова - стеммер Snowball для русского: «Кременкуле» и «Кременкуль» -
одно слово. Приёмы, которыми источник прячет копию, снимаются до разбора (только
у отпечатка по словам - точный остаётся прежним): латинские буквы вместо
русских внутри слова («Воронeже оштрафовaли», «ТЮMEНИ» - те же двойники, что у
очистителя), невидимые знаки внутри слова (пробел нулевой ширины, мягкий
перенос) и знаки ударения; слово целиком латиницей («Timeweb») не трогается.

Порог и способ выбраны по замеру 18.11.2026 на постах max_parser (решение
владельца: «лучше потерять новость, чем пропустить дубль»; развитие сюжета -
«задержан», потом «арестован» - тоже повтор):
- обрезка слова до 5 букв против Snowball, вес заголовка (первая строка
  трижды) - на 120 размеченных парах у границы и по постам всей недели.
  Snowball точнее (на пороге 0,30: 11 ложных против 15 при тех же пойманных);
  вес заголовка на размеченных парах помогал, а по постам добавил в основном
  шум (короткие посты, «Доброе утро», совпавшее название улицы) - отвергнут;
- порог: посты с лучшей похожестью 0,27-0,30 - дубли примерно в 2 случаях из
  3, ниже 0,27 - около четверти. Отсеивается около трети собранных постов;
  известная цена - рубрики («Доброе утро» с погодой) и прогнозы на разные
  дни: похожи, а новости разные.
Тексты короче MIN_WORDS слов отпечатков не имеют: короткие рубрики законно
повторяются изо дня в день.

Набор размеченных пар - tests/data/repeats.json: порог или способ меняется
только вместе с ним (что стало дублем и что перестало).
"""
import hashlib
import json
import math
import re
import threading
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import NamedTuple, Optional

import snowballstemmer

MIN_WORDS = 8             # короче - не сравнивается ни одним отпечатком
THRESHOLD = 0.27          # похожесть, с которой пост - повтор
MIN_WORD_LEN = 3          # короче - предлоги и союзы, смысла не несут

# Знаки и основные блоки эмодзи: \w в Python 3 уже включает кириллицу.
_RE_STRIP = re.compile(r'[^\w\s]|[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]')
_RE_SPACE = re.compile(r'\s+')
# Слово, где есть и русские, и латинские буквы, - подмена; латинские двойники
# русских букв меняются на русские. Двойник в нижнем регистре: текст уже без регистра.
_RE_MIXED = re.compile(r'\b(?=\w*[а-яё])(?=\w*[a-z])\w+\b')
_TWINS = str.maketrans('aceopxykmhtb', 'асеорхукмнтв')     # как у очистителя (cleaner._LATIN_LOOKALIKES)
# Невидимые знаки (категория Cf: пробел нулевой ширины, мягкий перенос, …) и
# знаки над буквой, оставшиеся после NFC (ударение): внутри слова они его рвут -
# убираются. Кроме селекторов вида эмодзи (U+FE00-FE0F): они стоят после значка,
# и значок, который Python считает буквой («ℹ️Такая»), склеился бы со словом -
# селектор становится пробелом.
_HIDDEN = {'Cf', 'Mn'}


def _unhide(ch: str) -> str:
    if '\ufe00' <= ch <= '\ufe0f' or '\U000e0100' <= ch <= '\U000e01ef':
        return ' '
    return '' if unicodedata.category(ch) in _HIDDEN else ch

# Стеммер Snowball держит разбираемое слово в себе: из двух потоков сразу
# (сбор Telegram и VK пишут посты одновременно) он путает слова. У каждого
# потока свой (ревью 18.11.2026: 938 неверных основ на 300 тысяч вызовов из
# трёх потоков с одним стеммером).
_local = threading.local()


@lru_cache(maxsize=200_000)
def _stem(word: str) -> str:
    """Основа слова. Snowball на чистом Python - около 1 мс на пост; слова в
    новостях повторяются, и с памятью на основы пост разбирается в разы
    быстрее (замер 18.11.2026). Память общая: основа слова одна для всех потоков."""
    stemmer = getattr(_local, 'stemmer', None)
    if stemmer is None:
        stemmer = _local.stemmer = snowballstemmer.stemmer('russian')
    return stemmer.stemWord(word)


def _plain(text: str) -> str:
    """Без регистра, знаков и эмодзи, пробелы схлопнуты. Основа точного
    отпечатка: менять нельзя - старые отпечатки ботов перестанут совпадать."""
    if not text:
        return ''
    return _RE_SPACE.sub(' ', _RE_STRIP.sub(' ', text.lower())).strip()


def exact(text: str) -> Optional[str]:
    """Точный отпечаток: SHA-256 текста без регистра, знаков и эмодзи; None -
    текст короче MIN_WORDS слов."""
    plain = _plain(text)
    if len(plain.split()) < MIN_WORDS:
        return None
    return hashlib.sha256(plain.encode('utf-8')).hexdigest()


def words(text: str) -> Optional[dict[str, int]]:
    """Отпечаток по словам: {основа слова: сколько раз}; None - текст короче
    MIN_WORDS слов (тот же счёт слов, что у точного: у текста либо оба
    отпечатка, либо ни одного). Пустой словарь возможен: в тексте только
    короткие слова и цифры."""
    if len(_plain(text).split()) < MIN_WORDS:     # тот же счёт, что у точного
        return None
    shown = ''.join(map(_unhide, unicodedata.normalize('NFC', text)))
    plain = _RE_MIXED.sub(lambda m: m.group(0).translate(_TWINS), _plain(shown))   # «ё» -> «е» делает Snowball
    tokens = [w for w in plain.split() if len(w) >= MIN_WORD_LEN]
    return dict(Counter(_stem(t) for t in tokens))


def dumps(print_words: Mapping[str, int]) -> str:
    """Отпечаток по словам для хранения в базе бота: одна строка JSON,
    слова по порядку (одинаковый текст - одинаковая строка)."""
    return json.dumps(dict(sorted(print_words.items())), ensure_ascii=False, separators=(',', ':'))


def loads(stored: str) -> dict[str, int]:
    """Обратно из строки базы."""
    return json.loads(stored)


class Weights:
    """Частоты слов: в скольких отпечатках встретилась каждая основа (df) и
    сколько отпечатков всего (docs). Бот считает их по своим отпечаткам за
    срок хранения (`count`) и пересчитывает раз в сутки: от вчерашних частот
    похожесть меняется в сотых долях. Веса слов считаются один раз, при
    создании: сравнение одного поста с тысячей - без логарифмов."""

    def __init__(self, df: Mapping[str, int], docs: int):
        self.df = df
        self.docs = docs
        if docs > 1:
            self._weights = {w: math.log(docs / min(max(n, 1), docs)) for w, n in df.items()}
            self._unknown = math.log(docs)
        else:
            self._weights = {}
            self._unknown = 1.0

    def weight(self, word: str) -> float:
        """Вес слова. Слово, которого в частотах нет (появилось после
        пересчёта), - самое редкое: встретилось один раз. Отпечатков нет или
        один - все слова весят одинаково."""
        return self._weights.get(word, self._unknown)


def count(prints: Iterable[Mapping[str, int]]) -> Weights:
    """Частоты по отпечаткам по словам (по всем городам бота: частота слова -
    свойство языка новостей, а не города)."""
    df: Counter = Counter()
    docs = 0
    for p in prints:
        df.update(p.keys())
        docs += 1
    return Weights(dict(df), docs)


Vector = dict[str, float]


def vector(print_words: Mapping[str, int], weights: Weights) -> Vector:
    """Вектор отпечатка длины 1: считается один раз и сравнивается со многими."""
    get, unknown = weights._weights.get, weights._unknown
    v = {w: n * get(w, unknown) for w, n in print_words.items()}
    norm = math.sqrt(sum(x * x for x in v.values()))
    return {w: x / norm for w, x in v.items()} if norm else {}


def cosine(a: Vector, b: Vector) -> float:
    """Похожесть двух векторов: 0 - ни одного общего слова, 1 - те же слова в той же доле."""
    if len(a) > len(b):
        a, b = b, a
    return min(1.0, sum(x * b.get(w, 0.0) for w, x in a.items()))


def similarity(a: Mapping[str, int], b: Mapping[str, int], weights: Weights) -> float:
    """Похожесть двух отпечатков по словам."""
    return cosine(vector(a, weights), vector(b, weights))


class Match(NamedTuple):
    key: object           # что бот передал вместе с отпечатком (номер поста и т.п.)
    score: float


def best_match(new: Mapping[str, int], candidates: Iterable[tuple[object, Mapping[str, int]]],
               weights: Weights) -> Optional[Match]:
    """Самый похожий из кандидатов (ключ, отпечаток), если похожесть не ниже
    THRESHOLD; иначе None. Ключ возвращается как есть: по нему бот пишет в
    лог, на что похож отсеянный пост."""
    target = vector(new, weights)
    best: Optional[Match] = None
    for key, other in candidates:
        score = cosine(target, vector(other, weights))
        if score >= THRESHOLD and (best is None or score > best.score):
            best = Match(key, score)
    return best
