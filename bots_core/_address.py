"""Адрес сайта в тексте поста: одно правило для очистителя и поиска мусора
(с v0.8.0; до этого очиститель знал только .ru/.com/.net/.org/.info/.рф и
пропускал «vk.me/…», «onelink.to/…», «yakutia.click», а поиск мусора в
bots_core/leftovers.py их находил - замер 10-17.11.2026).

FOUND - где начинается адрес (поиск мусора: есть ли в строке адрес).
TOKEN - адрес целиком, для вырезания (очиститель).
"""
import re

# Адрес в тексте поста. Признак - вид адреса, а не список
# окончаний: (1) https:// и www.; (2) что угодно с точкой и путём
# («onelink.to/ujk2hq», «vk.com/club1»); (3) голый домен из двух и больше
# частей с настоящим окончанием - код страны (_CC, ISO 3166 и su/eu/uk/ac) или
# общее (_GTLD), кириллицей - кириллическое, - и в конце предложения перед
# точкой. Регистр: окончание и все части, кроме первой буквы, строчные
# («yakutia.click», «Onelink.to», «Wink.tv» в начале строки или в названии -
# адрес), или домен целиком заглавными («URA.NEWS», «СК.РФ»). Не адрес: смесь
# («Yandex.Pro», «школу.Life» без пробела) - название или опечатка; имя
# аккаунта с точкой («vlados.eskimos», «stomatolog.kate») и большинство имён
# файлов («отчёт.pdf», «node.js») - окончание не настоящее; почта
# («hr.pro@mail.ru»). Имя файла с окончанием-страной («readme.md», «main.py»)
# найдётся - в постах городских пабликов таких не бывает (0 на 10559 постах).
# Замер 10.11.2026 (10559 постов max_parser): без проверки окончания из 14
# находок 5 были именами аккаунтов.
_CC = ("ac ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bm bn bo br bs bt bw"
       " by bz ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg er es et"
       " eu fi fj fk fm fo fr ga gb gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id"
       " ie il im in io iq ir is it je jm jo jp ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu"
       " lv ly ma mc md me mg mh mk ml mm mn mo mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np"
       " nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc sd se sg sh si sk"
       " sl sm sn so sr ss st su sv sx sy sz tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug uk us uy"
       " uz va vc ve vg vi vn vu wf ws ye yt za zm zw").split()
# Общие окончания, которые встречаются в постах городских пабликов;
# пополняется, если ежемесячная проверка увидит адрес с другим.
_GTLD = ("com net org info biz pro app dev online site website store shop club media news live life"
         " space tech world xyz top fun click link house city moscow tatar travel group agency studio"
         " center today blog cloud team work zone digital email photo guru expert art design family"
         " games taxi auto events school academy clinic health fitness education market").split()
_CYR = "рф москва онлайн сайт рус дети орг".split()


def _ends(words: list) -> str:
    """Окончания строчными и заглавными; длинные первыми (com раньше co)."""
    words = sorted(words, key=len, reverse=True)
    return "(?:" + "|".join(words) + ")", "(?:" + "|".join(w.upper() for w in words) + ")"


_LAT, _LAT_UP = _ends(_CC + _GTLD)
_RUS, _RUS_UP = _ends(_CYR)
_START = r"(?<![\w@.-])"              # не середина слова, не почта, не продолжение домена
_END = r"(?![\w@-])(?!\.\w)"          # дальше не слово, не почта; точка - только конец предложения
_ADDRESS = (
    r"https?://|\bwww\."
    rf"|{_START}[\w-]+(?:\.[\w-]+)*\.[a-z]{{2,12}}/[^\s/]"
    rf"|(?-i:{_START}[A-Za-z0-9][a-z0-9-]*[a-z0-9]\.(?:[a-z0-9][a-z0-9-]*[a-z0-9]\.)*{_LAT}{_END})"
    rf"|(?-i:{_START}(?:[A-Z0-9][A-Z0-9-]*[A-Z0-9]\.)+{_LAT_UP}{_END})"
    rf"|(?-i:{_START}[а-яёА-ЯЁ0-9][а-яё0-9-]*[а-яё0-9]\.(?:[а-яё0-9][а-яё0-9-]*[а-яё0-9]\.)*{_RUS}{_END})"
    rf"|(?-i:{_START}(?:[А-ЯЁ0-9][А-ЯЁ0-9-]*[А-ЯЁ0-9]\.)+{_RUS_UP}{_END})"
)

FOUND = _ADDRESS

# Адрес целиком: от начала (как в FOUND) до пробела. Голый домен - ровно
# домен (до точки конца предложения). Пробел внутри адреса («site. ru») не
# допускается: «министр. РФ», «году. Рф» - конец предложения, а не адрес
# (до v0.8.0 очиститель вырезал «министр. РФ» как «министр.рф»).
TOKEN = re.compile(
    r"https?://\S+|\bwww\.\S+"
    rf"|{_START}[\w-]+(?:\.[\w-]+)*\.[a-z]{{2,12}}/\S*"
    rf"|(?-i:{_START}[A-Za-z0-9][a-z0-9-]*[a-z0-9]\.(?:[a-z0-9][a-z0-9-]*[a-z0-9]\.)*{_LAT}{_END})"
    rf"|(?-i:{_START}(?:[A-Z0-9][A-Z0-9-]*[A-Z0-9]\.)+{_LAT_UP}{_END})"
    rf"|(?-i:{_START}[а-яёА-ЯЁ0-9][а-яё0-9-]*[а-яё0-9]\.(?:[а-яё0-9][а-яё0-9-]*[а-яё0-9]\.)*{_RUS}{_END})"
    rf"|(?-i:{_START}(?:[А-ЯЁ0-9][А-ЯЁ0-9-]*[А-ЯЁ0-9]\.)+{_RUS_UP}{_END})",
    re.IGNORECASE)
