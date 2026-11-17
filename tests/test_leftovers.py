"""bots_core.leftovers: one junk-line scan for the monthly check and the bots' daily checks (#11)."""
import pytest

from bots_core import leftovers
from bots_core.cleaner import Source

NEWS = "Во дворе на улице Ленина за ночь выросла детская площадка."
SRC = Source("city_news", "Новости города")


def lines(result, name):
    return [line for _, _, line in result.get(name, [])]


# A line each class must find in already-cleaned text, and the class it lands in.
CLASS_LINES = [
    ("address", "Все подробности на city-news.online"),
    ("address", "Ссылка на трансляцию: https://example.ru/live"),
    ("platform", "Самые свежие сплетни города мы публикуем во ВКонтакте"),
    ("send_news", "Стали свидетелем ДТП? Присылайте видео"),
    ("pointer_end", "Смотрите фото 👇"),
    ("link_word", "Подробнее"),
    ("subscribe", "Подписывайтесь, чтобы не пропустить"),
    ("ads", "Промокод на скидку в описании"),
]


@pytest.mark.parametrize("name, line", CLASS_LINES)
def test_each_class_finds_its_marker(name, line):
    result = leftovers.scan_clean([(7, f"{NEWS}\n\n{line}")])
    assert result == {name: [(1, 7, line)]}


def test_news_phrases_with_marker_words_are_not_reported():
    news = ["Его отпустили под подписку о невыезде.",
            "Губернатор подписал указ о выплатах.",
            "Женщина переходила дорогу в неположенном месте.",
            "Рекламный щит упал на машину.",
            "Не переходите по ссылкам из сообщений «банка».",
            "Главный врач клуба Максим Рудяков сказал:"]          # имя, не площадка «Макс»
    assert leftovers.scan_clean([(1, "\n".join(news))]) == {}


def test_a_long_line_is_not_reported_but_an_address_in_it_is():
    long_line = "Подписывайтесь " + "очень длинная новость " * 12
    assert len(long_line) > leftovers.LINE_MAX_CHARS
    assert leftovers.scan_clean([(1, long_line)]) == {}
    with_address = long_line + " city-news.online"
    assert lines(leftovers.scan_clean([(2, with_address)]), "address") == [with_address.strip()]


def test_an_address_in_a_news_phrase_is_still_reported():
    line = "Губернатор подписал указ, текст на law.online"
    assert lines(leftovers.scan_clean([(1, line)]), "address") == [line]


# Leftovers the cleaner really kept (max_parser export 10.11.2026) and the kinds the rule must see.
ADDRESSES = [
    "Подробности на сайте city-news.online.",                 # end of a sentence
    "❇️ На сайте: и в приложении – onelink.to/ujk2hq",         # any ending with a path
    "📸 suzdal.tarkovsky.house",                                # three parts
    "Сайт yakutia.click и приложение",
    "Связь с владельцами авто через админа vk.me/black.smolensk",
    "orenburg.media/?p=567304",
    "🌐 www.pizzatoto.moscow",
    "Коротаем рабочий день тут:` www. `",
    "kupisim.app",
    "Запись: minsk.by",                                         # a country code
    "Сайт клиника.онлайн",                                      # cyrillic
    "Наш канал max.ru/gorod",
    "Vk.com/club1 пишет, что объявление снято",               # a capital letter, but a path
    "Onelink.to",                                              # a capital first letter (export, post 2032026)
    "Сериал вышел на Wink.tv и Okko.tv",
    "Новость первым опубликовал URA.NEWS",                     # all capitals
    "Подробности на СК.РФ",
    "Сайт.москва работает круглосуточно",
    "Запись на hair.salon/booking",                            # an ending off the lists, but a path
]

NOT_ADDRESSES = [
    "То есть т.е. всё в порядке, ул.Ленина 5.",
    "Жалобы принимают на info@mail.me до пятницы.",        # e-mail
    "Резюме - на hr.pro@mail.ru до пятницы.",              # e-mail with a dot before @
    "Курс вырос на 3.5 процента, iOS 17.4 вышла в 10.30.",
    "Журнал Alfa.lifestyle вышел в продажу.",              # a word goes on after the dot-word
    "Сервис Yandex.Pro поднял тарифы для курьеров.",       # a name: capital letters
    "Он закончил школу.Life продолжается",                  # a missing space
    "Автор: vlados.eskimos",                                # an account name: not a real ending
    "📹 konigsberg.pov",
    "Новые вакансии в сообществе vop.rabota каждый день",
    "Фото приложено: report.pdf",                          # a file
    "Пишите на иванов@почта.рф до пятницы.",               # a cyrillic e-mail
    "Главное за ночь.РФ не примет замораживание",
    "Библиотека node.js и архив logs.gz",                     # file endings that are not countries
    "Mr.Smith и И.И.Иванов, Яндекс.Карты",
    "Версия v2.io3 вышла, а/б тест и/или так",
]


@pytest.mark.parametrize("line", ADDRESSES)
def test_an_address_the_cleaner_left_is_found(line):
    assert leftovers.classify(line) == "address"


@pytest.mark.parametrize("line", NOT_ADDRESSES)
def test_not_an_address(line):
    assert leftovers.classify(line) != "address"


def test_ad_marked_posts_are_skipped():
    text = "Скидки на шубы в нашем MAX\n\nРеклама. ООО «Шубы», ИНН 7606136796"
    assert leftovers.scan_clean([(1, text)]) == {}
    assert leftovers.scan_raw([(1, text, SRC)]) == {}


def test_clean_input_is_not_cleaned_again():
    text = f"{NEWS}\n\nПодписывайтесь на наш канал"      # the cleaner cuts this line
    assert lines(leftovers.scan_clean([(1, text)]), "subscribe") == ["Подписывайтесь на наш канал"]
    assert leftovers.scan_raw([(1, text, SRC)]) == {}


def test_raw_input_is_cleaned_with_the_post_source():
    own_name = "Новости города в MAX:"        # the source's own name: the cleaner cuts it only knowing the Source
    text = f"{NEWS}\n\n{own_name}\nСамые свежие сплетни города мы публикуем во ВКонтакте"
    assert own_name in lines(leftovers.scan_clean([(1, text)]), "platform")   # stays when not cleaned
    result = leftovers.scan_raw([(1, text, SRC)])
    assert lines(result, "platform") == ["Самые свежие сплетни города мы публикуем во ВКонтакте"]


def test_an_ad_is_decided_on_the_raw_text():
    """The marking can sit in a link the cleaner cuts: the cleaned text is no
    longer marked, but the bot never took the post."""
    raw = "Новый магазин на Ленина открыт до 22:00, смотрите фото 👇\nhttps://shop.ru/?erid=2VtzqvXyz"
    assert leftovers.scan_raw([(1, raw, SRC)]) == {}


def test_same_lines_are_grouped_digits_folded_frequent_first():
    posts = [(1, "Пишите нам в личку"), (2, "Звоните 112, ждём ваши фото"),
             (3, "Звоните 101, ждём ваши фото"), (4, "Звоните 102, ждём ваши фото")]
    assert leftovers.scan_clean(posts) == {
        "send_news": [(3, 2, "Звоните 112, ждём ваши фото"), (1, 1, "Пишите нам в личку")]}


def test_empty_and_missing_texts():
    assert leftovers.scan_clean([(1, ""), (2, "   \n"), (3, None)]) == {}
    assert leftovers.scan_raw([(1, "", SRC), (2, None, SRC)]) == {}


def test_every_class_is_classified():
    assert {name for name, _ in CLASS_LINES} == set(leftovers.CLASSES)


def test_max_as_a_name_is_not_a_platform():
    assert leftovers.classify("у мальчиков — Михаил, Артем, Мирон, Лев, Иван, Дмитрий, Макс и Тимофей:") is None
    assert leftovers.classify("Читайте нас в Максе 👉") == "platform"
    assert leftovers.classify("Наши новости на МАКС:") == "platform"
