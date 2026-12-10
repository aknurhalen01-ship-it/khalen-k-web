"""Regions of Kazakhstan (17 oblystar + 3 cities of republican significance) and the mapping
from a GeoIP record to a region code. The IP itself never reaches this module."""

# code -> (kk, ru, en)
REGIONS = {
    "ast": ("Астана", "Астана", "Astana"),
    "ala": ("Алматы", "Алматы", "Almaty"),
    "shy": ("Шымкент", "Шымкент", "Shymkent"),
    "abai": ("Абай облысы", "Абайская область", "Abai Region"),
    "akm": ("Ақмола облысы", "Акмолинская область", "Akmola Region"),
    "akt": ("Ақтөбе облысы", "Актюбинская область", "Aktobe Region"),
    "alm": ("Алматы облысы", "Алматинская область", "Almaty Region"),
    "atr": ("Атырау облысы", "Атырауская область", "Atyrau Region"),
    "vko": ("Шығыс Қазақстан облысы", "Восточно-Казахстанская область", "East Kazakhstan Region"),
    "zhb": ("Жамбыл облысы", "Жамбылская область", "Jambyl Region"),
    "zht": ("Жетісу облысы", "Жетысуская область", "Zhetysu Region"),
    "zko": ("Батыс Қазақстан облысы", "Западно-Казахстанская область", "West Kazakhstan Region"),
    "kar": ("Қарағанды облысы", "Карагандинская область", "Karaganda Region"),
    "kos": ("Қостанай облысы", "Костанайская область", "Kostanay Region"),
    "kyz": ("Қызылорда облысы", "Кызылординская область", "Kyzylorda Region"),
    "man": ("Маңғыстау облысы", "Мангистауская область", "Mangystau Region"),
    "pav": ("Павлодар облысы", "Павлодарская область", "Pavlodar Region"),
    "sko": ("Солтүстік Қазақстан облысы", "Северо-Казахстанская область", "North Kazakhstan Region"),
    "tur": ("Түркістан облысы", "Туркестанская область", "Turkistan Region"),
    "ult": ("Ұлытау облысы", "Улытауская область", "Ulytau Region"),
}

# Cities first: more precise than GeoIP subdivisions (e.g. Semey belongs to the Abai Region since 2022).
CITY_TO_REGION = {
    "astana": "ast", "nur-sultan": "ast", "nursultan": "ast", "akmola": "ast", "tselinograd": "ast",
    "almaty": "ala", "alma-ata": "ala",
    "shymkent": "shy", "chimkent": "shy",
    "semey": "abai", "semipalatinsk": "abai", "kurchatov": "abai", "ayagoz": "abai",
    "kokshetau": "akm", "stepnogorsk": "akm", "shchuchinsk": "akm",
    "aktobe": "akt", "aqtobe": "akt", "khromtau": "akt",
    "konaev": "alm", "kapchagay": "alm", "kapshagay": "alm", "talgar": "alm", "kaskelen": "alm", "esik": "alm",
    "atyrau": "atr", "kulsary": "atr",
    "oskemen": "vko", "ust-kamenogorsk": "vko", "ridder": "vko", "zyryanovsk": "vko", "altay": "vko",
    "taraz": "zhb", "zhanatas": "zhb", "shu": "zhb",
    "taldykorgan": "zht", "taldyqorghan": "zht", "zharkent": "zht", "tekeli": "zht",
    "oral": "zko", "uralsk": "zko", "aksay": "zko",
    "karaganda": "kar", "qaraghandy": "kar", "temirtau": "kar", "balkhash": "kar", "saran": "kar", "shakhtinsk": "kar",
    "kostanay": "kos", "qostanay": "kos", "rudny": "kos", "lisakovsk": "kos",
    "kyzylorda": "kyz", "qyzylorda": "kyz", "baikonur": "kyz", "aral": "kyz",
    "aktau": "man", "aqtau": "man", "zhanaozen": "man",
    "pavlodar": "pav", "ekibastuz": "pav", "aksu": "pav",
    "petropavl": "sko", "petropavlovsk": "sko",
    "turkistan": "tur", "turkestan": "tur", "kentau": "tur", "arys": "tur", "saryagash": "tur",
    "zhezkazgan": "ult", "satpayev": "ult", "satbayev": "ult",
}

# Subdivision (oblast) keywords, most specific first («almaty oblysy» before the city «almaty»).
SUBDIVISION_KEYWORDS = [
    ("almaty oblys", "alm"), ("almaty region", "alm"), ("almaty province", "alm"),
    ("east kazakhstan", "vko"), ("west kazakhstan", "zko"), ("north kazakhstan", "sko"),
    ("south kazakhstan", "tur"), ("turkistan", "tur"), ("turkestan", "tur"),
    ("abai", "abai"), ("abay", "abai"),
    ("akmola", "akm"), ("aqmola", "akm"),
    ("aktobe", "akt"), ("aqtobe", "akt"),
    ("atyrau", "atr"),
    ("zhambyl", "zhb"), ("jambyl", "zhb"),
    ("zhetysu", "zht"), ("jetisu", "zht"),
    ("karaganda", "kar"), ("qaraghandy", "kar"),
    ("kostanay", "kos"), ("qostanay", "kos"),
    ("kyzylorda", "kyz"), ("qyzylorda", "kyz"),
    ("mangystau", "man"), ("mangghystau", "man"), ("mangistau", "man"),
    ("pavlodar", "pav"),
    ("ulytau", "ult"),
    ("astana", "ast"), ("nur-sultan", "ast"),
    ("shymkent", "shy"),
    ("almaty", "ala"),
]


def _name(node) -> str:
    if not isinstance(node, dict):
        return ""
    names = node.get("names") or {}
    return str(names.get("en") or "").strip().lower()


def region_from_record(rec) -> str | None:
    """Region code for a GeoIP record (MaxMind/DB-IP layout), or None outside Kazakhstan."""
    if not isinstance(rec, dict):
        return None
    if ((rec.get("country") or {}).get("iso_code") or "").upper() != "KZ":
        return None
    city = _name(rec.get("city"))
    if city in CITY_TO_REGION:
        return CITY_TO_REGION[city]
    for sub in rec.get("subdivisions") or []:
        name = _name(sub)
        for key, code in SUBDIVISION_KEYWORDS:
            if key in name:
                return code
    return None


def regions_list() -> list[dict]:
    return [{"code": c, "kk": n[0], "ru": n[1], "en": n[2]} for c, n in REGIONS.items()]
