"""One text pipeline for the whole engine (was duplicated in pilot_engine.py and pilot_appk.py).

* norm_text / stem / tokens / stem_string — the LEGACY pipeline, byte for byte: the FTS5 column `stems` of
  codes_rk.db is built with stem_string (sync_codes.py), so it must not change while the index is not rebuilt.
  The two former copies differed only in their stop words: STOP_CHAT (the chat) and STOP_APPK (the APPK check).
* lemmas() — the V2.0 layer for re-ranking and fact matching: Russian words -> pymorphy3 normal form, Kazakh words
  (any of әғқңөұүһі) -> kz_stem (case / plural / possessive / verb endings, several passes), Latin -> lower case.
  pymorphy3 is imported lazily: the chat and the legacy search never load it.
* scrub — the server's Zero-PII shredder (pii.scrub_pii), the mandatory entrance of every engine."""
import re
import threading
from functools import lru_cache

from pii import scrub_pii as scrub  # noqa: F401  (re-exported: engine code takes it from here)

_WORD = re.compile(r"[a-zа-яёәғқңөұүһі0-9]+")
_STOP_COMMON = """и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было
вот от меня еще нет о из ему когда даже ну ли если уже или ни быть был него до вас вам ведь там потом себя
ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтобы без чего раз тоже себе под будет
тогда кто этот того потому этого какой совсем ним здесь этом один мой тем нее сейчас были куда всех можно при
об другой после над больше тот через эти нас про всего них какая много эту моя свою этой перед им более всегда
между"""
STOP_CHAT = set((_STOP_COMMON + """ который которая которые является года год ст статьи статья пункт подпункт п ч рк республики казахстан
настоящего кодекса кодексом законом сноска мне меня мой моя мою мои очень просто хочу помогите что делать
және мен бен пен де та те бұл осы сол ол біз сіз үшін туралы бойынша жөнінде немесе бірақ сондықтан егер еді
деп қана ғана әр барлық сұраймын сізге сіздің жылғы бап тармақ тармақша кодекс""").split())
STOP_APPK = set((_STOP_COMMON + """ прошу просим ваш вашего вашей уважаемый уважаемая сообщаем также данный данной указанный который которая
которые является года год г ст статьи статья пункт п ч рк республики казахстан
және мен бен пен де та те бұл осы сол ол біз сіз үшін туралы бойынша жөнінде немесе бірақ сондықтан егер еді
деп қана ғана әр барлық сұраймын сізге сіздің жылғы""").split())
_SUFFIXES = sorted("""иями ями ами ого его ому ему ыми ими ешь ете ить ать ять еть ует уют ость ости ние ния нию нии
ием ией ах ях ов ев ей ой ий ый ая яя ое ее ую юю ом ем ам ям их ых ия ие ию ии а я о е ы и у ю ь
лары лері дары дері тары тері лар лер дар дер тар тер ның нің дың дің тың тің ған ген қан кен ға ге қа ке
нан нен дан ден тан тен ды ді ты ті ны ні ын ін сы сі""".split(), key=len, reverse=True)


def norm_text(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def stem(w: str) -> str:
    if len(w) <= 4 or w.isdigit():
        return w
    for _ in range(2):
        for s in _SUFFIXES:
            if w.endswith(s) and len(w) - len(s) >= 4:
                w = w[:-len(s)]
                break
        else:
            break
    return w[:7]


def tokens(text: str, stop=STOP_CHAT) -> list[str]:
    return [stem(w) for w in _WORD.findall(norm_text(text)) if w not in stop and len(w) > 1]


def stem_string(text: str) -> str:
    return " ".join(tokens(text))


# ---------------------------------------------------------------- V2.0: lemmas
_KZ_LETTERS = re.compile(r"[әғқңөұүһі]")
# Kazakh endings, longest first: plural, possessive, case, verb / participle. Stripped from the end, several passes,
# the stem keeps at least 3 letters (the language is agglutinative: «жұмыстарымыздан» -> «жұмыс»).
_KZ_SUFFIXES = sorted("""лар лер дар дер тар тер ым ім м ың ің ң ымыз іміз мыз міз ыңыз іңіз ңыз ңіз сы сі ы і
ның нің дың дің тың тің ға ге қа ке на не а е ны ні ды ді ты ті н да де та те нда нде нан нен дан ден тан тен
мен бен пен ғы гі қы кі дағы дегі тағы тегі ған ген қан кен атын етін йтын йтін у ып іп п ды ді ты ті
ма ме ба бе па пе мақ мек бақ бек пақ пек шы ші лық лік дық дік тық тік сыз сіз""".split(), key=len, reverse=True)
_morph = None
_morph_lock = threading.Lock()


def kz_stem(w: str) -> str:
    for _ in range(4):
        for s in _KZ_SUFFIXES:
            if w.endswith(s) and len(w) - len(s) >= 3:
                w = w[:-len(s)]
                break
        else:
            break
    return w


def _analyzer():
    global _morph
    if _morph is None:
        with _morph_lock:
            if _morph is None:
                import pymorphy3
                _morph = pymorphy3.MorphAnalyzer(lang="ru")
    return _morph


@lru_cache(maxsize=50000)
def lemma(w: str) -> str:
    """One lower-case word -> its lemma (RU: pymorphy3; KZ: kz_stem; Latin / digits: as is)."""
    if _KZ_LETTERS.search(w):
        return kz_stem(w)
    if re.search(r"[а-я]", w):
        return _analyzer().parse(w)[0].normal_form.replace("ё", "е")
    return w


def lemmas(text: str, stop=STOP_APPK) -> list[str]:
    return [lemma(w) for w in _WORD.findall(norm_text(text)) if w not in stop and len(w) > 1]


def warm() -> None:
    """Load pymorphy3 now (the first request should not pay for it)."""
    lemma("обращение")
