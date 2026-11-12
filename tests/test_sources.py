"""bots_core.sources: one parse of a source address for every place that needs it.

09.11.2026: in the cities set up with short entries («+hash», «club123»,
«name») the source screen showed no link - the screen printed the entry as
typed, while three other places each parsed it their own way."""
import pytest

from bots_core import sources

TELEGRAM = [
    # as typed                          key                    url
    ("https://t.me/chel_news",          "chel_news",           "https://t.me/chel_news"),
    ("http://t.me/chel_news/",          "chel_news",           "https://t.me/chel_news"),
    ("t.me/chel_news",                  "chel_news",           "https://t.me/chel_news"),
    ("@chel_news",                      "chel_news",           "https://t.me/chel_news"),
    ("chel_news",                       "chel_news",           "https://t.me/chel_news"),
    ("Chel_News",                       "Chel_News",           "https://t.me/Chel_News"),     # case kept: it is in post ids
    ("https://t.me/s/chel_news",        "chel_news",           "https://t.me/chel_news"),
    ("https://t.me/chel_news/12345",    "chel_news",           "https://t.me/chel_news"),     # a link to a post
    ("https://telegram.me/chel_news",   "chel_news",           "https://t.me/chel_news"),
    ("https://t.me/chel_news?single",   "chel_news",           "https://t.me/chel_news"),
    ("+51mU9ASrA39jOTQy",               "+51mU9ASrA39jOTQy",   "https://t.me/+51mU9ASrA39jOTQy"),
    ("https://t.me/+N7TAOnVdDNVmYzky",  "+N7TAOnVdDNVmYzky",   "https://t.me/+N7TAOnVdDNVmYzky"),
    ("t.me/joinchat/AbCd123",           "joinchat/AbCd123",    "https://t.me/joinchat/AbCd123"),
    ("  https://T.ME/chel_news  ",      "chel_news",           "https://t.me/chel_news"),
]

VK = [
    ("https://vk.com/club215921691",    "club215921691",       "https://vk.com/club215921691"),
    ("club215921691",                   "club215921691",       "https://vk.com/club215921691"),
    ("vk.com/novru",                    "novru",               "https://vk.com/novru"),
    ("https://vk.ru/typical_chel/",     "typical_chel",        "https://vk.com/typical_chel"),
    ("https://m.vk.com/region53",       "region53",            "https://vk.com/region53"),
    ("http://www.vk.com/club8",         "club8",               "https://vk.com/club8"),
    ("https://vk.com/club1?w=wall-1_2", "club1",               "https://vk.com/club1"),
    ("@pro_velikiy",                    "pro_velikiy",         "https://vk.com/pro_velikiy"),
]


@pytest.mark.parametrize("typed, key, url", TELEGRAM)
def test_telegram_entries(typed, key, url):
    address = sources.parse("telegram", typed)
    assert (address.type, address.key, address.url) == ("telegram", key, url)


@pytest.mark.parametrize("typed, key, url", VK)
def test_vk_entries(typed, key, url):
    address = sources.parse("vk", typed)
    assert (address.type, address.key, address.url) == ("vk", key, url)


def test_rss_keeps_the_address_and_makes_a_link():
    assert sources.parse("rss", "https://chel.ru/rss.xml") == \
        sources.SourceAddress("rss", "https://chel.ru/rss.xml", "https://chel.ru/rss.xml", "chel.ru/rss.xml")
    assert sources.parse("rss", "chel.ru/rss.xml").url == "https://chel.ru/rss.xml"


def test_the_same_source_typed_differently_matches():
    same = [sources.parse("telegram", t).match for t in ("https://t.me/Chel_News", "@chel_news", "t.me/s/CHEL_NEWS/")]
    assert len(set(same)) == 1
    assert sources.parse("vk", "https://vk.com/Novru").match == sources.parse("vk", "novru").match
    assert sources.parse("rss", "https://www.chel.ru/rss/").match == sources.parse("rss", "http://chel.ru/rss").match


def test_invites_differ_by_case():
    """A letter's case is part of an invite: «+AbC» and «+abc» are two channels."""
    assert sources.parse("telegram", "+AbC123").match != sources.parse("telegram", "+abc123").match
    assert sources.parse("telegram", "t.me/joinchat/AbC").match == sources.parse("telegram", "JoinChat/AbC").match
    assert sources.parse("telegram", "t.me/joinchat/AbC").match != sources.parse("telegram", "joinchat/abc").match


def test_different_feeds_of_one_site_do_not_match():
    assert sources.parse("rss", "https://news.yandex.ru/search.rss?text=a").match != \
        sources.parse("rss", "https://news.yandex.ru/search.rss?text=b").match


def test_unknown_type_and_empty_entry():
    assert sources.parse("max", "abc") == sources.SourceAddress("max", "abc", "abc", "abc")
    assert sources.parse("vk", "  ") == sources.SourceAddress("vk", "", "", "")


# --- label (moved from max_parser handlers.sources.short_name, #140) -------------------

@pytest.mark.parametrize("source_type, typed, expected", [
    ("vk", "https://vk.com/mdk_chelyabinsk", "mdk_chelyabinsk"),
    ("vk", "https://vk.ru/typical_chelyabinsk/", "typical_chelyabinsk"),
    ("vk", "https://m.vk.com/club123", "club123"),
    ("telegram", "@chelyabinsk_news", "chelyabinsk_news"),
    ("telegram", "https://t.me/s/chel", "chel"),
    ("telegram", "+51mU9ASrA39jOTQy", "+51mU9ASrA39jOTQy"),
    ("vk", "https://vk.com/club1?w=wall-1_2", "club1"),
    ("rss", "https://news.yandex.ru/search.rss?text=%D0%BF%D0%BE%D0%B6%D0%B0%D1%80", "пожар"),
    ("rss", "https://user:pw@chel.ru:8080/rss", "chel.ru"),
    ("rss", "https://www.chel.ru/rss/news.xml", "chel.ru"),
    ("vk", "https://vk.com/" + "x" * 40, "x" * 23 + "…"),
    ("vk", "http://www.vk.com/club8", "club8"),
    ("vk", "https://vk.com/", "https://vk.com/"),                # nothing after the site: as typed
    ("telegram", "Жесть Челябинск", "Жесть Челябинск"),          # a human name stays
])
def test_label(source_type, typed, expected):
    assert sources.label(source_type, typed) == expected


def test_another_platform_link_under_this_type_is_kept_as_typed():
    """max_parser source 834: a Telegram link added as VK. Its key stays what the
    collector used before (no post ids change), its link opens."""
    address = sources.parse("vk", "https://t.me/rajonka46")
    assert address.key == "https://t.me/rajonka46" and address.url == "https://t.me/rajonka46"
    assert sources.parse("telegram", "vk.com/club1").url == "https://vk.com/club1"


@pytest.mark.parametrize("typed, platform", [
    ("https://t.me/rajonka46", "telegram"), ("t.me/+hash", "telegram"), ("https://www.vk.com/club1", "vk"),
    ("m.vk.com/name", "vk"), ("vk.ru/name", "vk"), ("@name", None), ("club123", None), ("+hash", None),
    ("https://chel.ru/rss", None), ("https://t.me.example.org/x", None),
])
def test_platform_of_a_link(typed, platform):
    assert sources.platform_of(typed) == platform


# --- review of v0.7.0 -----------------------------------------------------------------------

def _old_key(source_type, value):
    """The derivation before v0.7.0 (max_parser: jobs._normalize_source_value +
    tg_parser._extract_channel_username / vk_parser._extract_group_id, twice for VK)."""
    import re
    if source_type == "telegram":
        m = re.search(r"t\.me/(.+)", value)
        value = m.group(1) if m else value
        for x in ("https://t.me/", "http://t.me/", "t.me/", "@"):
            value = value.replace(x, "")
        return value.rstrip("/")
    m = re.search(r"vk\.(?:com|ru)/(.+)", value)
    value = m.group(1) if m else value
    for _ in range(2):
        for x in ("https://vk.com/", "https://vk.ru/", "vk.com/", "vk.ru/"):
            value = value.replace(x, "")
        value = value.rstrip("/")
    return value


# Forms found among the 728 sources of max_parser on 11.11.2026 (post ids hang on these keys),
# and forms the old parse handled the same way.
REAL_FORMS = [
    ("telegram", "https://t.me/Smol_67Obl"), ("telegram", "+51mU9ASrA39jOTQy"), ("telegram", "chel_news"),
    ("telegram", "https://t.me/+N7TAOnVdDNVmYzky"), ("telegram", "joinchat/AbCdEfGh1234567890ab"),
    ("telegram", "https://t.me/joinchat/AbCdEfGh1234567890ab"),
    ("vk", "club215921691"), ("vk", "https://vk.com/chp_usov"), ("vk", "https://vk.ru/typical_chel/"),
    ("vk", "vladimirtoday"), ("vk", "x.y_group"), ("vk", "https://t.me/rajonka46"),
]
OLD_FORMS = [("telegram", "@chel_news"), ("telegram", "https://t.me/chel_news/"), ("telegram", "t.me/na@me_x")]


@pytest.mark.parametrize("source_type, value", REAL_FORMS + OLD_FORMS)
def test_old_keys_are_kept(source_type, value):
    """The collector parses twice: the job, then the parser on the job's key."""
    once = sources.parse(source_type, value).key
    assert once == _old_key(source_type, value)
    assert sources.parse(source_type, once).key == once


@pytest.mark.parametrize("source_type, typed, expected", [
    ("telegram", "@chel_news", None), ("telegram", "+51mU9ASrA39jOTQy", None),
    ("telegram", "t.me/joinchat/AbCdEfGh12", None), ("telegram", "tg://resolve?domain=chel_news", None),
    ("vk", "club123", None), ("vk", "https://vk.com/x.y_group", None), ("vk", "https://new.vk.com/name", None),
    ("vk", "https://t.me/rajonka46", "wrong_platform:telegram"),
    ("telegram", "https://vk.com/club1", "wrong_platform:vk"),
    ("telegram", "https://t.me/c/123/45", "not_an_address"),       # a private channel's post link
    ("telegram", "https://t.me/addlist/AbCdEfGh123", "not_an_address"),
    ("telegram", "t.me/share/url?url=x", "not_an_address"),
    ("telegram", "t.me/boost/chel_news", "not_an_address"),
    ("telegram", "https://t.me/+79991234567", "not_an_address"),  # a phone, not an invite
    ("telegram", "tg://join?invite=AbCdEfGhIjKlMnOp", None),
    ("vk", "https://vk.me/club1", None),
    ("vk", "https://vk.com/id123", "not_an_address"),             # a person
    ("vk", "https://vk.com/feed", "not_an_address"),
    ("vk", "https://vk.com/wall-1_2", "not_an_address"),
    ("vk", "https://vk.me/join/AbCdEf", "not_an_address"),        # a chat invite, not a group
    ("vk", "https://vk.com/board123", "not_an_address"),
    ("vk", "https://vk.com/clips", "not_an_address"),
    ("vk", "https://vk.com/music_club", None),                    # contains a service word, is a name
    ("telegram", "https://t.me/share_news", None),
    ("rss", "https://[x/rss", "not_an_address"),
    ("rss", "https://site.ru:99999/rss", "not_an_address"),
    ("telegram", "https://t.me/", "not_an_address"),
    ("telegram", "Жесть Челябинск", "not_an_address"),
    ("vk", "https://vk.com/", "not_an_address"),
    ("rss", "https://chel.ru/rss", None),
])
def test_problem(source_type, typed, expected):
    assert sources.problem(source_type, typed) == expected


def test_more_forms():
    assert sources.parse("telegram", "tg://resolve?domain=chel_news").url == "https://t.me/chel_news"
    assert sources.parse("vk", "https://new.vk.com/name").key == "name"
    assert sources.parse("vk", "vkontakte.ru/name").url == "https://vk.com/name"


def test_one_invite_or_group_in_two_forms_matches():
    assert sources.parse("telegram", "+AbCdEfGh12").match == sources.parse("telegram", "t.me/joinchat/AbCdEfGh12").match
    assert sources.parse("vk", "club1").match == sources.parse("vk", "public1").match == sources.parse("vk", "event1").match
    assert sources.parse("vk", "club1").match != sources.parse("vk", "club12").match


def test_a_broken_feed_address_does_not_raise():
    assert sources.parse("rss", "https://[x/rss").match == "https://[x/rss"
    assert sources.parse("rss", "https://site.ru:99999/rss").key == "https://site.ru:99999/rss"
    assert sources.safe_for_log("rss", "https://u:p@site.ru:99999/rss") == "site.ru:99999/rss"
    assert sources.label("rss", "https://[x/rss") == "https://[x/rss"


def test_a_tg_join_link_is_an_invite():
    assert sources.parse("telegram", "tg://join?invite=AbCdEfGhIjKlMnOp").url == "https://t.me/+AbCdEfGhIjKlMnOp"


def test_feeds_compare_by_case_of_the_path_and_decoded_query():
    assert sources.parse("rss", "https://site.ru/RSS").match != sources.parse("rss", "https://site.ru/rss").match
    assert sources.parse("rss", "https://SITE.ru/rss").match == sources.parse("rss", "https://www.site.ru/rss/").match
    assert sources.parse("rss", "https://news.yandex.ru/search.rss?text=Хабаровск").match == \
        sources.parse("rss", "https://news.yandex.ru/search.rss?text=%D0%A5%D0%B0%D0%B1%D0%B0%D1%80%D0%BE%D0%B2%D1%81%D0%BA").match
    assert sources.parse("rss", "https://site.ru/rss?text=a%26b").match != sources.parse("rss", "https://site.ru/rss?text=a&b").match
    assert sources.parse("rss", "https://site.ru/rss?b=2&a=1").match == sources.parse("rss", "https://site.ru/rss?a=1&b=2").match


def test_a_foreign_link_gets_its_own_platforms_label():
    assert sources.label("vk", "https://t.me/rajonka46") == "rajonka46"


def test_feed_credentials_never_reach_the_log():
    assert sources.safe_for_log("rss", "https://user:pw@chel.ru:8080/rss?x=1") == "https://chel.ru:8080/rss?x=1"
    assert sources.safe_for_log("telegram", "@chel") == "@chel"
