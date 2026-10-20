"""scripts/cleaner_diff.py shows what a cleaner change does to real posts (#79, part 4).

Two tiny cleaners stand in for the old and the new version, so the counts are
known in advance; the real cleaner is loaded from git once, the way the script
is used.
"""
import gzip
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import cleaner_diff as cd  # noqa: E402

OLD = '''
def clean_text(text):
    return "\\n".join(l for l in text.split("\\n") if "канал" not in l)

def is_ad_post(text):
    return False
'''
NEW = '''
def clean_text(text):
    return "\\n".join(l for l in text.split("\\n") if "подпишись" not in l)

def is_ad_post(text):
    return "промокод" in text
'''
POSTS = [
    {"id": 1, "text": "Директор Водоканала 12 лет\nподпишись на нас"},
    {"id": 2, "text": "Директор Водоканала 7 лет\nподпишись на нас"},
    {"id": 3, "text": "Обычная новость"},
    {"id": 4, "text": "Скидка по промокоду"},
    {"id": 5, "text": "Директор Водоканала\nподпишись по промокоду"},   # an ad now: its lines do not count
    {"id": 6, "text": "канал 5 > 3 по рейтингу"},                     # ">" from a post must not reach the output
]


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_counts_lines_both_ways_and_groups_by_digits():
    result = cd.compare(POSTS, cd.load_cleaner(OLD, "o"), cd.load_cleaner(NEW, "n"))
    assert (result["total"], result["changed"]) == (6, 3)
    assert result["now_ad"] == [(4, "Скидка по промокоду"), (5, "подпишись по промокоду")]
    assert result["no_longer_ad"] == []
    assert result["cut_now"] == {"подпишись на нас": 2}
    assert result["kept_now"] == {"Директор Водоканала ## лет": 1, "Директор Водоканала # лет": 1,
                                  "канал # > # по рейтингу": 1}


def test_report_shows_an_example_post_and_no_arrows():
    lines = []
    cd.report(cd.compare(POSTS, cd.load_cleaner(OLD, "o"), cd.load_cleaner(NEW, "n")), 10, out=lines.append)
    text = "\n".join(lines)
    assert "posts: 6  text changed: 3  now ad: 2  no longer ad: 0" in text
    assert "  #4  Скидка по промокоду" in text
    assert "     2  #1  подпишись на нас" in text
    assert ">" not in text                      # a line pasted into a shell must not create a file


def test_main_reads_gzip_and_cleaner_files(tmp_path, capsys):
    posts = tmp_path / "posts.jsonl.gz"
    with gzip.open(posts, "wt", encoding="utf-8") as f:
        for post in POSTS:
            f.write(json.dumps(post, ensure_ascii=False) + "\n")
    code = cd.main([str(posts), "--old", write(tmp_path, "old.py", OLD), "--new", write(tmp_path, "new.py", NEW)])
    assert code == 0 and "text changed: 3" in capsys.readouterr().out


def test_same_cleaner_changes_nothing(tmp_path):
    cleaner = cd.load_cleaner(cd.read_source(str(ROOT / cd.CLEANER)), "same")
    result = cd.compare(POSTS, cleaner, cleaner)
    assert result["changed"] == 0 and not result["cut_now"] and not result["kept_now"]


def test_old_version_comes_from_git():
    source = cd.read_source("HEAD")
    assert "def clean_text" in source


def test_post_that_stops_being_an_ad_is_listed_with_its_line():
    result = cd.compare(POSTS, cd.load_cleaner(NEW, "n"), cd.load_cleaner(OLD, "o"))
    assert result["no_longer_ad"] == [(4, "Скидка по промокоду"), (5, "подпишись по промокоду")]


@pytest.mark.parametrize("ref", ["--output=/tmp/x", "no-such-revision"])
def test_bad_revision_stops_with_a_message(ref):
    with pytest.raises(SystemExit, match="not a file and not a git revision"):
        cd.read_source(ref)


# --- v0.4.0: the post's source, the stage of each cut line, a second pass -----------------

NEW_WITH_SOURCE = '''
from dataclasses import dataclass

@dataclass(frozen=True)
class Source:
    handle: str = ""
    title: str = ""

def explain(text, source=Source()):
    return [("own_name", l) for l in text.split("\\n") if l == source.title]

def clean_text(text, source=Source()):
    lines = [l for l in text.split("\\n") if l != source.title]
    return "\\n".join(lines).replace("!!", "!")       # a second pass changes "!!!" again

def is_ad_post(text):
    return False
'''


def test_source_comes_from_the_fields_or_from_a_max_parser_post_id():
    assert cd.source_of({"handle": "news76", "title": "Новости"}) == ("news76", "Новости")
    assert cd.source_of({"post_id": "tg_news_76_123", "source_name": "N"}) == ("news_76", "N")
    assert cd.source_of({"post_id": "vk_-57604288_45"}) == ("-57604288", "")
    assert cd.source_of({"id": 1}) == ("", "")


def test_new_version_gets_the_source_and_names_the_stage():
    posts = [{"id": 7, "post_id": "tg_kursk_1", "source_name": "Жесть Курск",
              "text": "Новость дня\nЖесть Курск"},
             {"id": 8, "text": "Ура!!!"}]
    result = cd.compare(posts, cd.load_cleaner(OLD, "o"), cd.load_cleaner(NEW_WITH_SOURCE, "n"))
    assert result["cut_now"] == {"Жесть Курск": 1, "Ура!!!": 1}
    assert result["stages"] == {"own_name": 1, "?": 1}       # "!!!" -> "!!" is no stage's cut
    assert result["unstable"] == 1                 # "Ура!!!" -> "Ура!!" -> "Ура!"
    lines = []
    cd.report(result, 10, out=lines.append)
    assert "#7  [own_name]  Жесть Курск" in "\n".join(lines)
    assert "second pass changes: 1" in lines[0]


def test_real_cleaner_on_its_own_tests_is_stable():
    """The working cleaner: a second pass changes nothing (#79, part 2)."""
    cleaner = cd.load_cleaner(cd.read_source(str(ROOT / cd.CLEANER)), "real")
    posts = [{"id": i, "text": t} for i, t in enumerate(["Пожар.\n\nПодпишись на наш MAX\n\nисточник СВЕТ",
                                                        "Новость.\n\n____\n\n🙏"])]
    assert cd.compare(posts, cleaner, cleaner)["unstable"] == 0
