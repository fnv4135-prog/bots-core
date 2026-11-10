"""Строки с признаками мусора, которые выживают после очистки: ежемесячная проверка сопровождения.

Зачем и как читать отчёт - docs/maintenance.md, «Строки с признаками мусора».
Сам поиск - в пакете (bots_core.leftovers, с v0.5.0): им же пользуются
ежедневные проверки ботов по уже очищенным текстам. Здесь только чтение
выгрузки и печать.

Вход - та же выгрузка сырых текстов, что у scripts/cleaner_diff.py.

Запуск из папки bots-core:
    python scripts/leftovers_scan.py posts_raw.jsonl.gz
"""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bots_core import cleaner, leftovers  # noqa: E402
from cleaner_diff import read_posts, source_of  # noqa: E402


def scan(posts) -> leftovers.Result:
    """Посты выгрузки (словари cleaner_diff.py) -> leftovers.scan_raw."""
    return leftovers.scan_raw((post.get("id"), post.get("text") or "", cleaner.Source(*source_of(post)))
                              for post in posts)


def report(result: leftovers.Result, out=print) -> None:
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
