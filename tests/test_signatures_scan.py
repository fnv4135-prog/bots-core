"""scripts/signatures_scan.py: repeated lines of a source that the cleaner keeps (maintenance)."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import signatures_scan as ss  # noqa: E402

STREETS = ["Ленина", "Мира", "Пушкина", "Гагарина", "Садовой", "Лесной", "Школьной", "Победы",
           "Набережной", "Советской", "Заречной", "Полевой"]
NEWS = "Во дворе на улице {} за ночь выросла детская площадка."


def posts(n, footer, handle="tg_city_news"):
    return [{"id": i, "post_id": f"{handle}_{i}", "source_name": "Новости города",
             "text": NEWS.format(STREETS[i]) + f"\n\n{footer}"} for i in range(n)]


def test_a_new_signature_the_rules_miss_is_found():
    result = ss.scan(posts(10, "Мастерская Слухов"), min_posts=10, last=100, share=20)
    assert list(result) == ["city_news"]
    (pct, count, (post_id, line)), = result["city_news"]["lines"]
    assert (pct, count, line) == (100.0, 10, "Мастерская Слухов")


def test_a_signature_the_cleaner_cuts_is_not_listed():
    assert ss.scan(posts(10, "Подписывайтесь на наш канал"), 10, 100, 20) == {}


def test_small_sources_and_rare_lines_are_skipped():
    assert ss.scan(posts(9, "Мастерская Слухов"), 10, 100, 20) == {}
    few = posts(10, "") + [{"id": 99, "post_id": "tg_city_news_99", "text": "Мастерская Слухов"}]
    assert ss.scan(few, 10, 100, 20) == {}


def test_report_has_no_arrows():
    lines = []
    ss.report(ss.scan(posts(10, "Кузница > Новостей"), 10, 100, 20), out=lines.append)
    assert lines[0].startswith("sources with repeated lines that survive cleaning: 1")
    assert ">" not in "\n".join(lines)


def test_a_signature_with_a_link_is_found_by_what_remains():
    """Review 21.10: the cleaner strips the link and keeps the words, so the raw
    line never matched the cleaned one and linked signatures were invisible."""
    result = ss.scan(posts(10, "Мастерская Слухов Ярославля и области [тут](https://t.me/kuz)"), 10, 100, 20)
    (pct, count, (post_id, line)), = result["city_news"]["lines"]
    assert count == 10 and line.startswith("Мастерская Слухов")


def test_last_posts_are_taken_by_id_whatever_the_file_order():
    items = posts(12, "Мастерская Слухов")
    for p in items[:2]:
        p["text"] = p["text"].replace("Мастерская Слухов", "")       # the two oldest have no signature
    result = ss.scan(list(reversed(items)), 10, 10, 100)          # the last 10 by id all have it
    assert result["city_news"]["lines"][0][:2] == (100.0, 10)
