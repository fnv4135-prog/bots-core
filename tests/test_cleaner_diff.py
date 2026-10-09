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
