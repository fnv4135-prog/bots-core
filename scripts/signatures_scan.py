"""Подписи, которые выживают после очистки: ежемесячная проверка сопровождения.

Зачем (docs/maintenance.md, docs/architecture.md, «Очиститель»). Очиститель
режет строки по назначению, а не по повтору. Источник может придумать подпись,
которую правила не узнают («Не грузится телеграм?», «Кузница Новостей»). Такая
строка повторяется в постах источника - этот скрипт её находит, человек решает,
делать ли из неё правило.

Вход - та же выгрузка сырых текстов, что у scripts/cleaner_diff.py:
по посту в строке JSON, .jsonl или .jsonl.gz, поля "text" и источник
("handle"/"title" или "post_id"/"source_name" max_parser).

Запуск из папки bots-core:
    python scripts/signatures_scan.py posts_raw.jsonl.gz

Что печатается: по каждому источнику с --min-posts и больше постами (берутся
последние --last) строки, которые есть в --share% его постов и которые
очиститель оставляет. Одинаковые строки сравниваются без регистра, цифр, ссылок
и знаков; строка сравнивается без ссылок, как её оставит очиститель. Замер
21.10.2026 на 8675 постах max_parser: при 20% таких строк 10, из них подписи - 3,
остальное рубрики («Взгляд назад.», «Год: 1954») - их резать нельзя.
"""
import argparse
import pathlib
import re
import sys
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bots_core import cleaner  # noqa: E402
from cleaner_diff import read_posts, source_of  # noqa: E402

_RE_URL = re.compile(r"https?://\S+|(?:t|telegram)\.me/\S+|max\.ru/\S+|vk\.(?:com|ru|cc|me)/\S+", re.IGNORECASE)


def norm(line: str) -> str:
    """Строка для сравнения: без ссылок, регистра, цифр и знаков."""
    s = cleaner._fold(_RE_URL.sub(" url ", line))
    s = re.sub(r"\d+", "#", s)
    s = re.sub(r"[^\w@#]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" _")
    return s if sum(ch.isalpha() for ch in s) >= 3 else ""


def scan(posts, min_posts: int, last: int, share: float) -> dict:
    """{handle: {"posts": n, "title": ..., "lines": [(share, count, example), ...]}}"""
    by_source = defaultdict(list)
    for post in sorted(posts, key=lambda p: p.get("id") or 0):     # «последние» - по номеру поста
        handle, title = source_of(post)
        if post.get("text", "").strip():
            by_source[handle or "?"].append((post, title))
    result = {}
    for handle, items in by_source.items():
        if len(items) < min_posts:
            continue
        items = items[-last:]
        count, example = Counter(), {}
        for post, title in items:
            kept = {norm(x) for x in cleaner.clean_text(post["text"], cleaner.Source(handle, title)).split("\n")}
            seen = set()
            for line in post["text"].split("\n"):
                # ссылку из строки очиститель вырезает, а строку оставляет: сравниваем
                # то, что от строки останется («Кузница Новостей [тут](t.me/kuz)» - «… тут»)
                key = norm(cleaner._strip_links_inline(line))
                if key and key in kept and key not in seen:
                    seen.add(key)
                    count[key] += 1
                    example.setdefault(key, (post.get("id"), line.strip()))
        n = len(items)
        lines = sorted(((100.0 * c / n, c, example[k]) for k, c in count.items()
                        if c >= 2 and 100.0 * c / n >= share), reverse=True)
        if lines:
            result[handle] = {"posts": n, "title": items[0][1], "lines": lines}
    return result


def report(result: dict, out=print) -> None:
    total = sum(len(v["lines"]) for v in result.values())
    out(f"sources with repeated lines that survive cleaning: {len(result)}, lines: {total}")
    for handle, info in sorted(result.items(), key=lambda kv: -len(kv[1]["lines"])):
        out(f"{handle}  ({info['title']}, {info['posts']} posts)")
        for pct, count, (post_id, line) in info["lines"]:
            out(f"  {pct:3.0f}%  {count:3d}  #{post_id}  {line[:160].replace('>', '›')}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Repeated lines of a source that survive the cleaner.")
    parser.add_argument("posts", help="raw post texts, .jsonl or .jsonl.gz")
    parser.add_argument("--min-posts", type=int, default=10, help="skip sources with fewer posts")
    parser.add_argument("--last", type=int, default=100, help="the source's last N posts")
    parser.add_argument("--share", type=float, default=20.0, help="percent of the source's posts")
    args = parser.parse_args(argv)
    report(scan(read_posts(args.posts), args.min_posts, args.last, args.share))
    return 0


if __name__ == "__main__":
    sys.exit(main())
