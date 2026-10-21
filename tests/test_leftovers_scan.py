"""scripts/leftovers_scan.py: lines with junk markers that the cleaner keeps (maintenance)."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import leftovers_scan as ls  # noqa: E402

NEWS = "Во дворе на улице Ленина за ночь выросла детская площадка."


def post(i, tail):
    return {"id": i, "post_id": f"tg_city_news_{i}", "source_name": "Новости города", "text": f"{NEWS}\n\n{tail}"}


def test_a_junk_line_the_rules_miss_is_found():
    result = ls.scan([post(1, "Самые свежие сплетни города мы публикуем во ВКонтакте"),
                      post(2, "Обо всём — в нашем MAX")])          # вторую режет очиститель
    assert [line for _, _, line in result["platform"]] == ["Самые свежие сплетни города мы публикуем во ВКонтакте"]


def test_cut_lines_news_words_and_ad_posts_are_not_listed():
    posts = [post(1, "Подписывайтесь на наш канал"),
             post(2, "Его отпустили под подписку о невыезде."),       # слово-признак «подписку» в новости
             post(3, "Главный врач клуба Максим Рудяков сказал:"),    # имя, не площадка «Макс»
             post(4, "Скидки на шубы в нашем MAX\n\nРеклама. ООО «Шубы», ИНН 7606136796")]
    assert ls.scan(posts) == {}


def test_report_has_no_arrows():
    lines = []
    ls.report(ls.scan([post(1, "Наш паблик > ВК тут 👉")]), out=lines.append)
    assert lines[0] == "lines with junk markers that survive cleaning: 1"
    assert ">" not in "\n".join(lines)
