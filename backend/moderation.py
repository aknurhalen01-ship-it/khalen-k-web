"""Fast local anti-spam heuristics for «SOS: Paws» and the «Victory feed» (no network, no AI).

* HARD signals reject a post at once, even while Gemini is available (no quota spent on obvious junk):
  gibberish (few letters / a long run of one character), more than 2 links, advertising (casino, bets, promo codes …
  twice, or once together with a link), the same text as the author's own post of the last 24 hours (flood).
* SOFT signals never reject by themselves. They only matter when the AI is unavailable: a soft signal sends the
  post to manual premoderation instead of publishing it unchecked.

The text that goes to the AI is anonymised AGAIN here (scrub_pii) — the endpoints already scrubbed it once.
Pure functions: nothing is stored, nothing is logged."""
import hashlib
import re
from dataclasses import dataclass, field

from pii import scrub_pii

URL_RX = re.compile(r"(?:https?://|www\.)\S+|\b[a-z0-9-]{2,}\.(?:com|ru|kz|net|org|io|me|xyz|top|bet|info|biz|online|site)\b",
                    re.IGNORECASE)
MESSENGER_RX = re.compile(r"t\.me/|wa\.me/|whatsapp|instagram\.com|tiktok\.com|vk\.com|telegram\s*канал", re.IGNORECASE)
AD_RX = re.compile(
    r"казино|онлайн[\s-]*казино|букмекер|1\s*x\s*bet|pin[\s-]*up|промо[\s-]*код|ставк\w*\s+на\s+спорт|"
    r"заработ\w*\s+(?:в\s+интернете|онлайн|без\s+вложений)|пассивн\w+\s+доход|быстр\w+\s+(?:деньги|займ\w*)|"
    r"кредит\w*\s+без\s+отказ\w*|микро(?:займ|кредит)\w*|крипт\w*\s+(?:сигнал|инвест)\w*|"
    r"ұтыс\s+ойын|казинода|онлайн\s+табыс|"
    r"casino|bookmaker|betting|promo\s*code|earn\s+money|passive\s+income|crypto\s+(?:signals?|invest\w*)|"
    r"payday\s+loan",
    re.IGNORECASE)
RUN_RX = re.compile(r"([^\W_])\1{9,}", re.UNICODE)   # one letter / digit repeated 10+ times («ааааааааааа»)

MIN_LETTER_RATIO = 0.5
MAX_LINKS = 2
CAPS_RATIO = 0.7
SNIPPET_MAX = 300


@dataclass
class Check:
    hard: str | None = None                       # category that rejects at once (gibberish / advertising / flood)
    soft: list[str] = field(default_factory=list)  # reasons for premoderation when the AI is unavailable

    @property
    def clean(self) -> bool:
        return self.hard is None and not self.soft


def _letters(text: str) -> int:
    return sum(1 for ch in text if ch.isalpha())


def normalize(text: str) -> str:
    """For duplicate detection: case, spaces and punctuation do not matter."""
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def check(text: str, previous: list[str] | tuple = ()) -> Check:
    """`text` — the anonymised text of the post; `previous` — the author's own texts of the last 24 hours."""
    res = Check()
    body = text or ""
    visible = "".join(body.split())
    links = len(URL_RX.findall(body))
    ads = len(AD_RX.findall(body))
    letters = _letters(visible)
    if len(visible) >= 20 and letters / len(visible) < MIN_LETTER_RATIO:
        res.hard = "gibberish"
    elif RUN_RX.search(body):
        res.hard = "gibberish"
    elif links > MAX_LINKS:
        res.hard = "advertising"
    elif ads >= 2 or (ads and links):
        res.hard = "advertising"
    elif previous and normalize(body) and text_hash(body) in {text_hash(p) for p in previous if p}:
        res.hard = "flood"
    if res.hard:
        return res
    if ads:
        res.soft.append("advertising")
    if links or MESSENGER_RX.search(body):
        res.soft.append("links")
    upper = sum(1 for ch in visible if ch.isalpha() and ch.isupper())
    if letters >= 30 and upper / letters > CAPS_RATIO:
        res.soft.append("caps")
    return res


def ai_text(*parts: str) -> str:
    """The second anonymisation pass right before the AI: every part is scrubbed again, then joined."""
    return "\n".join(scrub_pii(p or "")[0].strip() for p in parts if (p or "").strip())


def snippet(text: str, limit: int = SNIPPET_MAX) -> str:
    """An anonymised one-line fragment for the administrator's alert log."""
    one = " ".join(scrub_pii(text or "")[0].split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def clean_reason(reason: str, limit: int = 200) -> str:
    """The AI's reason is anonymised too before it is stored (a model may quote the text)."""
    return " ".join(scrub_pii(reason or "")[0].split())[:limit]
