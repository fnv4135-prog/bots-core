"""Что изменит новая версия очистителя на настоящих постах (#79 max_parser, часть 4).

Зачем. Правило очистителя проверяется не только тестами: одно слово в списке
может резать сотни строк настоящих новостей (06.10: 123 строки, из них ~100
новостей). Перед выпуском любой правки очистителя этот скрипт прогоняет старую
и новую версию по одним и тем же сырым текстам и печатает только разницу.

Вход - сырые тексты постов бота (до очистки), по посту в строке JSON:
    {"id": 123, "source": "vk", "folder_id": 1, "text": "...",
     "handle": "news76", "title": "Новости 24/7"}
handle и title - источник поста (bots_core.cleaner.Source, с v0.4.0); вместо
handle можно дать post_id max_parser («tg_news76_123», «vk_-57604288_45»).
Версия без Source вызывается с одним текстом.
Файл .jsonl или .jsonl.gz. Ядро не знает базы бота: выгрузку делает бот
(у обоих ботов есть posts.text_raw).

Запуск из папки bots-core:
    python scripts/cleaner_diff.py --old v0.2.0 posts_raw.jsonl.gz
--old и --new - метка или коммит git в этой папке, или путь к файлу
cleaner.py. --new по умолчанию - bots_core/cleaner.py рабочей копии.

Что печатается:
- сколько постов изменилось; какие стали рекламой для is_ad_post и какие
  перестали ею быть, со строкой, по которой решено (такой пост одна из версий
  не сохраняет, поэтому его строки дальше не сравниваются);
- "cut now": строки, которые новая версия режет, а старая оставляла;
- "kept now": строки, которые новая оставляет, а старая резала;
- у "cut now" - этап новой версии, который вырезал строку (если у неё есть
  explain, с v0.4.0);
- в скольких постах новая версия меняет текст при повторной очистке (должно
  быть 0, #79 часть 2).
Одинаковые строки (после схлопывания пробелов и цифр в #) считаются вместе,
самые частые сверху, у каждой - номер поста-примера.
"""
import argparse
import gzip
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLEANER = "bots_core/cleaner.py"
_LINE_CHARS = 160


def read_source(ref: str) -> str:
    """Текст cleaner.py: из файла, если такой путь есть, иначе из git."""
    path = pathlib.Path(ref)
    if path.is_file():
        return path.read_text(encoding="utf-8")
    check = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}"],
                           cwd=ROOT, capture_output=True, text=True)
    if check.returncode != 0:
        raise SystemExit(f"not a file and not a git revision: {ref!r}")
    result = subprocess.run(["git", "show", f"{check.stdout.strip()}:{CLEANER}"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise SystemExit(f"cannot read {CLEANER} at {ref!r}: {result.stderr.strip()}")
    return result.stdout


def load_cleaner(source: str, name: str):
    """Модуль очистителя из текста: две версии живут в одном процессе."""
    spec = importlib.util.spec_from_loader(name, loader=None)
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, f"<{name}>", "exec"), module.__dict__)
    return module


def read_posts(path: str):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _norm(line: str) -> str:
    return re.sub(r"\d", "#", " ".join(line.split()))


def _lines(text: str) -> list:
    return [line.strip() for line in (text or "").split("\n") if line.strip()]


def source_of(post: dict) -> tuple:
    """(handle, title) источника поста; handle - из поля или из post_id max_parser."""
    handle = post.get("handle") or ""
    if not handle and post.get("post_id"):
        head, sep, tail = post["post_id"].rpartition("_")
        if sep and tail.isdigit() and "_" in head:
            handle = head.split("_", 1)[1]
    return handle, post.get("title") or post.get("source_name") or ""


def clean(cleaner, text: str, src: tuple) -> str:
    if hasattr(cleaner, "Source"):
        return cleaner.clean_text(text, cleaner.Source(*src))
    return cleaner.clean_text(text)


def _stage_of(cleaner, text: str, src: tuple, line: str) -> str:
    """Этап новой версии, вырезавший строку (по explain), или '?'."""
    if not hasattr(cleaner, "explain"):
        return ""
    trace = [(stage, raw.strip()) for stage, raw in cleaner.explain(text, cleaner.Source(*src))]
    strip = getattr(cleaner, "_strip_links_inline", lambda x: x)
    for stage, raw in trace:                          # сначала строка целиком
        if raw == line or strip(raw) == line:
            return stage
    if len(line) >= 10:                               # потом часть строки (укороченная призывом)
        for stage, raw in trace:
            if line in raw:
                return stage
    return "?"     # строка изменилась, а не вырезана: «__🤔__» стала «🤔»


def _ad_line(cleaner, text: str) -> str:
    """Строка, по которой пост признан рекламой (для отчёта)."""
    return next((line for line in _lines(text) if cleaner.is_ad_post(line)), _lines(text)[-1] if text else "")


def _safe(line: str) -> str:
    """Вывод не должен содержать «>»: строка, случайно вставленная в терминал,
    превратила бы его в создание файла."""
    return line.replace(">", "›")


def compare(posts, old, new) -> dict:
    """Счётчики разницы двух очистителей на одних и тех же текстах."""
    cut_now, kept_now = Counter(), Counter()
    example = {}
    now_ad, no_longer_ad = [], []
    changed = total = unstable = 0
    stage_count = Counter()
    for post in posts:
        total += 1
        text = post["text"]
        ad_before, ad_after = old.is_ad_post(text), new.is_ad_post(text)
        if ad_after and not ad_before:
            now_ad.append((post.get("id"), _ad_line(new, text)))
        elif ad_before and not ad_after:
            no_longer_ad.append((post.get("id"), _ad_line(old, text)))
        if ad_before or ad_after:
            continue                    # рекламный пост одна из версий не сохраняет: строки не сравнимы
        src = source_of(post)
        before, after = clean(old, text, src), clean(new, text, src)
        if clean(new, after, src) != after:
            unstable += 1
        if before == after:
            continue
        changed += 1
        lines_before, lines_after = Counter(_lines(before)), Counter(_lines(after))
        for line in lines_before - lines_after:
            key = ("cut now", _norm(line))
            cut_now[key[1]] += 1
            if key not in example:
                example[key] = (post.get("id"), line, _stage_of(new, text, src, line))
            stage_count[example[key][2]] += 1
        for line in lines_after - lines_before:
            key = ("kept now", _norm(line))
            kept_now[key[1]] += 1
            example.setdefault(key, (post.get("id"), line, ""))
    return {"total": total, "changed": changed, "now_ad": now_ad, "no_longer_ad": no_longer_ad,
            "cut_now": cut_now, "kept_now": kept_now, "example": example,
            "unstable": unstable, "stages": stage_count}


def report(result: dict, top: int, out=print) -> None:
    out(f"posts: {result['total']}  text changed: {result['changed']}  "
        f"now ad: {len(result['now_ad'])}  no longer ad: {len(result['no_longer_ad'])}  "
        f"second pass changes: {result.get('unstable', 0)}")
    if result.get("stages"):
        out("cut now by stage: " + ", ".join(f"{k or '-'}={v}" for k, v in result["stages"].most_common()))
    for title, posts in (("now ad (dropped by is_ad_post)", result["now_ad"]),
                         ("no longer ad", result["no_longer_ad"])):
        if posts:
            out("")
            out(f"{title}: {len(posts)}")
            for post_id, line in posts[:top]:
                out(f"  #{post_id}  {_safe(line[:_LINE_CHARS])}")
    for title, counter in (("cut now", result["cut_now"]), ("kept now", result["kept_now"])):
        out("")
        out(f"{title}: {sum(counter.values())} lines, {len(counter)} different")
        for norm, count in counter.most_common(top):
            post_id, line, stage = result["example"][(title, norm)]
            text = line if len(line) <= _LINE_CHARS else line[:_LINE_CHARS] + "..."
            label = f"[{stage}]  " if stage else ""
            out(f"  {count:4d}  #{post_id}  {label}{_safe(text)}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Diff two text cleaner versions on real posts (#79).")
    parser.add_argument("posts", help="raw post texts, .jsonl or .jsonl.gz")
    parser.add_argument("--old", required=True, help="git tag/commit or path to cleaner.py")
    parser.add_argument("--new", default=str(ROOT / CLEANER), help="git tag/commit or path to cleaner.py")
    parser.add_argument("--top", type=int, default=40, help="how many different lines to show per list")
    args = parser.parse_args(argv)
    old = load_cleaner(read_source(args.old), "cleaner_old")
    new = load_cleaner(read_source(args.new), "cleaner_new")
    report(compare(read_posts(args.posts), old, new), args.top)
    return 0


if __name__ == "__main__":
    sys.exit(main())
