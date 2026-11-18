"""bots_core.prints: the exact print and the print by words of a post.

18.11.2026: one week of max_parser - every fifth collected post retold a post
its city already had; the exact print (a hash of the whole text) differs from
one word, so the retelling went through. The labelled pairs of that week are
tests/data/repeats.json."""
import json
from pathlib import Path

import pytest

from bots_core import prints

DATA = json.loads((Path(__file__).parent / "data" / "repeats.json").read_text(encoding="utf-8"))
WEIGHTS = prints.Weights(DATA["df"], DATA["docs"])

FIRE = "🔥 В Кременкуле горит двухэтажный коттедж, на месте работают пожарные МЧС!"


# --- the exact print -----------------------------------------------------------

def test_exact_is_the_print_max_parser_kept_before():
    """The bots keep exact prints made before v0.9.0 (max_parser utils/dedup.py):
    the same text must give the same hash, or the kept ones stop matching.
    Hashes from that code; "ё" stays "ё" there."""
    assert prints.exact(FIRE) == "f53a6b1f15cda8ace562fc9db43fc26e8614501230ee75a2aea45b3ae622851e"
    assert prints.exact("Ёлку установили на площади Победы в центре города вчера вечером") == \
        "88941a39e03b659acaabec54fffa099a723db3680e7ade7648061c820cf381b4"


def test_exact_ignores_case_punctuation_emoji_and_spaces():
    assert prints.exact("В КРЕМЕНКУЛЕ   горит двухэтажный коттедж на месте — работают пожарные МЧС") == prints.exact(FIRE)
    assert prints.exact("В Кременкуле горел двухэтажный коттедж, на месте работают пожарные МЧС") != prints.exact(FIRE)


@pytest.mark.parametrize("text", ["", None, "Доброе утро, Вологда!", "один два три четыре пять шесть семь"])
def test_short_texts_have_no_prints(text):
    """Short rubrics repeat every day by right ("Доброе утро, Вологда!")."""
    assert prints.exact(text) is None and prints.words(text) is None


def test_eight_words_have_both_prints():
    text = "один два три четыре пять шесть семь восемь"
    assert prints.exact(text) and prints.words(text)


# --- the print by words --------------------------------------------------------

def test_words_are_stems_without_short_words():
    w = prints.words("В Кременкуле горит коттедж. Кременкуль: горели коттеджи, а пожарные на месте")
    assert w["кременкул"] == 2 and w["коттедж"] == 2
    assert "в" not in w and "а" not in w and "на" not in w


def test_yo_is_e():
    assert prints.words("Ёлку установили на площади Победы в центре города вчера вечером") == \
        prints.words("Елку установили на площади Победы в центре города вчера вечером")


def test_latin_twins_in_a_russian_word_become_russian():
    """A source swapped Russian letters for Latin ones so that its copy is not
    recognised (Воронеж, 17.11.2026): "Воронeже оштрафовaли"."""
    real = "В Воронеже оштрафовали участников постановочного видео с лжеинспектором ДПС"
    disguised = "В Воронeже оштрафовaли учaстников постановoчного видео c лжеинспeктором ДПC"
    assert prints.words(disguised) == prints.words(real)


def test_upper_case_latin_twins_become_russian_too():
    """The same twins as the cleaner's: "ТЮMEНИ", "Tюмени" (M, H, T, B too)."""
    real = prints.words("В Тюмени открыли новый мост через Туру после ремонта набережной")
    assert prints.words("В Tюмени открыли новый мост через Туру после ремонта набережной") == real
    assert prints.words("В ТЮMEНИ открыли новый мост через Туру после ремонта набережной") == real


def test_hidden_characters_inside_a_word_do_not_split_it():
    """Zero-width space, soft hyphen, a stress mark, a decomposed "й"."""
    real = prints.words("В Тюмени на улице Мельникайте закрыли дорогу на ремонт до пятницы")
    hidden = "В Тю\u200bмени на ули\u00adце Мельника\u0301йте закры\u200dли дорогу на ремонт до пятницы"
    assert prints.words(hidden) == real
    assert prints.words("В Бии\u0306ске на улице Чаи\u0306ковского закрыли дорогу на ремонт до пятницы") \
        == prints.words("В Бийске на улице Чайковского закрыли дорогу на ремонт до пятницы")      # «й» in two parts


def test_an_emoji_variation_selector_does_not_glue_a_symbol_to_a_word():
    """"ℹ" is a letter for Python; the selector after it is a space, not nothing."""
    w = prints.words("ℹ\ufe0fТакая продукция может быть опасна для здоровья покупателей магазина")
    assert "так" in w and not [word for word in w if "ℹ" in word]


def test_stems_are_right_from_many_threads_at_once():
    """Telegram and VK collections write posts at the same time. One Snowball
    stemmer from several threads mixed words up (review 18.11.2026)."""
    import threading
    pairs = [(p["a"], p["b"]) for p in DATA["pairs"]]
    texts = [t for pair in pairs for t in pair]
    prints._stem.cache_clear()
    expected = [prints.words(t) for t in texts]
    results, start = {}, threading.Barrier(4)

    def run(n):
        start.wait()
        for _ in range(3):
            prints._stem.cache_clear()            # every word goes through a stemmer again
            results.setdefault(n, []).append([prints.words(t) for t in texts])

    threads = [threading.Thread(target=run, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r == expected for runs in results.values() for r in runs)


def test_latin_words_are_kept():
    w = prints.words("Хостинг Timeweb и сервис Zeekr сообщили о сбое у клиентов по всей стране")
    assert "timeweb" in w and "zeekr" in w


def test_dumps_is_stable_and_loads_back():
    w = prints.words(FIRE)
    assert prints.dumps(w) == prints.dumps(dict(reversed(list(w.items()))))
    assert prints.loads(prints.dumps(w)) == w


# --- weights and similarity ----------------------------------------------------

def test_count_counts_each_print_once_per_word():
    w = prints.count([{"а": 3, "б": 1}, {"а": 1}])
    assert w.docs == 2 and w.df == {"а": 2, "б": 1}


def test_rare_words_weigh_more_and_unknown_is_rarest():
    w = prints.Weights({"тюмен": 50, "узембаев": 1}, 100)
    assert w.weight("узембаев") > w.weight("тюмен") > 0
    assert w.weight("новоеслово") == w.weight("узембаев")


def test_a_word_in_every_print_weighs_nothing():
    assert prints.Weights({"и": 10}, 10).weight("и") == 0


def test_too_few_prints_weigh_words_equally():
    assert prints.Weights({}, 0).weight("x") == prints.Weights({"x": 1}, 1).weight("x") == 1.0


def test_similarity_bounds_and_symmetry():
    a, b = prints.words(FIRE), prints.words("Курс рубля к доллару вырос на торгах Московской биржи сегодня утром")
    assert prints.similarity(a, a, WEIGHTS) == pytest.approx(1.0)
    assert prints.similarity(a, b, WEIGHTS) == 0
    c = prints.words("В Кременкуле полыхает двухэтажный коттедж, пострадавших нет, работают сотрудники МЧС")
    assert prints.similarity(a, c, WEIGHTS) == pytest.approx(prints.similarity(c, a, WEIGHTS))


def test_best_match_takes_the_most_similar_over_the_threshold():
    new = prints.words(FIRE)
    retold = prints.words("В Кременкуле полыхает двухэтажный коттедж, на месте работают сотрудники МЧС")
    copy = prints.words(FIRE + " Подробности позже.")
    other = prints.words("Курс рубля к доллару вырос на торгах Московской биржи сегодня утром")
    found = prints.best_match(new, [("other", other), ("retold", retold), ("copy", copy)], WEIGHTS)
    assert found.key == "copy" and found.score > prints.similarity(new, retold, WEIGHTS) >= prints.THRESHOLD
    assert prints.best_match(new, [("other", other)], WEIGHTS) is None
    assert prints.best_match(new, [], WEIGHTS) is None


def test_best_match_finds_a_retelling_just_over_the_threshold():
    """The border is where mistakes live: a repeat of the labelled set scored
    just over the threshold is found."""
    pair = min((p for p in DATA["pairs"] if p["label"] == "repeat" and p["score"] >= prints.THRESHOLD),
               key=lambda p: p["score"])
    assert pair["score"] < prints.THRESHOLD + 0.02
    found = prints.best_match(prints.words(pair["b"]), [("a", prints.words(pair["a"]))], WEIGHTS)
    assert found.key == "a" and found.score == pytest.approx(pair["score"], abs=0.001)


def test_empty_vector_matches_nothing():
    """A print whose every word weighs nothing has no direction."""
    w = prints.Weights({"и": 2, "в": 2}, 2)
    assert prints.vector({"и": 1, "в": 3}, w) == {}
    assert prints.cosine({}, prints.vector({"x": 1}, w)) == 0


# --- the labelled pairs ----------------------------------------------------------

def _score(pair):
    return prints.similarity(prints.words(pair["a"]), prints.words(pair["b"]), WEIGHTS)


def test_labelled_pairs_keep_their_scores():
    """The threshold or the way of comparing changes only with this set: a
    change shows here which pairs became repeats and which stopped."""
    changed = [(p["label"], p["score"], round(_score(p), 3), p["a"][:60]) for p in DATA["pairs"]
               if abs(_score(p) - p["score"]) > 0.001]
    assert not changed, changed


def test_labelled_pairs_at_the_threshold():
    """18.11.2026, pairs picked near the border: 84 of 105 repeats and
    retellings with news are caught, 23 of 47 different news are taken for
    repeats (mostly weather and rubrics; the owner: better lose news than let
    a repeat through). Not worse than that."""
    flagged = [(p["label"], _score(p) >= prints.THRESHOLD) for p in DATA["pairs"]]
    caught = sum(f for label, f in flagged if label != "different")
    wrong = sum(f for label, f in flagged if label == "different")
    assert (caught, wrong) == (84, 23)


def test_disguised_copy_is_a_full_repeat():
    pair = next(p for p in DATA["pairs"] if "Воронeже" in p["b"])
    assert pair["label"] == "repeat" and _score(pair) == pytest.approx(1.0)
