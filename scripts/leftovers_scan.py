"""Строки с признаками мусора, которые выживают после очистки: ежемесячная проверка сопровождения.

Зачем (docs/maintenance.md). signatures_scan.py ищет повторы у источника, но
не видит редкое: призыв, который источник написал один раз, подводку к
вырезанной ссылке, строку о своём канале в MAX. Этот скрипт ищет такие строки
по словам-признакам (площадки, «наш канал», «присылайте», «предложка», стрелка
в конце, «по ссылке», «подпис…», «реклам…») во всём, что очиститель оставил.
Человек решает, мусор ли это; мусор - правилом очистителя, с тестом и замером
scripts/cleaner_diff.py. Автоматически ничего не режется.

Вход - та же выгрузка сырых текстов, что у scripts/cleaner_diff.py.
Посты с маркировкой рекламы (is_ad_post) пропускаются: их бот не берёт.

Запуск из папки bots-core:
    python scripts/leftovers_scan.py posts_raw.jsonl.gz

Замер 22.10.2026 (8675 постов max_parser и 10840 news_parser): на v0.4.1 -
около 300 разных строк, мусора паблика среди них около 60 (вошли в v0.4.2);
после v0.4.2 - 64 и 65 строк, это в основном новости со словами-признаками и
реклама без маркировки. Самые частые слова-признаки новостей («переходила
дорогу», «подписка о невыезде», «рекламный щит») отсеяны ниже.
"""
import argparse
import pathlib
import re
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bots_core import cleaner  # noqa: E402
from cleaner_diff import read_posts, source_of  # noqa: E402

_PLATFORM = r"(?:max|макс(?!им)\w*|мах|телеграм\w*|telegram|тг|tg|вк|vk|вконтакт\w*|дзен\w*)"
CLASSES = {
    "platform": rf"(?:\b(?:мы|нас|наш\w*)\b.{{0,40}}\b{_PLATFORM}\b|\b{_PLATFORM}\b.{{0,30}}(?:👉|👇|⬇|➡|\bтут\b|\bздесь\b|:\s*$))",
    "send_news": r"присылай|пришлите|предложк|пишите нам|напишите нам|свяжитесь с нами|стали очевидц"
                 r"|поделит\w* с нами|отправ\w* нам|жд[её]м ваш|в личные сообщения|в лс\b|в личку",
    "pointer_end": r"(?:👉|👇|⬇️?|➡️?|⤵️?|🔽)\s*$",
    "link_word": r"\bссылк\w*\W*$|^\W*ссылки\W*$|^\W*подробнее\W*$|вот тут\W*$|\bпереходи\b|\bжми\b|кликай",
    "subscribe": r"подпис(?:ывайся|ывайтесь|аться|ка на|ку\b|чик\w* канала)|подпишись|подпишитесь|за подписку",
    "ads": r"реклам\w*|рекламодател|erid|по вопросам|промокод",
}
_RE_CLASSES = {k: re.compile(v, re.IGNORECASE) for k, v in CLASSES.items()}
# Слова-признаки в обычных новостях (замер 22.10.2026)
_RE_NEWS = re.compile(
    r"переход\w* (?:дорог|проезж)|переходил|переходивш|подписк\w* о невыезде|подписал|подписан"
    r"|реклам\w* (?:щит|конструкц|займ|запрещ)|ссылк\w* (?:в|из|на) |не переходите",
    re.IGNORECASE)
LINE_MAX_CHARS = 220          # длинная строка - почти всегда новость; призыв в ней режет этап предложений


def scan(posts) -> dict:
    """{класс: [(count, example_id, line), ...]} - одинаковые строки вместе, частые первыми."""
    count = {k: Counter() for k in CLASSES}
    example = {}
    for post in posts:
        text = post.get("text") or ""
        if not text.strip() or cleaner.is_ad_post(text):
            continue
        handle, title = source_of(post)
        for line in cleaner.clean_text(text, cleaner.Source(handle, title)).split("\n"):
            s = line.strip()
            if not s or len(s) > LINE_MAX_CHARS or _RE_NEWS.search(s):
                continue
            for name, regex in _RE_CLASSES.items():
                if regex.search(s):
                    key = re.sub(r"\d+", "#", cleaner._fold(s))
                    count[name][key] += 1
                    example.setdefault(key, (post.get("id"), s))
                    break
    return {name: [(n, *example[key]) for key, n in c.most_common()] for name, c in count.items() if c}


def report(result: dict, out=print) -> None:
    total = sum(len(v) for v in result.values())
    out(f"lines with junk markers that survive cleaning: {total}")
    for name, lines in result.items():
        out(f"{name}  ({len(lines)})")
        for n, post_id, line in lines:
            out(f"  {n:3d}  #{post_id}  {line[:160].replace('>', '›')}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Lines with junk markers that survive the cleaner.")
    parser.add_argument("posts", help="raw post texts, .jsonl or .jsonl.gz")
    args = parser.parse_args(argv)
    report(scan(read_posts(args.posts)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
