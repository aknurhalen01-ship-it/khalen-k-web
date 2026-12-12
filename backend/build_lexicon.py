#!/usr/bin/env python3
"""Build the emotion-pragmatic lexicon of the pilot «Законодательный SOS»: data/emotion_lexicon.json (server only, not in git).

Sources (downloaded at build time, never committed raw):
  * RusEmoLex  — https://github.com/nl-pi/rusemolex   (1 024 units, classes: радость / удивление / злость / страх / грусть)
  * Sentimental — https://github.com/text-machine-lab/sentimental  (russian.csv: word, score −5 … +5)
Cleanup: household / food / entertainment / goods words and the legal subject matter itself (долг, суд, штраф …) are
dropped; the rest is cut to stems with the engine's own ending normalisation (pilot_engine.stem), so the runtime lookup
is a plain dict hit. Plus a hand-checked block of RU + KZ markers (phrases, weights 1–3) for all states, calm ones included.

Categories: positive_goal, confusion, anger, fear, despair + the neutral base neutral_consult (markers only).

Usage:  python3 build_lexicon.py [--data DIR] [--copy DIR]   (--copy: an extra copy, e.g. for a staging test)
TLS is always verified; the result is written atomically and must stay under 150 KB.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pilot_engine import stem  # noqa: E402  — the same ending normalisation as at runtime

SOURCES = {
    "rusemolex": "https://raw.githubusercontent.com/nl-pi/rusemolex/HEAD/RusEmoLex.csv",
    "sentimental": "https://raw.githubusercontent.com/text-machine-lab/sentimental/master/sentimental/word_list/russian.csv",
}
MAX_DOWNLOAD = 2 * 1024 * 1024
MAX_SIZE = 150 * 1024
CATS = ("positive_goal", "confusion", "anger", "fear", "despair")

EMO_CLASS = {"Радость": "positive_goal", "Удивление": "confusion", "Злость": "anger", "Страх": "fear", "Грусть": "despair"}
# Sentimental has scores but no classes: a negative word goes to a category only through these seeds, else it is dropped
SEEDS = {
    "anger": r"^(зл|гнев|ярост|бешен|возмущ|негодо|груб|хам|нагл|обман|лжив|подл|униж|оскорб|издева|раздраж|несправедл|"
             r"злоб|враждеб|агресс|цинич|произвол|беспредел|жульн|вымогат|высокомер|презр|ненавис|лицемер)",
    "fear": r"^(страх|страш|боязн|боят|боюсь|испуг|пуга|тревог|тревож|опасн|опасен|опаса|угроз|угрожа|паник|ужас|жутк|"
            r"давлен|шантаж|запуг|преслед|беззащит|напуган|волнен|беспоко)",
    "despair": r"^(устал|утомл|безнад|безысход|бессил|отчая|тоск|уныл|печал|горе|горьк|депресс|безрадост|обреч|изнур|"
               r"измуч|измотан|затяг|затянут|волокит|бесполез|напрасн|беспомощ|одинок|тщетн|невыносим|опустош)",
    "confusion": r"^(непонят|неясн|запутан|сомнит|сомнен|растерян|странн|неопредел|загадоч|удивит|недоум|противоречив)",
}
# household junk: food, entertainment, goods, looks — no signal for a legal conversation
JUNK = re.compile(
    r"^(вкус|сладк|сочн|аромат|аппетит|сытн|еда|ед[ауые]$|блюд|десерт|шоколад|торт|пицц|кофе|чай|винн|вино|пив|коктейл|ресторан|"
    r"кафе|кулинар|кино|фильм|сериал|музык|мелод|песн|концерт|танц|игр|развлек|весел|праздн|вечерин|пляж|курорт|отпуск|"
    r"туризм|модн|стильн|наряд|одежд|обув|косметик|парфюм|красив|прелест|очаров|симпатич|мил[ыа]|миловид|сексуал|эротич|"
    r"гламур|уютн|мягк|пушист|блестящ|ярк|цветн|комфорт|удобн|недорог|дешев|скидк|товар|гаджет|смартфон|ноутбук|бренд|"
    r"дизайн|шикарн|роскош|элегант|изящн|нарядн|пикантн|хрустящ|свеж|душист|нежн|сладост|лакомств|смешн|забавн|прикольн|"
    r"красот|аппетитн|шедевр|хит|фанат|поп|рок|джаз|спорт|футбол|хоккей|мяч|кукл|игрушк|сувенир|подарк|подарок|"
    r"ржа|оборж|подурач|дурач|озорн|шал[иу]|потиск|тиск|бодр|взбодр|ласк|нега$|нежит|обним|целов|поцел|флирт|кайф|"
    r"прикол|юмор|шут|смех|смеш|хохо|улыб|задор|резв|игрив|баловс|балова)")
# the legal subject matter itself: it names the case, not the feeling
DOMAIN = re.compile(
    r"^(долг|штраф|суд|арест|развод|увол|кредит|налог|жалоб|претенз|иск|преступ|наказ|наруш|вред|ущерб|болезн|болен|больн|"
    r"смерт|умер|полиц|тюрьм|задолж|просроч|убыт|потер|краж|вор|бедн|нищ|травм|авари|пожар|конфликт|спор|сирот|вдов|"
    r"инвалид|договор|закон|право|юрист|адвокат|налогов|банк|деньг|денежн|зарплат|работ|дом|квартир|семь|ребен|дет)")

# hand-checked RU + KZ markers: (pattern, weight); a pattern is a lowercase prefix (ё -> е) matched at a word start,
# «…$» = whole word only. Weight 2 — a clear marker, 3 — an acute one (alone gives intensity 2).
MARKERS = {
    "neutral_consult": [
        ("как оформить", 2), ("как правильно", 2), ("какие документы", 2), ("какой порядок", 2), ("порядок оформления", 2),
        ("что нужно для", 1), ("нужно ли", 1), ("можно ли", 1), ("образец", 1), ("шаблон", 1), ("как составить", 2),
        ("как зарегистрировать", 2), ("какой срок", 1), ("подскажите", 1),
        ("қалай рәсімде", 2), ("рәсімдеу", 2), ("қандай құжат", 2), ("қалай дұрыс", 2), ("тәртібі қандай", 2), ("үлгісі", 1),
        ("мерзімі қандай", 1), ("айтып беріңіз", 1), ("қалай тіркеу", 2), ("бола ма", 1), ("керек пе", 1),
    ],
    "positive_goal": [
        ("договорил", 2), ("удалось договориться", 3), ("мирно", 2), ("мирным путем", 2), ("полюбовно", 2),
        ("без суда", 2), ("по-хорошему", 2), ("пришли к соглашению", 3), ("мировое соглашение", 2), ("хотим оформить", 2),
        ("хотим заключить", 2), ("планируем", 2), ("покупаем", 2), ("покупка", 1), ("купить квартиру", 2),
        ("сделка", 1), ("открыть ип", 2), ("открыть бизнес", 2), ("заключить договор", 2),
        ("чтобы не было споров", 3), ("чтобы потом не было", 3), ("заранее", 1), ("закрепить", 2),
        ("келісім", 2), ("келістік", 2), ("келісіп алдық", 3), ("бейбіт", 2), ("сотсыз", 2), ("сатып ал", 2),
        ("жеке кәсіпкер ашу", 2), ("ашқымыз келеді", 2), ("жоспарлап", 2), ("алдын ала", 1), ("дау болмас үшін", 3),
        ("бекіту", 2), ("бекіткіміз", 2), ("ортақ шешім", 2),
    ],
    "confusion": [
        ("не знаю", 2), ("не понимаю", 2), ("запутал", 2), ("растерян", 2), ("куда обращаться", 2), ("куда идти", 2),
        ("куда подавать", 2), ("к кому обратиться", 2), ("что мне делать", 2), ("с чего начать", 2), ("не разбираюсь", 2),
        ("непонятно", 2), ("сомневаюсь", 2), ("не уверен", 1), ("странно", 1), ("как быть", 2),
        ("голова кругом", 3), ("не могу понять", 2),
        ("білмеймін", 2), ("түсінбеймін", 2), ("түсініксіз", 2), ("шатастым", 2), ("абдырап", 2), ("қайда бару", 2),
        ("қайда жүгіну", 2), ("кімге жүгіну", 2), ("не істерімді", 2), ("неден бастау", 2), ("күмәнім", 1), ("сенімсізмін", 1),
    ],
    "anger": [
        ("возмущ", 2), ("бесит", 2), ("злит", 2), ("зла не хватает", 3), ("достали", 2), ("надоело", 2), ("обид", 1),
        ("несправедлив", 2), ("наглост", 2), ("нагло", 2), ("издева", 2), ("унижа", 2), ("хамство", 2), ("обманули", 2),
        ("обман", 1), ("кинули", 2), ("беспредел", 3), ("произвол", 2), ("сколько можно", 2),
        ("ашуым", 2), ("ызалан", 2), ("ызам келеді", 2), ("намысыма", 2), ("әділетсіз", 2), ("ренжідім", 2), ("алдады", 2),
        ("алдап кетті", 2), ("мазақ", 2), ("шектен шықты", 3), ("тойдым", 2), ("жүйкеме тиді", 2),
    ],
    "fear": [
        ("боюсь", 2), ("страшно", 2), ("страх$", 2), ("страха$", 2), ("опасаюсь", 2), ("угрожа", 2),
        ("запугива", 2), ("преследу", 2), ("паник", 3), ("тревож", 2), ("караулят", 2), ("под дверью", 2), ("трясет", 3),
        ("в ужасе", 3), ("ужас", 2), ("давят", 2), ("шантаж", 2), ("за детей боюсь", 3), ("небезопасно", 2),
        ("қорқам", 2), ("қорқып", 2), ("қорқыт", 2), ("үрей", 2), ("қауіп төн", 3), ("алаңда", 1), ("мазасыз", 2),
        ("қысым көрсет", 2), ("бопса", 2), ("дірілдеп", 3),
    ],
    "despair": [
        ("безысход", 3), ("нет сил", 3), ("сил нет", 3), ("руки опускаются", 3), ("отчаян", 3), ("последняя надежда", 3),
        ("никто не помогает", 2), ("бесполезно", 2), ("ничего не поможет", 3), ("устал", 2), ("вымотал", 2), ("не могу больше", 3),
        ("тянут", 1), ("волокит", 2), ("месяцами", 1), ("футболят", 2), ("замкнутый круг", 2), ("не знаю как жить", 3),
        ("амалым жоқ", 3), ("үмітім үзіл", 3), ("шаршадым", 2), ("көмектеспейді", 2), ("күшім жоқ", 3), ("әбден шаршадым", 3),
        ("созып жатыр", 2), ("айлап", 1), ("пайдасы жоқ", 2), ("тұйық", 2),
    ],
}


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "khalen-k-lexicon-build/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:        # default context: certificates verified
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise RuntimeError(f"{url}: larger than {MAX_DOWNLOAD} bytes, refusing")
    return data


def keep(word: str, min_len: int = 4) -> str:
    """A clean single word -> its stem, or '' for junk / subject matter / too short."""
    w = word.strip().lower().replace("ё", "е")
    if not re.fullmatch(r"[а-я-]{3,}", w) or JUNK.match(w) or DOMAIN.match(w):
        return ""
    s = stem(w)
    return s if len(s) >= min_len else ""


def build():
    raw = {k: fetch(u) for k, u in SOURCES.items()}
    stems, why = {}, {}                                   # stem -> category; ambiguous stems are dropped
    clash = set()

    def put(s, cat, src):
        if not s or s in clash:
            return
        if s in stems and stems[s] != cat:
            if why[s] == "rusemolex" and src != "rusemolex":   # the curated classes win over the seeds
                return
            clash.add(s)
            del stems[s]
            return
        stems[s], why[s] = cat, src

    emo_rows = list(csv.reader(io.StringIO(raw["rusemolex"].decode("utf-8-sig")), delimiter=";"))[1:]
    for row in emo_rows:
        if len(row) >= 3 and row[2] in EMO_CLASS and " " not in row[0].strip():
            put(keep(row[0]), EMO_CLASS[row[2]], "rusemolex")
    sent_rows = list(csv.reader(io.StringIO(raw["sentimental"].decode("utf-8-sig"))))[1:]
    for row in sent_rows:
        if len(row) != 2:
            continue
        try:
            score = float(row[1])
        except ValueError:
            continue
        w = row[0].strip().lower().replace("ё", "е")
        if 2 <= score <= 4:                                   # +2.5 / +3.3: approval, success, agreement
            put(keep(w, 5), "positive_goal", "sentimental")
        elif -5 <= score <= -2:                              # −2.5 / −3.3 / −5: only through a category seed
            for cat, rx in SEEDS.items():
                if re.match(rx, w):
                    put(keep(w, 5), cat, "sentimental")
                    break
    by_cat = {c: sorted(s for s, k in stems.items() if k == c) for c in CATS}
    out = {
        "version": 1,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sources": {k: {"url": SOURCES[k], "sha256": hashlib.sha256(v).hexdigest(), "bytes": len(v)} for k, v in raw.items()},
        "note": "stems derived from RusEmoLex and Sentimental (no license declared in either repository) + hand-checked RU/KZ markers",
        "stems": by_cat,
        "markers": {c: [[p, w] for p, w in m] for c, m in MARKERS.items()},
    }
    return out, len(emo_rows), len(sent_rows), len(clash)


def write_atomic(path: str, blob: bytes):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("KHALEN_DATA", "/opt/khalen-k/data"))
    ap.add_argument("--copy", default=None)
    a = ap.parse_args()
    out, n_emo, n_sent, n_clash = build()
    blob = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(blob) > MAX_SIZE:
        sys.exit(f"FAILED: {len(blob)} bytes > {MAX_SIZE}, nothing written")
    for d in dict.fromkeys(x for x in (a.data, a.copy) if x):
        write_atomic(os.path.join(d, "emotion_lexicon.json"), blob)
    n_mark = sum(len(m) for m in MARKERS.values())
    kz = sum(1 for m in MARKERS.values() for p, _ in m if re.search(r"[әғқңөұүһі]", p))
    print(json.dumps({"bytes": len(blob), "source_rows": {"rusemolex": n_emo, "sentimental": n_sent}, "dropped_ambiguous": n_clash,
                      "stems": {c: len(v) for c, v in out["stems"].items()},
                      "markers": {c: len(m) for c, m in MARKERS.items()}, "markers_total": n_mark, "markers_kz": kz},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
