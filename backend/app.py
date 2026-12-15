"""Khalen K backend: registration / login / profile + public victories feed.

Zero-trust storage: only a username, a bcrypt hash and usage counters are kept.
No e-mail, phone, IP address or other personal data is written to the database.
Victory posts are scrubbed of IIN / phones / full names on the server as well
(the browser scrubs them first).
"""
import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import math
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager, contextmanager
from html import escape as html_escape

import bcrypt
import jwt
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

import mailer
from messages import LANG, pick_lang, tr
from regions import REGIONS, region_from_record, regions_list

try:
    import maxminddb
except ImportError:          # GeoIP is optional: without it the region is simply not suggested
    maxminddb = None
import photos  # noqa: E402  (Pillow; EXIF wipe for SOS photos)
import telegram_bot  # noqa: E402
import gemini  # noqa: E402

# V2.0: which engine answers /api/lawyer/analyze(-stream). «local» -> engine/appk_local.py (rubert-tiny2 INT8 + APPC rules,
# no network); anything else -> gemini.py. Both return the same contract and pass the same legal_output guards.
AI_ENGINE = os.environ.get("AI_ENGINE", "gemini").strip().lower()


def analyzer():
    if AI_ENGINE == "local":
        from engine import appk_local
        return appk_local
    return gemini
from fastapi.responses import FileResponse  # noqa: E402
from pii import scrub, scrub_basic, scrub_pii
import moderation

# ---- nicknames (the username doubles as the login for password accounts)
NICK_RE = re.compile(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі0-9 ._\-]{3,32}")
NICK_COOLDOWN = dt.timedelta(minutes=5)
NICK_RESERVED = {"root", "support", "moderator", "модератор", "поддержка", "система", "system", "khalenk"}
# Cyrillic letters that look like Latin ones («кhаlеn»), folded before the «khalen» check
_LOOKALIKE = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "к": "k", "һ": "h", "х": "x", "і": "i",
                            "ә": "a", "у": "y"})


def username_key(name: str) -> str:
    """Case-insensitive key for uniqueness/login. SQLite NOCASE folds only ASCII, so Cyrillic and
    Kazakh letters are folded here (NFKC + casefold, spaces collapsed)."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def is_reserved_name(name: str) -> bool:
    """«khalen» in any form (khalen_k, KHALEN, khalen.kz, Khalen K, Хален, кhаlеn…), admin/админ,
    a few service names and the automatic citizen_ prefix are reserved for everyone else."""
    key = username_key(name)
    compact = re.sub(r"[\s._\-]", "", key)
    if key.startswith("citizen_") or compact in NICK_RESERVED:
        return True
    if "khalen" in compact.translate(_LOOKALIKE) or "хален" in compact:
        return True
    return compact.startswith(("admin", "админ", "әкімші"))


def validate_nickname(raw: str) -> str:
    nick = " ".join(unicodedata.normalize("NFC", raw).split())
    if is_reserved_name(nick):            # checked first: «khalen.kz» is «reserved», not «looks like a site»
        raise HTTPException(400, tr("nick_reserved"))
    if not NICK_RE.fullmatch(nick):
        raise HTTPException(400, tr("nick_format"))
    if not re.search(r"[^\W\d_]", nick):
        raise HTTPException(400, tr("nick_letter"))
    if re.search(r"\d{12}", re.sub(r"[ ._\-]", "", nick)) or len(re.sub(r"\D", "", nick)) >= 10:
        raise HTTPException(400, tr("nick_iin"))
    if re.search(r"(?i)[a-z0-9]\.(?:kz|ru|com|net|org|info|io|me|by|ua|uz|kg|su|рф|қаз|edu|gov|biz|app|dev|site|online|xyz)(?![a-z])", nick) \
            or re.search(r"(?i)\b(?:gmail|mail|yandex|inbox|outlook|icloud)\b", nick):
        raise HTTPException(400, tr("nick_email"))
    _, found = scrub(nick)
    if any(found[k] for k in ("iin", "phone", "email", "case", "addr", "dob", "doc")) or (
            found["fio"] and len(nick.split()) >= 2):
        raise HTTPException(400, tr("nick_pii"))
    return nick

DB_PATH = os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
if len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET is missing or too short (need >= 32 chars)")
JWT_ALG = "HS256"
JWT_TTL = dt.timedelta(days=7)
COOKIE_NAME = "khalen_token"
# Set COOKIE_SECURE=1 once the site is served over HTTPS.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
VICTORIES_PER_DAY = 3

USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}")
WEAK_PASSWORDS = {
    "123456", "1234567", "12345678", "123456789", "1234567890", "654321",
    "111111", "000000", "123123", "password", "password1", "qwerty",
    "qwerty123", "qwertyuiop", "abc123", "iloveyou", "admin1", "йцукен",
}
# Used to keep login timing the same whether or not the username exists.
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt())

VICTORY_TAGS = [
    "Акимат", "Управление земельных отношений", "ЖКХ", "Полиция", "Здравоохранение",
    "Образование", "Соцзащита", "Налоговая (КГД)", "Жалоба по АППК", "СМАС",
    "В процессе", "Другое",
]

# Version of the User Agreement + Privacy Policy the user accepted (shown in the UI too).
CONSENT_VERSION = "v2.8-2026"   # v1.1 Google; v1.2 statistics; v1.3 SOS: Paws; v1.4 SOS photos (EXIF wipe); v1.5 rescue photo reports; v1.6 permanent rescue archive; v1.7 no time limit for SOS alerts; v1.8 Telegram bot; v1.9 contact verification, volunteer-only reports; v2.0 paired AI analysis, personal archive, 1 contact = 1 account; v2.1 tap-censor / manual clean-up, Terms §4 user responsibility (Law 94-V); v2.2 volunteer-group status (Law No. 42-VI), contact halen06@mail.ru, Cloudflare WARP; v2.3 sign-up only with a confirmed e-mail / Telegram, admin invitations; v2.4 plain-text e-mails, EXIF/GPS-free SOS photos attached to alert e-mails; v2.5 the tool renamed «ИИ-анализатор отписок» / «Жауаптарды ЖИ-талдағыш» / «AI Response Analyzer»; v2.6 the public «Arnur» section, deterministic APPC analysis + adilet.zan.kz + streaming without template substitutes, the user signs with own EDS and files via eOtinish / Судебный кабинет; v2.7 «Arnur» like / dislike reactions (confirmed contact only, linked to the account, no IP, deleted with the account); v2.8 the private chat «Обратиться к Khalen» (confirmed contact only, IIN / phones scrubbed, no IP, cleared by the user or with the account)

# ---- Google sign-in (OpenID Connect, scope «openid» only — no e-mail, name or photo)
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "")
GOOGLE_SUB_SALT = os.environ.get("GOOGLE_SUB_SALT", "")
GOOGLE_ENABLED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and GOOGLE_REDIRECT_URI
                      and len(GOOGLE_SUB_SALT) >= 32)
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
OAUTH_COOKIE = "khalen_oauth"
OAUTH_COOKIE_PATH = "/api/auth/google"
OAUTH_TTL = 600
NO_PASSWORD = "!"   # password_hash of accounts that only sign in through Google

# ---- administrator: exactly one account, login «khalen» (case-insensitive). Its password is set
# only from the server (/root/set-admin-password.sh), never through the public registration form.
ADMIN_LOGIN = "khalen"

# ---- Zero-PII analytics: daily counters + same-day unique-visitor hashes (kept ≤ 7 days)
ANALYTICS_SALT = os.environ.get("ANALYTICS_SALT", "")

# ---- SOS: Paws
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "").lstrip("@")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")   # X-Telegram-Bot-Api-Secret-Token
# the administrator's own Telegram chat for short anonymous event notices (empty = notices off)
ADMIN_TELEGRAM_CHAT_ID = os.environ.get("ADMIN_TELEGRAM_CHAT_ID", "").strip()
# «Семейный SOS»: two separate random keys (≥ 32 characters) — the sender's (mum's phone) and the receivers'
# (Arnur's phone + PC). Empty / short = the channel is closed (every request 403).
FAMILY_SOS_TOKEN = os.environ.get("FAMILY_SOS_TOKEN", "").strip()
FAMILY_RECEIVER_TOKEN = os.environ.get("FAMILY_RECEIVER_TOKEN", "").strip()
GEOIP_PATH = os.environ.get("GEOIP_PATH", "/opt/khalen-k/data/geoip.mmdb")
# SOS alerts, their photos and rescue reports are kept with NO time limit — removed only by the
# administrator or when the author's account is deleted. The contact is erased once an alert is closed.
SOS_PER_DAY = 5                              # new alerts per account per 24 h (nginx khalen_post still limits the rate)
SOS_REPORTS_PER_DAY = 5                      # rescue photo reports per account per 24 h
SOS_CATEGORIES = ("injured", "lost", "found", "adopt")
VERIFY_TTL = dt.timedelta(hours=48)          # unconfirmed self-subscriptions are deleted after 48 h
INVITE_TTL = dt.timedelta(days=7)            # an administrator's invitation: 7 days (168 h) to press «I'm in»


def _expired_pending_sql(now: dt.datetime) -> tuple[str, tuple]:
    """WHERE fragment: unconfirmed entries whose confirmation link has expired (self 48 h, admin 7 days)."""
    return ("is_verified = 0 AND ((source = 'admin' AND created_at <= ?) OR (source <> 'admin' AND created_at <= ?))",
            (_iso(now - INVITE_TTL), _iso(now - VERIFY_TTL)))
MAIL_LIMIT, MAIL_WINDOW = 3, dt.timedelta(minutes=10)   # ≤ 3 e-mails per address / per IP in 10 min
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}")
CONTACT_RE = re.compile(r"(?:\+?[\d\s\-()]{7,20}|@[A-Za-z0-9_]{4,32}|" + EMAIL_RE.pattern + r")")
METRICS = ("unique_visitors", "page_views", "ai_analyses", "registrations", "victories_posted")
CLIENT_EVENTS = {"page_view": "page_views", "ai_analysis": "ai_analyses"}
UNIQUES_KEEP_DAYS = 7
CONSENT_REQUIRED = ("Необходимо принять Пользовательское соглашение и дать согласие "
                    "в соответствии с Политикой конфиденциальности")
# ---- contact verification (Zero-PII): users keep only HMAC-SHA256(salt, channel:normalised contact)
CONTACT_SALT = os.environ.get("CONTACT_SALT", "") or hashlib.sha256(b"khalen-contact|" + JWT_SECRET.encode()).hexdigest()
CODE_TTL = dt.timedelta(minutes=15)          # e-mail codes and Telegram links live 15 minutes
CODE_TRIES = 5                               # wrong codes allowed per issued code


def contact_hash(channel: str, value) -> str:
    """Irreversible fingerprint of an e-mail (lower-cased, trimmed) or a Telegram chat id. The same
    function runs inside SQLite (contact_hmac) to match accounts against the volunteer registry."""
    v = str(value or "").strip()
    v = v.lower() if channel == "email" else v
    return hmac.new(CONTACT_SALT.encode(), f"{channel}:{v}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    username            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash       TEXT    NOT NULL,
    daily_requests_used INTEGER NOT NULL DEFAULT 0,
    last_reset_date     TEXT    NOT NULL,
    created_at          TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS victories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    before_text TEXT    NOT NULL,
    after_text  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_victories_created ON victories(created_at DESC);
CREATE TABLE IF NOT EXISTS analytics_daily (
    date   TEXT    NOT NULL,
    metric TEXT    NOT NULL,
    count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (date, metric)
);
CREATE TABLE IF NOT EXISTS sos_alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER REFERENCES users(id) ON DELETE CASCADE,
    region       TEXT NOT NULL,
    category     TEXT NOT NULL,
    landmark     TEXT NOT NULL,
    description  TEXT NOT NULL,
    contact_info TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active',
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sos_region ON sos_alerts(region, expires_at);
CREATE TABLE IF NOT EXISTS sos_volunteers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    region            TEXT NOT NULL,
    channel           TEXT NOT NULL CHECK (channel IN ('email', 'telegram')),
    destination       TEXT NOT NULL,
    label             TEXT NOT NULL DEFAULT '',
    source            TEXT NOT NULL DEFAULT 'self',
    is_verified       INTEGER NOT NULL DEFAULT 0,
    verify_token      TEXT,
    unsubscribe_token TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    UNIQUE (channel, destination, region)
);
-- the administrator's log of unsubscribed / removed volunteers and shelters: NEVER the e-mail or the
-- Telegram id — only the administrator's label or a masked mark (al***@mail.ru / «Telegram subscriber»)
CREATE TABLE IF NOT EXISTS sos_unsubscribed (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    region          TEXT NOT NULL,
    channel         TEXT NOT NULL,
    source          TEXT NOT NULL,
    label           TEXT NOT NULL DEFAULT '',
    masked          TEXT NOT NULL DEFAULT '',
    reason          TEXT NOT NULL,                  -- link | bot_stop (declined) | bot_blocked | expired
    unsubscribed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contact_codes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    channel      TEXT NOT NULL CHECK (channel IN ('email', 'telegram')),
    contact_hash TEXT,                -- HMAC of the e-mail being verified (never the address itself)
    secret_hash  TEXT NOT NULL,       -- HMAC of the 6-digit code / of the one-time Telegram token
    attempts     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contact_codes ON contact_codes(user_id, channel);
CREATE TABLE IF NOT EXISTS pending_registrations (   -- sign-ups waiting for an e-mail code / the bot: 15 min, hashes only
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    reg_hash      TEXT NOT NULL UNIQUE,       -- HMAC of the browser's one-time registration token
    username      TEXT NOT NULL,
    username_lc   TEXT NOT NULL,
    password_hash TEXT NOT NULL,              -- bcrypt, as in users
    channel       TEXT NOT NULL CHECK (channel IN ('email', 'telegram')),
    contact_hash  TEXT,                       -- HMAC of the e-mail / of the Telegram chat — never the contact
    secret_hash   TEXT NOT NULL,              -- HMAC of the 6-digit code / of the one-time bot link
    confirmed     INTEGER NOT NULL DEFAULT 0, -- Telegram: 1 = the bot confirmed the chat, -1 = chat already taken
    attempts      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pending_reg_user ON pending_registrations(username_lc);
CREATE TABLE IF NOT EXISTS user_legal_docs (     -- personal archive: ONLY anonymised legal texts
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id               INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title                 TEXT NOT NULL,
    authority             TEXT NOT NULL DEFAULT '',
    target_type           TEXT NOT NULL DEFAULT 'complaint',
    sanitized_application TEXT NOT NULL DEFAULT '',
    sanitized_response    TEXT NOT NULL,
    generated_output      TEXT NOT NULL DEFAULT '',
    created_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_legal_docs_user ON user_legal_docs(user_id, created_at);
CREATE TABLE IF NOT EXISTS mail_events (
    key_hash   TEXT NOT NULL,       -- HMAC of an e-mail address or IP: the raw value is never stored
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mail_events ON mail_events(key_hash, created_at);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- «Arnur»: the author's manifestos and monologues. The author is always «khalen» (fixed in the API):
-- no user id, no IP, no personal data — the texts pass the basic IIN / phone sanitizer before they are stored
CREATE TABLE IF NOT EXISTS arnur_posts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lang       TEXT    NOT NULL DEFAULT 'all' CHECK (lang IN ('all', 'kk', 'ru', 'en')),
    title      TEXT    NOT NULL DEFAULT '',
    body       TEXT    NOT NULL,
    is_pinned  INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_arnur_order ON arnur_posts(is_pinned DESC, created_at DESC);
-- «Arnur» reactions (like / dislike, NO comments): only the post id, the account id and the sign of the vote.
-- No IP, no contact, no text. Removed with the post or with the account (ON DELETE CASCADE).
CREATE TABLE IF NOT EXISTS arnur_votes (
    post_id    INTEGER NOT NULL REFERENCES arnur_posts(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    vote       INTEGER NOT NULL CHECK (vote IN (1, -1)),
    updated_at TEXT    NOT NULL,
    PRIMARY KEY (post_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_arnur_votes_user ON arnur_votes(user_id);
-- «Обратиться к Khalen»: a private chat between a user with a confirmed contact and the administrator.
-- Only the account id, the side (user / admin), the scrubbed text, a read flag and a time.
-- No IP, no e-mail, no phone. Removed by the user, by the admin or with the account (ON DELETE CASCADE).
CREATE TABLE IF NOT EXISTS support_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    sender_role TEXT    NOT NULL CHECK (sender_role IN ('user', 'admin')),
    body        TEXT    NOT NULL,
    is_read     INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at  TEXT    NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_support_user ON support_messages(user_id, created_at);
-- send times of the last user messages (rate limit 5 per 10 minutes) kept apart so that clearing the
-- dialog does not reset the limit. Account id + time only, pruned on every send, cascade with the account.
CREATE TABLE IF NOT EXISTS support_rate (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_support_rate_user ON support_rate(user_id, created_at);
-- administrator notifications: ONLY the event type and its time (no account, no text), kept 2 days.
-- The SSE stream /api/admin/events reads it, so every uvicorn worker sees the events of the others.
CREATE TABLE IF NOT EXISTS admin_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT    NOT NULL CHECK (event_type IN ('support_message', 'new_user', 'ai_run', 'test', 'spam_alert')),
    created_at TEXT    NOT NULL
);
-- «Семейный SOS»: a private emergency channel, isolated from the public site. ONLY the signal id, a short
-- note (≤ 300 characters, IIN / phones scrubbed), the read flag and the time — no IP, name, phone or GPS.
-- Rows are kept permanently (the 30-day auto-delete was removed in v57), history via /api/family-sos/history.
CREATE TABLE IF NOT EXISTS family_sos_alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    note       TEXT,
    is_read    INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_family_sos_created ON family_sos_alerts(created_at);
CREATE TABLE IF NOT EXISTS analytics_uniques (
    date         TEXT NOT NULL,
    visitor_hash TEXT NOT NULL,     -- HMAC-SHA256(date|IP|User-Agent, ANALYTICS_SALT), the IP is never stored
    PRIMARY KEY (date, visitor_hash)
);
-- AI anti-spam alerts of «SOS: Paws» and the «Victory feed» (kept 90 days): the module, the account number, the
-- source (ai / heuristic / recheck), the category, the reason and an anonymised fragment — no IP, no contact
CREATE TABLE IF NOT EXISTS spam_alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    module     TEXT NOT NULL CHECK (module IN ('sos', 'victories')),
    user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    source     TEXT NOT NULL CHECK (source IN ('ai', 'heuristic', 'recheck')),
    category   TEXT NOT NULL,
    reason     TEXT,
    snippet    TEXT,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spam_alerts_created ON spam_alerts(created_at);
-- the administrator's account actions: the account number, the action, the anonymised reason and the time — no IP
CREATE TABLE IF NOT EXISTS admin_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    action     TEXT NOT NULL CHECK (action IN ('ban', 'unban')),
    user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reason     TEXT,                    -- ban only, after scrub_pii (IIN / phones / e-mail / names removed)
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_actions_user ON admin_actions(user_id);
DROP TABLE IF EXISTS password_resets;           -- v1 (6-digit codes): only temporary rows of <= 15 minutes
CREATE TABLE IF NOT EXISTS password_reset_links (   -- password recovery v2: a one-time link, 15 min, hashes only
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash  TEXT NOT NULL UNIQUE,               -- HMAC-SHA256(CONTACT_SALT, "reset-link:" + token), never the token
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    channel     TEXT NOT NULL CHECK (channel IN ('email', 'telegram')),
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_reset_cooldowns (   -- 15-minute resend cooldown, no contact
    key_hash    TEXT PRIMARY KEY,               -- HMAC of the contact hash / of the account id, never the contact
    until       TEXT NOT NULL
);
"""

# Columns added after the first release (ALTER TABLE keeps existing rows).
VICTORY_MIGRATIONS = {
    "title": "ALTER TABLE victories ADD COLUMN title TEXT NOT NULL DEFAULT ''",
    "tags": "ALTER TABLE victories ADD COLUMN tags TEXT NOT NULL DEFAULT ''",
    "is_demo": "ALTER TABLE victories ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0",
    # AI anti-spam: ok (in the feed) | pending (premoderation: the AI was unavailable) | rejected (deleted after 30 days)
    "moderation": "ALTER TABLE victories ADD COLUMN moderation TEXT NOT NULL DEFAULT 'ok'",
}

# Illustrative starter cases. They are flagged is_demo=1 and shown as "Пример" in the UI.
SEED_VICTORIES = [
    {
        "days_ago": 41,
        "title": "Освещение во дворе вместо «при наличии финансирования»",
        "tags": ["Акимат", "Жалоба по АППК"],
        "before": "«Ваше обращение рассмотрено. Вопрос установки уличного освещения во дворе "
                  "будет рассмотрен при выделении бюджетных средств». Ни срока, ни ссылки на "
                  "нормы права, ни порядка обжалования в ответе нет.",
        "after": "Подана жалоба в вышестоящий орган: ответ не мотивирован и не разрешает вопрос "
                 "по существу, не разъяснён порядок обжалования. Жалоба удовлетворена, ответ "
                 "отменён, работы включены в план благоустройства текущего года — освещение "
                 "установлено.",
    },
    {
        "days_ago": 23,
        "title": "Отказ в земельном участке без оснований отменён",
        "tags": ["Управление земельных отношений", "Жалоба по АППК"],
        "before": "«В предоставлении земельного участка отказано в связи с отсутствием "
                  "возможности». Конкретное основание отказа и норма закона не указаны, "
                  "заявителя до принятия решения не заслушали.",
        "after": "Жалоба по АППК РК: отказ принят без правового обоснования, позиция заявителя "
                 "не выслушана до неблагоприятного решения. Вышестоящий орган отменил отказ и "
                 "направил заявление на повторное рассмотрение; участок предоставлен.",
    },
    {
        "days_ago": 2,
        "title": "Подготовка к СМАС: заседание 8 декабря",
        "tags": ["ЖКХ", "СМАС", "В процессе"],
        "before": "«По вопросу недогрева квартир разъясняем, что параметры теплоснабжения "
                  "соответствуют нормативам». Замеры температуры не проводились, акты не "
                  "приложены; жалоба в вышестоящий орган оставлена без удовлетворения.",
        "after": "Подан административный иск в СМАС о признании бездействия незаконным и "
                 "понуждении провести замеры. Иск принят к производству, суд истребовал у "
                 "ответчика материалы. Заседание назначено на 8 декабря — идёт подготовка "
                 "позиции и доказательств (акты замеров жильцов, фотофиксация).",
    },
]


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts: dt.datetime) -> str:
    return ts.isoformat(timespec="seconds")


def _today() -> str:
    return _utcnow().date().isoformat()


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("contact_hmac", 2, contact_hash, deterministic=True)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


SOS_MIGRATIONS = {
    # AI anti-spam: pending (the background check is running / premoderation) | ok | unchecked (published while the
    # AI was unavailable, re-checked later) | hidden (spam: off the feeds, the administrator decides)
    "moderation": "ALTER TABLE sos_alerts ADD COLUMN moderation TEXT NOT NULL DEFAULT 'ok'",
    "photos_json": "ALTER TABLE sos_alerts ADD COLUMN photos_json TEXT NOT NULL DEFAULT '[]'",
    # «rescue photo report»: an alert is closed only with 1–2 photos of the result and a short text
    "report_text": "ALTER TABLE sos_alerts ADD COLUMN report_text TEXT NOT NULL DEFAULT ''",
    "report_photos_json": "ALTER TABLE sos_alerts ADD COLUMN report_photos_json TEXT NOT NULL DEFAULT '[]'",
    "resolved_at": "ALTER TABLE sos_alerts ADD COLUMN resolved_at TEXT",
    "report_user_id": "ALTER TABLE sos_alerts ADD COLUMN report_user_id INTEGER",
}

VOLUNTEER_MIGRATIONS = {
    "lang": "ALTER TABLE sos_volunteers ADD COLUMN lang TEXT NOT NULL DEFAULT ''",   # Telegram bot language
}

USER_MIGRATIONS = {
    "consent_version": "ALTER TABLE users ADD COLUMN consent_version TEXT",
    "consent_given_at": "ALTER TABLE users ADD COLUMN consent_given_at TEXT",
    # HMAC-SHA256(Google «sub», GOOGLE_SUB_SALT) — the only trace of a Google account we keep
    "google_sub_hash": "ALTER TABLE users ADD COLUMN google_sub_hash TEXT",
    "username_lc": "ALTER TABLE users ADD COLUMN username_lc TEXT",          # username_key(username)
    "username_changed_at": "ALTER TABLE users ADD COLUMN username_changed_at TEXT",
    "is_admin": "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0",
    # confirmed e-mail / Telegram: only the channel and an irreversible HMAC — never the contact itself
    "contact_verified": "ALTER TABLE users ADD COLUMN contact_verified INTEGER NOT NULL DEFAULT 0",
    "verified_channel": "ALTER TABLE users ADD COLUMN verified_channel TEXT",
    "verified_hash": "ALTER TABLE users ADD COLUMN verified_hash TEXT",
    # bumped by a password reset: every session token issued before carries an older «ep» and stops working
    "session_epoch": "ALTER TABLE users ADD COLUMN session_epoch INTEGER NOT NULL DEFAULT 0",
    # blocking by the administrator: the account and its data stay, sign-in / recovery / functions are closed
    "is_banned": "ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0",
    "ban_reason": "ALTER TABLE users ADD COLUMN ban_reason TEXT",
    "banned_at": "ALTER TABLE users ADD COLUMN banned_at TEXT",
}


ADMIN_EVENTS_V2 = (
    "CREATE TABLE admin_events_v2 (id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL "
    "CHECK (event_type IN ('support_message', 'new_user', 'ai_run', 'test', 'spam_alert')), created_at TEXT NOT NULL)")


def _migrate_admin_events(conn: sqlite3.Connection) -> None:
    """v54: the «test» event type (one-click check from ME); v78: «spam_alert» (AI anti-spam). SQLite cannot change a
    CHECK in place, so the table (event type + time only) is rebuilt in the same transaction, rows and ids kept."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'admin_events'").fetchone()
    if row is None or "'spam_alert'" in row["sql"]:
        return
    conn.execute(ADMIN_EVENTS_V2)
    conn.execute("INSERT INTO admin_events_v2 (id, event_type, created_at) SELECT id, event_type, created_at FROM admin_events")
    conn.execute("DROP TABLE admin_events")
    conn.execute("ALTER TABLE admin_events_v2 RENAME TO admin_events")


# «Семейный SOS» v2: Arnur's short answer to a signal (shown on mum's phone); existing rows keep NULL
FAMILY_MIGRATIONS = {
    "reply": "ALTER TABLE family_sos_alerts ADD COLUMN reply TEXT",
}


def _migrate(conn: sqlite3.Connection) -> None:
    _migrate_admin_events(conn)
    for table, migrations in (("users", USER_MIGRATIONS), ("victories", VICTORY_MIGRATIONS),
                              ("sos_alerts", SOS_MIGRATIONS), ("sos_volunteers", VOLUNTEER_MIGRATIONS),
                              ("family_sos_alerts", FAMILY_MIGRATIONS)):
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, sql in migrations.items():
            if col not in cols:
                conn.execute(sql)
    for r in conn.execute("SELECT id, username FROM users WHERE username_lc IS NULL").fetchall():
        conn.execute("UPDATE users SET username_lc = ? WHERE id = ?", (username_key(r["username"]), r["id"]))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lc ON users(username_lc)")
    wipe_closed_contacts(conn)                       # rows closed before contacts were wiped on closing
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('sleep_mode', '0')")
    # «under revision» switches (ME): ON by default — only the administrator uses these modules until switched off
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('smas_disabled', '1')")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('sos_disabled', '1')")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('victories_submit_disabled', '1')")
    # admin rights belong to the «khalen» login only — anything else is demoted on every start
    conn.execute("UPDATE users SET is_admin = CASE WHEN username_lc = ? THEN 1 ELSE 0 END", (ADMIN_LOGIN,))
    conn.execute("UPDATE users SET contact_verified = 1 WHERE username_lc = ?", (ADMIN_LOGIN,))   # khalen: verified
    # one confirmed e-mail / Telegram = one account (the HMAC is computed from the normalised contact).
    # Contacts confirmed on several accounts before this rule: the OLDEST account keeps it, the others
    # lose only the confirmation (they can confirm another contact) — otherwise the index cannot exist.
    dup = conn.execute("UPDATE users SET contact_verified = 0, verified_channel = NULL, verified_hash = NULL "
                       "WHERE verified_hash IS NOT NULL AND username_lc != ? AND id NOT IN "
                       "(SELECT MIN(id) FROM users WHERE verified_hash IS NOT NULL GROUP BY verified_hash)",
                       (ADMIN_LOGIN,)).rowcount
    if dup:
        print("migrate: duplicate confirmed contacts reset on", dup, "account(s)", flush=True)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_verified_hash ON users(verified_hash) "
                 "WHERE verified_hash IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google ON users(google_sub_hash) "
                 "WHERE google_sub_hash IS NOT NULL")
    if conn.execute("SELECT COUNT(*) FROM victories WHERE is_demo = 1").fetchone()[0] == 0:
        now = _utcnow()
        for case in SEED_VICTORIES:
            conn.execute(
                "INSERT INTO victories (user_id, title, tags, before_text, after_text, "
                "created_at, is_demo) VALUES (NULL, ?, ?, ?, ?, ?, 1)",
                (case["title"], ",".join(case["tags"]), case["before"], case["after"],
                 _iso(now - dt.timedelta(days=case["days_ago"]))))


def _init_db() -> None:
    """Create/migrate/seed under an exclusive write lock: several uvicorn workers
    start at the same time and must not run the migration concurrently."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in filter(None, (s.strip() for s in SCHEMA.split(";"))):
                conn.execute(stmt)
            _migrate(conn)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


async def _warm_local_engine() -> None:
    try:
        from engine import appk_local
        await asyncio.to_thread(appk_local.warm)
    except Exception as e:  # noqa: BLE001 — the engine loads again lazily on the first request
        print("engine: warm-up failed", type(e).__name__, flush=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _init_db()
    task = asyncio.create_task(_cleanup_loop())
    mod_task = asyncio.create_task(_moderation_loop())
    if AI_ENGINE == "local":                    # load pymorphy3 + rubert-tiny2 now: the first analysis should not wait
        asyncio.create_task(_warm_local_engine())
    yield
    task.cancel()
    mod_task.cancel()


app = FastAPI(title="Khalen K", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)

# Hidden page /local-ai: proxy to the home GPU node k-ai-local (token stays on the server)
import local_node  # noqa: E402
app.include_router(local_node.router)

# SEO add-on (isolated, read-only DB): /sitemap.xml and pre-rendered /arnur, /victories, /sos/report pages
from seo import seo_router  # noqa: E402
app.include_router(seo_router)

# /pilot-agent test bench: offline APPK assistant (no LLM), encrypted dialogue state in pilot_sessions
from pilot_router import router as pilot_router  # noqa: E402
app.include_router(pilot_router)


# ---------------------------------------------------------------- sleep mode (maintenance switch)
# While it is on, every API call answers 503 except for the administrator's session. These stay
# reachable so the page can show the stub and khalen can sign in from any device:
SLEEP_OPEN_PATHS = {"/api/health", "/api/status", "/api/appk/version.json", "/api/login", "/api/logout", "/api/me",
                    "/api/sos/unsubscribe",      # unsubscribing must always work
                    "/api/telegram/webhook",     # …including /stop in the Telegram bot
                    # «SOS: Paws» works 24/7 — whatever SOS needs stays open while the rest of the site sleeps:
                    "/api/sos", "/api/geo/detect", "/api/register", "/api/register/confirm", "/api/register/status",
                    "/api/consent",
                    "/api/password/reset/email", "/api/password/reset/check", "/api/password/reset/confirm",
                    "/api/auth/providers", "/api/auth/google", "/api/auth/google/callback"}
SLEEP_OPEN_PREFIXES = ("/api/sos/", "/api/me/verify/",    # every SOS endpoint + contact verification
                       "/api/family-sos")                  # the private family emergency channel: always on


def sleep_enabled() -> bool:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'sleep_mode'").fetchone()
    return bool(row and row["value"] == "1")


def set_sleep(enabled: bool) -> None:
    with db() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES ('sleep_mode', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if enabled else "0",))


def smas_disabled() -> bool:
    """Administrative claims to the SMAS court are «under revision»: generated for the administrator only.
    DEFAULT = disabled (no row in settings -> True); the switch in the admin panel ME stores '0' / '1'."""
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'smas_disabled'").fetchone()
    return row is None or row["value"] != "0"


def set_smas_disabled(disabled: bool) -> None:
    with db() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES ('smas_disabled', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if disabled else "0",))


def sos_disabled() -> bool:
    """«SOS: Paws» is «under revision»: new alerts, photo reports and new subscriptions (site and Telegram bot)
    are for the administrator only; the feeds stay readable and unsubscribing always works.
    DEFAULT = disabled (no row in settings -> True); the switch in the admin panel ME stores '0' / '1'."""
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'sos_disabled'").fetchone()
    return row is None or row["value"] != "0"


def set_sos_disabled(disabled: bool) -> None:
    with db() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES ('sos_disabled', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if disabled else "0",))


def victories_submit_disabled() -> bool:
    """«Victory feed»: taking new stories from users is closed (moderation / under revision); the feed itself stays
    open for reading and the administrator can still publish. DEFAULT = closed (no row -> True); ME stores '0' / '1'."""
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'victories_submit_disabled'").fetchone()
    return row is None or row["value"] != "0"


def set_victories_submit_disabled(disabled: bool) -> None:
    with db() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES ('victories_submit_disabled', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if disabled else "0",))


def sos_guard(user) -> None:
    """403 «sos_disabled» for everyone except the administrator while «SOS: Paws» is under revision."""
    if not is_admin_row(user) and sos_disabled():
        raise CodedError(403, "sos_disabled", tr("sos_disabled"))


# while «SOS: Paws» is under revision, these leave the sleep-mode allow-list (they are open during sleep only so
# that SOS can work 24/7); unsubscribing and the Telegram webhook (/stop) stay open in any case
SOS_SLEEP_PATHS = {"/api/sos", "/api/geo/detect", "/api/register", "/api/register/confirm", "/api/register/status",
                   "/api/consent"}
SOS_SLEEP_PREFIXES = ("/api/sos/", "/api/me/verify/")
ALWAYS_OPEN_PATHS = {"/api/sos/unsubscribe", "/api/telegram/webhook"}


def _sleep_gate(request: Request) -> bool:
    """True if this request must be refused because the platform sleeps."""
    path = request.url.path
    if not path.startswith("/api/") or path in ALWAYS_OPEN_PATHS or not sleep_enabled():
        return False
    if path in SLEEP_OPEN_PATHS or path.startswith(SLEEP_OPEN_PREFIXES):
        sos_only = path in SOS_SLEEP_PATHS or path.startswith(SOS_SLEEP_PREFIXES)
        if not (sos_only and sos_disabled()):
            return False
    return not is_admin_row(optional_user(request))


@app.middleware("http")
async def sleep_mode_gate(request: Request, call_next):
    if await run_in_threadpool(_sleep_gate, request):
        return JSONResponse({"detail": tr("sleep_mode"), "sleep": True}, status_code=503,
                            headers={"Retry-After": "600"})
    return await call_next(request)


# ---------------------------------------------------------------- CSRF (defence in depth on top of SameSite=Lax)
# Every state-changing API call must come from the site itself. Browsers always send Origin on a
# cross-site POST / PUT / PATCH / DELETE and Sec-Fetch-Site on any request: a foreign origin or
# «cross-site» is refused. Server-to-server callers (the Telegram webhook — authenticated by its own
# secret header) send neither and are not affected.
SITE_ORIGINS = {o.strip().rstrip("/") for o in os.environ.get(
    "SITE_ORIGINS", "https://khalen-k.com,https://www.khalen-k.com").split(",") if o.strip()}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_EXEMPT = {"/api/telegram/webhook"}


def csrf_refused(request: Request) -> bool:
    if request.method not in UNSAFE_METHODS or not request.url.path.startswith("/api/"):
        return False
    if request.url.path in CSRF_EXEMPT:
        return False
    origin = (request.headers.get("origin") or "").rstrip("/")
    if origin and origin not in SITE_ORIGINS:
        return True
    return request.headers.get("sec-fetch-site", "").lower() == "cross-site"


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    if csrf_refused(request):
        return JSONResponse({"detail": tr("csrf"), "code": "csrf"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def unhandled_errors(request: Request, call_next):
    """Catches what no handler caught — answered here and NOT re-raised, so the server never prints a
    full traceback (Starlette's own 500 handler re-raises for the server to log it)."""
    try:
        return await call_next(request)
    except Exception as exc:  # noqa: BLE001
        return server_error_response(request, exc)


# registered last = runs first, so the sleep message above is already in the right language
@app.middleware("http")
async def request_language(request: Request, call_next):
    """Error messages follow the interface language (X-Lang: kk|ru|en, else Accept-Language)."""
    token = LANG.set(pick_lang(request.headers.get("x-lang"), request.headers.get("accept-language")))
    try:
        return await call_next(request)
    finally:
        LANG.reset(token)


# ---------------------------------------------------------------- models
class Credentials(BaseModel):
    username: str = Field(max_length=254)                # /login: the username OR the confirmed e-mail
    password: str = Field(max_length=256)
    consent: bool = False  # required for /register, ignored by /login
    channel: str = Field(default="", max_length=10)     # /register: "email" | "telegram" (confirmation is mandatory)
    email: str = Field(default="", max_length=254)      # /register with channel=email — hashed, never stored


class RegTokenIn(BaseModel):
    reg_token: str = Field(max_length=64)
    code: str = Field(default="", max_length=12)


class NicknameIn(BaseModel):
    username: str = Field(max_length=100)


class ConsentIn(BaseModel):
    consent: bool = False


class VictoryIn(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    before: str = Field(min_length=10, max_length=2000)
    after: str = Field(min_length=10, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=4)
    consent: bool = False


# ---------------------------------------------------------------- auth helpers
def _validate(creds: Credentials) -> tuple[str, str]:
    username = creds.username.strip()
    password = creds.password
    if not USERNAME_RE.fullmatch(username):
        raise HTTPException(400, tr("login_format"))
    if is_reserved_name(username):
        raise HTTPException(400, tr("nick_reserved"))
    _check_password(password, username)
    return username, password


def _check_password(password: str, username: str = "") -> None:
    """The password rules of sign-up and of password recovery (≥ 6 characters, ≤ 72 bytes, not trivial)."""
    if len(password) < 6:
        raise HTTPException(400, tr("pw_short"))
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(400, tr("pw_long"))
    if (password.lower() in WEAK_PASSWORDS or len(set(password)) < 3
            or (username and password.lower() == username.lower())):
        raise HTTPException(400, tr("pw_weak"))


def _issue_token(response: Response, user_id: int) -> str:
    now = _utcnow()
    with db() as conn:              # «ep»: a password reset bumps it, so every older token stops working
        r = conn.execute("SELECT session_epoch FROM users WHERE id = ?", (user_id,)).fetchone()
    ep = int(r["session_epoch"] or 0) if r is not None else 0
    token = jwt.encode({"sub": str(user_id), "iat": now, "exp": now + JWT_TTL, "ep": ep},
                       JWT_SECRET, algorithm=JWT_ALG)
    response.set_cookie(COOKIE_NAME, token, max_age=int(JWT_TTL.total_seconds()),
                        httponly=True, samesite="lax", secure=COOKIE_SECURE, path="/")
    return token


def is_admin_row(row) -> bool:
    return bool(row is not None and row["is_admin"] == 1 and row["username_lc"] == ADMIN_LOGIN)


def is_protected_account(row) -> bool:
    """The administrator account may not be deleted — by its login OR by the admin flag (either one is enough)."""
    return bool(row is not None and (str(row["username_lc"] or "").strip().lower() == ADMIN_LOGIN or row["is_admin"] == 1))


def is_banned_row(row) -> bool:
    return bool(row is not None and int(row["is_banned"] or 0) == 1)


def _ban_date(iso: str | None) -> str:
    """DD.MM.YYYY (UTC) — the format of official documents in Kazakhstan."""
    try:
        return dt.datetime.fromisoformat(iso).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return "—"


def banned_error(row) -> "CodedError":
    """403 account_banned: the administrator's (already anonymised) reason and the date, framed in the UI language."""
    return CodedError(403, "account_banned", tr("account_banned", reason=row["ban_reason"] or "—", date=_ban_date(row["banned_at"])))


def bump(conn: sqlite3.Connection, metric: str, n: int = 1, day: str | None = None) -> None:
    conn.execute("INSERT INTO analytics_daily (date, metric, count) VALUES (?, ?, ?) "
                 "ON CONFLICT(date, metric) DO UPDATE SET count = count + excluded.count",
                 (day or _today(), metric, n))


# ---- administrator notifications (Zero-PII: the event TYPE only — no account, no text, no IP)
ADMIN_EVENT_TYPES = ("support_message", "new_user", "ai_run", "test", "spam_alert")
ADMIN_EVENT_TEXT = {
    "support_message": "💬 Khalen K: новое сообщение в чате",
    "new_user": "👤 Khalen K: новый пользователь",
    "ai_run": "⚖️ Khalen K: запуск ИИ-анализатора",
    "test": "🔔 Khalen K: тестовое уведомление",
    "spam_alert": "🛡️ Khalen K: попытка флуда — см. «Антиспам» в ME",
}
ADMIN_EVENTS_KEEP = dt.timedelta(days=2)


def _admin_telegram(text: str) -> None:
    """Runs in its own daemon thread: the request that caused the event never waits for Telegram."""
    try:
        status, _ = asyncio.run(telegram_bot.send(TELEGRAM_BOT_TOKEN, ADMIN_TELEGRAM_CHAT_ID, text))
        if status != 200:
            print("admin-notify: telegram status", status, flush=True)
    except Exception as e:                       # noqa: BLE001 — a notice must never break the event itself
        print("admin-notify: telegram failed", type(e).__name__, flush=True)


def notify_admin_event(event_type: str, conn: sqlite3.Connection | None = None) -> None:
    """Called exactly when an event happens. Stores {type, time} for the SSE stream /api/admin/events
    (in the caller's transaction when `conn` is given) and, if ADMIN_TELEGRAM_CHAT_ID is set, sends the
    short anonymous notice to the administrator's Telegram in the background. Never raises."""
    if event_type not in ADMIN_EVENT_TYPES:
        return
    now = _utcnow()
    try:
        def store(c: sqlite3.Connection) -> None:
            c.execute("INSERT INTO admin_events (event_type, created_at) VALUES (?, ?)", (event_type, _iso(now)))
            c.execute("DELETE FROM admin_events WHERE created_at < ?", (_iso(now - ADMIN_EVENTS_KEEP),))
        if conn is not None:
            store(conn)
        else:
            with db() as c:
                store(c)
    except sqlite3.Error as e:
        print("admin-notify: store failed", type(e).__name__, flush=True)
    if ADMIN_TELEGRAM_CHAT_ID and TELEGRAM_BOT_TOKEN:
        threading.Thread(target=_admin_telegram, args=(ADMIN_EVENT_TEXT[event_type],), daemon=True).start()


def optional_user(request: Request):
    try:
        return current_user(request)
    except HTTPException:
        return None


def current_user(request: Request) -> sqlite3.Row:
    token = request.cookies.get(COOKIE_NAME)
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    if not token:
        raise HTTPException(401, tr("auth_required"))
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG],
                             options={"require": ["exp", "sub"]})
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, tr("session_invalid"))
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(401, tr("user_not_found"))
        if int(payload.get("ep", 0) or 0) != int(row["session_epoch"] or 0):   # issued before a password reset / a ban
            raise HTTPException(401, tr("session_invalid"))
        if is_banned_row(row):                   # defence in depth: a ban already ended every session (epoch + 1)
            raise banned_error(row)
        today = _today()
        if row["last_reset_date"] != today:
            conn.execute("UPDATE users SET daily_requests_used = 0, last_reset_date = ? "
                         "WHERE id = ?", (today, user_id))
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row


# ---------------------------------------------------------------- access gates
class CodedError(HTTPException):
    """403 with a machine-readable `code` next to the translated `detail` (the page reacts to it)."""

    def __init__(self, status: int, code: str, detail: str):
        super().__init__(status, detail)
        self.code = code


@app.exception_handler(CodedError)
async def _coded_error(_request: Request, exc: CodedError):
    return JSONResponse({"detail": exc.detail, "code": exc.code}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, _exc: RequestValidationError):
    """No echo of the submitted input, field names or parser internals — one translated message."""
    return JSONResponse({"detail": tr("bad_request"), "code": "validation_error"}, status_code=422)


def server_error_response(request: Request, exc: Exception) -> JSONResponse:
    """Generic 500: the client never sees a traceback, a file path or an exception message.
    The journal gets the exception type and the innermost code location only — no message (it could
    carry user data), no request body, no full traceback."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f"{os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb else "?"
    print("error:", type(exc).__name__, "at", where, request.method, request.url.path, flush=True)
    return JSONResponse({"detail": tr("server_error"), "code": "server_error"}, status_code=500)


def consent_ok(row) -> bool:
    return is_admin_row(row) or row["consent_version"] == CONSENT_VERSION


def contact_ok(row) -> bool:
    return is_admin_row(row) or bool(row["contact_verified"] and row["verified_hash"])


def active_user(user: sqlite3.Row = Depends(current_user)) -> sqlite3.Row:
    """Compliance gate: no functional access until the current Terms + Privacy Policy are accepted."""
    if not consent_ok(user):
        raise CodedError(403, "consent_required", tr("consent_gate"))
    return user


def lawyer_user(user: sqlite3.Row = Depends(active_user)) -> sqlite3.Row:
    """AI Response Analyzer: signed in + current consent + a confirmed e-mail or Telegram."""
    if not contact_ok(user):
        raise CodedError(403, "verification_required", tr("verify_needed"))
    return user


def is_closer(user) -> bool:
    """May close SOS alerts with a rescue photo report: the administrator, or a signed-in user with
    current consent whose confirmed contact (HMAC) matches a CONFIRMED entry of the volunteer /
    shelter registry. Unsubscribing removes the entry — and with it this right."""
    if user is None:
        return False
    if is_admin_row(user):
        return True
    if not consent_ok(user) or not contact_ok(user):
        return False
    # a confirmed self-subscription, or ANY entry the administrator added (an invited shelter that has
    # not pressed «I'm in» yet still gets the right once it proves the address by registering)
    with db() as conn:
        return conn.execute("SELECT 1 FROM sos_volunteers WHERE (is_verified = 1 OR source = 'admin') AND "
                            "contact_hmac(channel, destination) = ? LIMIT 1", (user["verified_hash"],)).fetchone() is not None


def _profile(row: sqlite3.Row) -> dict:
    return {
        "contact_verified": contact_ok(row),
        "verified_channel": "admin" if is_admin_row(row) and not row["verified_channel"] else row["verified_channel"],
        "can_close_reports": is_closer(row),
        "lawyer_allowed": consent_ok(row) and contact_ok(row),
        "id": row["id"],
        "username": row["username"],
        "daily_requests_used": row["daily_requests_used"],
        "last_reset_date": row["last_reset_date"],
        "created_at": row["created_at"],
        "consent_version": row["consent_version"],
        "consent_given_at": row["consent_given_at"],
        "consent_current": consent_ok(row),
        "consent_required_version": CONSENT_VERSION,
        "auth_method": "google" if row["google_sub_hash"] else "password",
        "is_admin": is_admin_row(row),
        "delete_protected": is_protected_account(row),     # the profile hides «Delete account» for it
        "username_next_change_at": (
            _iso(dt.datetime.fromisoformat(row["username_changed_at"]) + NICK_COOLDOWN)
            if row["username_changed_at"] else None),
    }


# ---------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    with db() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return {"status": "ok", "db": "ok", "users": users}


# ---------------------------------------------------------------- registration with a confirmed contact
# A username/password account exists only once an e-mail (6-digit code) or a Telegram chat (one-time bot
# link) has been confirmed — no empty / bot accounts. Until then the sign-up waits in
# pending_registrations for 15 minutes: username, bcrypt hash and HMAC hashes only, never the contact.
# «1 contact = 1 account» is checked against USERS ONLY: the same address in the SOS mailing registry
# (sos_volunteers — also one added by the administrator) never blocks a sign-up; the matching hash then
# gives the new account the right to close alerts with a photo report.
def _reg_hash(reg_token: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"reg:{reg_token}".encode(), hashlib.sha256).hexdigest()


def _reg_code_hash(reg_token: str, code: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"reg-code:{reg_token}:{code}".encode(), hashlib.sha256).hexdigest()


def _reg_link_hash(link_token: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"reg-link:{link_token}".encode(), hashlib.sha256).hexdigest()


def create_account(conn: sqlite3.Connection, username: str, pw_hash: str, channel: str | None = None,
                   chash: str | None = None) -> int:
    """INSERT the user — with the confirmed contact (HMAC only) when given. Raises sqlite3.IntegrityError
    if the nickname or the contact hash was taken meanwhile (UNIQUE indexes are the backstop)."""
    now = _utcnow()
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, daily_requests_used, last_reset_date, created_at, "
        "consent_version, consent_given_at, username_lc, contact_verified, verified_channel, verified_hash) "
        "VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)",
        (username, pw_hash, now.date().isoformat(), _iso(now), CONSENT_VERSION, _iso(now), username_key(username),
         1 if chash else 0, channel if chash else None, chash))
    bump(conn, "registrations")
    notify_admin_event("new_user", conn)
    return cur.lastrowid


@app.post("/api/register", status_code=202)
async def register(creds: Credentials):
    """Step 1: checks + a pending sign-up. E-mail: a 6-digit code is sent; Telegram: a one-time bot link
    is returned. The account is created by /api/register/confirm (code) or /api/register/status (bot)."""
    if creds.consent is not True:
        raise HTTPException(400, tr("consent_required"))
    username, password = _validate(creds)
    channel = creds.channel.strip().lower()
    if channel not in ("email", "telegram"):
        raise CodedError(400, "contact_required", tr("reg_contact_required"))
    ulc = username_key(username)
    email = creds.email.strip().lower() if channel == "email" else ""
    if channel == "email" and not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, tr("sos_email"))
    if channel == "telegram" and not (TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME and TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(503, tr("verify_tg_off"))
    with db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username_lc = ?", (ulc,)).fetchone():
            raise HTTPException(409, tr("nick_taken"))
        if channel == "email" and contact_taken(conn, contact_hash("email", email), 0):   # users table only
            raise HTTPException(409, tr("contact_taken_email"))
        other = conn.execute("SELECT password_hash FROM pending_registrations WHERE username_lc = ? AND expires_at > ?",
                             (ulc, _now_iso())).fetchone()
    # the same nickname is waiting for someone else's confirmation; the same person (same password) may restart
    if other is not None and not await run_in_threadpool(bcrypt.checkpw, password.encode("utf-8"), other["password_hash"].encode()):
        raise HTTPException(409, tr("nick_taken"))
    if channel == "email":
        if not mailer.enabled():
            raise HTTPException(503, tr("sos_mail_off"))
        if not await run_in_threadpool(mail_allowed, email, f"register:{ulc}"):
            raise HTTPException(429, tr("verify_limit"))
    pw_hash = (await run_in_threadpool(bcrypt.hashpw, password.encode("utf-8"), bcrypt.gensalt(rounds=12))).decode()
    reg_token = secrets.token_urlsafe(24)
    now = _utcnow()
    code = link = None
    if channel == "email":
        code = f"{secrets.randbelow(10 ** 6):06d}"
        secret, chash = _reg_code_hash(reg_token, code), contact_hash("email", email)
    else:
        link = secrets.token_urlsafe(24)
        secret, chash = _reg_link_hash(link), None
    with db() as conn:
        conn.execute("DELETE FROM pending_registrations WHERE username_lc = ?", (ulc,))
        conn.execute("INSERT INTO pending_registrations (reg_hash, username, username_lc, password_hash, channel, "
                     "contact_hash, secret_hash, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (_reg_hash(reg_token), username, ulc, pw_hash, channel, chash, secret, _iso(now), _iso(now + CODE_TTL)))
    out = {"pending": True, "channel": channel, "reg_token": reg_token, "expires_in": int(CODE_TTL.total_seconds())}
    if channel == "email":
        subject, text = mailer.code_email(code)
        res = await mailer.send_email(email, subject, text)
        del email, code                               # nothing but the hashes survives this request
        if not res["ok"]:
            with db() as conn:
                conn.execute("DELETE FROM pending_registrations WHERE reg_hash = ?", (_reg_hash(reg_token),))
            raise HTTPException(502, tr("verify_send_failed"))
    else:
        out["url"] = f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=reg_{link}"
    return JSONResponse(out, status_code=202)


def _finish_registration(response: Response, row: sqlite3.Row) -> dict:
    """Create the account from a confirmed pending sign-up and sign it in."""
    taken_key = "contact_taken_email" if row["channel"] == "email" else "contact_taken_telegram"
    try:
        with db() as conn:
            if contact_taken(conn, row["contact_hash"], 0):
                raise HTTPException(409, tr(taken_key))
            if conn.execute("SELECT 1 FROM users WHERE username_lc = ?", (row["username_lc"],)).fetchone():
                raise HTTPException(409, tr("nick_taken"))
            user_id = create_account(conn, row["username"], row["password_hash"], row["channel"], row["contact_hash"])
            conn.execute("DELETE FROM pending_registrations WHERE id = ?", (row["id"],))
    except sqlite3.IntegrityError:
        raise HTTPException(409, tr(taken_key))
    token = _issue_token(response, user_id)
    return {"username": row["username"], "access_token": token, "token_type": "bearer",
            "contact_verified": True, "verified_channel": row["channel"]}


@app.post("/api/register/confirm", status_code=201)
def register_confirm(body: RegTokenIn, response: Response):
    """Step 2 (e-mail): the 6-digit code -> the account is created already confirmed and signed in."""
    code = re.sub(r"\D", "", body.code)
    with db() as conn:
        row = conn.execute("SELECT * FROM pending_registrations WHERE reg_hash = ? AND channel = 'email' AND expires_at > ?",
                           (_reg_hash(body.reg_token), _now_iso())).fetchone()
        if row is None:
            raise HTTPException(400, tr("verify_expired"))
        if row["attempts"] >= CODE_TRIES:
            raise HTTPException(429, tr("verify_tries"))
        ok = hmac.compare_digest(row["secret_hash"], _reg_code_hash(body.reg_token, code))
        if not ok:   # counted in its own committed transaction
            conn.execute("UPDATE pending_registrations SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
    if not ok:
        raise HTTPException(400, tr("verify_wrong"))
    return _finish_registration(response, row)


@app.post("/api/register/status")
def register_status(body: RegTokenIn, response: Response):
    """Step 2 (Telegram), polled by the page: 202 pending · 201 created (the bot confirmed the chat) ·
    409 this chat is already linked to another account · 400 expired."""
    with db() as conn:
        row = conn.execute("SELECT * FROM pending_registrations WHERE reg_hash = ? AND channel = 'telegram' AND expires_at > ?",
                           (_reg_hash(body.reg_token), _now_iso())).fetchone()
        if row is not None and row["confirmed"] == -1:
            conn.execute("DELETE FROM pending_registrations WHERE id = ?", (row["id"],))
    if row is None:
        raise HTTPException(400, tr("verify_expired"))
    if row["confirmed"] == -1:
        raise HTTPException(409, tr("contact_taken_telegram"))
    if row["confirmed"] != 1:
        return JSONResponse({"pending": True}, status_code=202)
    response.status_code = 201
    return _finish_registration(response, row)


def confirm_registration_link(link_token: str, chat_id: str) -> str:
    """Called by the bot on «/start reg_<token>»: "ok", "taken" (chat linked to another ACCOUNT — the SOS
    mailing registry does not count) or "bad" (unknown / expired / used link)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", link_token or ""):
        return "bad"
    chash = contact_hash("telegram", str(chat_id).strip())
    with db() as conn:
        row = conn.execute("SELECT id FROM pending_registrations WHERE channel = 'telegram' AND secret_hash = ? "
                           "AND confirmed = 0 AND expires_at > ?", (_reg_link_hash(link_token), _now_iso())).fetchone()
        if row is None:
            return "bad"
        taken = contact_taken(conn, chash, 0)
        conn.execute("UPDATE pending_registrations SET confirmed = ?, contact_hash = ? WHERE id = ?",
                     (-1 if taken else 1, None if taken else chash, row["id"]))
    return "taken" if taken else "ok"


LOGIN_SQL = "SELECT id, username, password_hash, is_admin, username_lc, is_banned, ban_reason, banned_at FROM users WHERE "


def _login_row(conn: sqlite3.Connection, identifier: str):
    """The account to sign in to: by the username, or — when the field holds an «@» — by the e-mail CONFIRMED at
    sign-up. The address is only normalised (trim + lower case, as at sign-up) and hashed in memory: the lookup goes by
    HMAC-SHA256 (users.verified_hash), the address is never stored or logged. The administrator signs in by the
    username only (its e-mail is not a second identifier); a Google-only account has no bcrypt hash and fails below."""
    if "@" not in identifier:
        return conn.execute(LOGIN_SQL + "username_lc = ?", (username_key(identifier),)).fetchone()
    email = identifier.lower()
    if not EMAIL_RE.fullmatch(email):
        return None
    row = conn.execute(LOGIN_SQL + "contact_verified = 1 AND verified_channel = 'email' AND verified_hash = ?",
                       (contact_hash("email", email),)).fetchone()
    return None if row is None or is_admin_row(row) else row


@app.post("/api/login")
def login(creds: Credentials, response: Response):
    identifier = creds.username.strip()
    password = creds.password.encode("utf-8")[:72]
    with db() as conn:
        row = _login_row(conn, identifier)
    stored = row["password_hash"].encode() if row else b""
    if not stored.startswith(b"$2"):           # unknown user or a Google-only account
        bcrypt.checkpw(password, _DUMMY_HASH)
        raise HTTPException(401, tr("bad_credentials"))
    if not bcrypt.checkpw(password, stored):
        raise HTTPException(401, tr("bad_credentials"))
    if is_banned_row(row):                       # only after the right password: guessing cannot reveal a ban
        raise banned_error(row)
    # signing in works during sleep mode too: «SOS: Paws» runs 24/7 (everything else still answers 503)
    token = _issue_token(response, row["id"])
    return {"username": row["username"], "access_token": token, "token_type": "bearer"}


# ---------------------------------------------------------------- password recovery v2 (Zero-PII)
# By the e-mail or the Telegram chat CONFIRMED at sign-up. The server only computes HMAC-SHA256 of the contact and
# compares it with users.verified_hash — the address / chat number is never stored. Instead of a code it sends a
# ONE-TIME LINK https://khalen-k.com/#reset=<token> (256-bit token, only its HMAC in password_reset_links, 15 minutes).
# The token sits in the URL fragment: never sent to the server, never in nginx logs or a Referer; the page takes it,
# clears it with history.replaceState and only POST /check and POST /confirm see it — a mail scanner or a Telegram
# link preview that opens the link burns nothing. Resend cooldown: 15 minutes per contact AND per account
# (password_reset_cooldowns, HMAC keys), answered as 429 reset_cooldown + retry_after; for e-mail it is set for ANY
# well-formed address, so neither the answer nor the timer tells whether an account exists. The administrator and
# Google-only accounts cannot be reset. Until /confirm the users row is not touched; /confirm consumes the link, writes
# the new bcrypt hash and session_epoch + 1 (every old session ends) in ONE transaction.
RESET_TTL = CODE_TTL                 # the link lives 15 minutes ...
RESET_COOLDOWN = CODE_TTL            # ... and a new one can be sent 15 minutes after the previous one
RESET_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,64}")


class ResetEmailIn(BaseModel):
    email: str = Field(max_length=254)


class ResetTokenIn(BaseModel):
    token: str = Field(max_length=64)


class ResetConfirmIn(BaseModel):
    token: str = Field(max_length=64)
    password: str = Field(max_length=256)


def _reset_hmac(kind: str, value: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()


def _reset_token_hash(token: str) -> str:
    return _reset_hmac("reset-link", token)


def _cooldown_key(kind: str, value) -> str:
    """kind: «email» / «tg» (value = the contact HMAC) or «user» (value = the account id)."""
    return _reset_hmac(f"reset-cd:{kind}", str(value))


def _reset_target(conn: sqlite3.Connection, channel: str, chash: str):
    """The account whose CONFIRMED contact has this HMAC — only a password account, never the administrator."""
    row = conn.execute("SELECT * FROM users WHERE contact_verified = 1 AND verified_channel = ? AND verified_hash = ?",
                       (channel, chash)).fetchone()
    if row is None or is_protected_account(row) or is_banned_row(row) or not str(row["password_hash"] or "").startswith("$2"):
        return None
    return row


def _reset_cleanup(conn: sqlite3.Connection) -> None:
    now = _now_iso()
    conn.execute("DELETE FROM password_reset_links WHERE expires_at <= ?", (now,))
    conn.execute("DELETE FROM password_reset_cooldowns WHERE until <= ?", (now,))


def _cooldown_left(conn: sqlite3.Connection, *keys: str) -> int:
    """Seconds until a new link may be sent (0 = now)."""
    now = _utcnow()
    left = 0
    for k in keys:
        r = conn.execute("SELECT until FROM password_reset_cooldowns WHERE key_hash = ?", (k,)).fetchone()
        if r is not None:
            left = max(left, math.ceil((dt.datetime.fromisoformat(r["until"]) - now).total_seconds()))
    return max(0, left)


def _claim_cooldown(conn: sqlite3.Connection, key: str) -> bool:
    """Atomically starts a 15-minute cooldown; False if one is still running (two parallel requests: one wins)."""
    now = _utcnow()
    return conn.execute("INSERT INTO password_reset_cooldowns (key_hash, until) VALUES (?, ?) "
                        "ON CONFLICT(key_hash) DO UPDATE SET until = excluded.until WHERE password_reset_cooldowns.until <= ?",
                        (key, _iso(now + RESET_COOLDOWN), _iso(now))).rowcount == 1


def _new_reset_link(conn: sqlite3.Connection, user_id: int, channel: str) -> str:
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    conn.execute("DELETE FROM password_reset_links WHERE user_id = ?", (user_id,))     # one live link per account
    conn.execute("INSERT INTO password_reset_links (token_hash, user_id, channel, created_at, expires_at) "
                 "VALUES (?, ?, ?, ?, ?)", (_reset_token_hash(token), user_id, channel, _iso(now), _iso(now + RESET_TTL)))
    return f"{mailer.SITE}/#reset={token}"


def _mmss(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _cooldown_response(left: int) -> JSONResponse:
    left = max(1, int(left))
    return JSONResponse({"detail": tr("reset_cooldown", t=_mmss(left)), "code": "reset_cooldown", "retry_after": left},
                        status_code=429, headers={"Retry-After": str(left)})


async def _send_reset_mail(email: str, link: str) -> None:
    subject, text = mailer.reset_email(link)
    res = await mailer.send_email(email, subject, text)
    if not res["ok"]:
        print("password-reset: mail failed", flush=True)           # no address, no link


async def _send_ban_mail(email: str, reason: str) -> None:
    subject, text = mailer.ban_email(reason)     # plain text, no HTML
    res = await mailer.send_email(email, subject, text)
    if not res["ok"]:
        print("password-reset: ban notice failed", flush=True)     # no address, no reason


def _banned_target(conn: sqlite3.Connection, channel: str, chash: str):
    """The blocked (non-administrator) account confirmed with this contact, else None."""
    row = conn.execute("SELECT * FROM users WHERE contact_verified = 1 AND verified_channel = ? AND verified_hash = ?",
                       (channel, chash)).fetchone()
    return row if is_banned_row(row) and not is_protected_account(row) else None


@app.post("/api/password/reset/email")
async def password_reset_email(body: ResetEmailIn, background: BackgroundTasks):
    """Step 1 (e-mail). Found account (confirmed e-mail, password sign-in, not the administrator) -> the letter goes
    out (a reset link, or the plain-text ban notice for a blocked account), the 15-minute cooldown starts for this
    e-mail and this account, {"sent": true, "retry_after": 900}. Not found (unknown e-mail, Google-only, the
    administrator) -> 404 reset_not_found, NO letter and NO cooldown (a typo does not cost 15 minutes); guessing is
    held back by the nginx khalen_auth zone. A repeat within 15 minutes -> 429 reset_cooldown + retry_after."""
    email = body.email.strip().lower()           # normalised BEFORE hashing, as at sign-up
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, tr("sos_email"))
    if not mailer.enabled():
        raise HTTPException(503, tr("sos_mail_off"))
    chash = contact_hash("email", email)
    ckey = _cooldown_key("email", chash)

    def find():
        with db() as conn:
            _reset_cleanup(conn)
            left = _cooldown_left(conn, ckey)
            if left:
                return "wait", left
            user, kind = _reset_target(conn, "email", chash), "link"
            if user is None:                     # a blocked account: a notice with the reason instead of a link
                user, kind = _banned_target(conn, "email", chash), "ban"
            if user is None:
                return "none", None
            left = _cooldown_left(conn, _cooldown_key("user", user["id"]))     # shared with the Telegram channel
            return ("wait", left) if left else (kind, user)

    state, found = await run_in_threadpool(find)
    if state == "wait":
        del email
        return _cooldown_response(found)
    if state == "none":                          # no letter, no cooldown
        del email
        raise CodedError(404, "reset_not_found", tr("reset_not_found"))
    if not await run_in_threadpool(mail_allowed, email):          # second fence: <= 3 e-mails per address / 10 min
        del email
        raise HTTPException(429, tr("verify_limit"))

    def claim():
        with db() as conn:                       # atomic: of two parallel requests only one sends a letter
            ukey = _cooldown_key("user", found["id"])
            if not _claim_cooldown(conn, ckey) or not _claim_cooldown(conn, ukey):
                return "wait", max(1, _cooldown_left(conn, ckey, ukey))
            if state == "ban":
                return "ban", found["ban_reason"] or "—"
            return "link", _new_reset_link(conn, found["id"], "email")

    kind, value = await run_in_threadpool(claim)
    if kind == "wait":
        del email
        return _cooldown_response(value)
    background.add_task(_send_reset_mail if kind == "link" else _send_ban_mail, email, value)   # after the answer
    del email, value
    return {"sent": True, "retry_after": int(RESET_COOLDOWN.total_seconds())}


def telegram_reset_link(chat_id: str) -> tuple[str, object]:
    """Called by the bot on «/start reset» or «/reset»: ("ok", url) — the account confirmed with this chat gets a link
    (sent to this chat only); ("wait", seconds) — the 15-minute cooldown is running; ("banned", reason) — the account is
    blocked by the administrator (the bot sends the reason to this chat only); ("none", None) — no password account (or the administrator / a Google-only account)
    has this chat."""
    chash = contact_hash("telegram", str(chat_id).strip())
    with db() as conn:
        _reset_cleanup(conn)
        user = _reset_target(conn, "telegram", chash)
        if user is None:
            banned = _banned_target(conn, "telegram", chash)
            # the bot talks only to the owner of this chat, so it may say why the account is blocked
            return ("banned", banned["ban_reason"] or "—") if banned is not None else ("none", None)
        tkey, ukey = _cooldown_key("tg", chash), _cooldown_key("user", user["id"])
        left = _cooldown_left(conn, tkey, ukey)
        if left or not _claim_cooldown(conn, tkey):
            return "wait", max(1, left or _cooldown_left(conn, tkey))
        _claim_cooldown(conn, ukey)
        return "ok", _new_reset_link(conn, user["id"], "telegram")


def _reset_link_user(conn: sqlite3.Connection, token: str):
    """(link row, user row) of a live link of a resettable account, else (None, None)."""
    if not RESET_TOKEN_RE.fullmatch(token or ""):
        return None, None
    link = conn.execute("SELECT * FROM password_reset_links WHERE token_hash = ? AND expires_at > ?",
                        (_reset_token_hash(token), _now_iso())).fetchone()
    if link is None:
        return None, None
    user = conn.execute("SELECT * FROM users WHERE id = ?", (link["user_id"],)).fetchone()
    if (user is None or is_protected_account(user) or is_banned_row(user)
            or not str(user["password_hash"] or "").startswith("$2")):
        return None, None
    return link, user


@app.post("/api/password/reset/check")
def password_reset_check(body: ResetTokenIn):
    """The page opened by the link asks whether it is still valid. Read-only: the link is NOT consumed here."""
    with db() as conn:
        link, user = _reset_link_user(conn, body.token)
    if link is None:
        raise CodedError(400, "reset_link_bad", tr("reset_link_bad"))
    left = (dt.datetime.fromisoformat(link["expires_at"]) - _utcnow()).total_seconds()
    return {"ok": True, "username": user["username"], "expires_in": max(1, int(left))}


@app.post("/api/password/reset/confirm")
async def password_reset_confirm(body: ResetConfirmIn, response: Response):
    """Step 3: the link token + a new password. Success: the link is consumed, a new bcrypt hash, session_epoch + 1
    (every old session ends) — one transaction — and a fresh session for this browser."""
    _check_password(body.password)               # the generic rules first: a weak password keeps the link valid
    with db() as conn:
        link, user = _reset_link_user(conn, body.token)
    if link is None:
        raise CodedError(400, "reset_link_bad", tr("reset_link_bad"))
    _check_password(body.password, user["username"])
    pw_hash = (await run_in_threadpool(bcrypt.hashpw, body.password.encode("utf-8"), bcrypt.gensalt(rounds=12))).decode()
    # ONE transaction, only now: the link is consumed (a second use fails here) together with the new bcrypt hash and
    # session_epoch + 1. Before this point the users row was never written.
    with db() as conn:
        if conn.execute("DELETE FROM password_reset_links WHERE id = ? AND expires_at > ?",
                        (link["id"], _now_iso())).rowcount != 1:
            raise CodedError(400, "reset_link_bad", tr("reset_link_bad"))
        conn.execute("UPDATE users SET password_hash = ?, session_epoch = session_epoch + 1 WHERE id = ?",
                     (pw_hash, user["id"]))
        conn.execute("DELETE FROM password_reset_links WHERE user_id = ?", (user["id"],))
    print("password-reset: done", link["channel"], flush=True)        # the channel only — no account, no contact
    token = _issue_token(response, user["id"])
    return {"username": user["username"], "access_token": token, "token_type": "bearer"}


# ---------------------------------------------------------------- Google sign-in (Zero-PII)
def google_sub_hash(sub: str) -> str:
    """Irreversible pseudonym of a Google account: HMAC-SHA256(sub, server-side salt)."""
    return hmac.new(GOOGLE_SUB_SALT.encode(), sub.encode(), hashlib.sha256).hexdigest()


def check_google_claims(claims: dict, nonce: str) -> str:
    """Validate the ID-token claims and return only «sub». The token comes straight from
    Google's token endpoint over TLS (OIDC Core §3.1.3.7), so issuer/audience/expiry/nonce
    are checked here; nothing else from the token is read or kept."""
    if (claims.get("iss") not in GOOGLE_ISSUERS or claims.get("aud") != GOOGLE_CLIENT_ID
            or float(claims.get("exp", 0)) < time.time()
            or not secrets.compare_digest(str(claims.get("nonce", "")), nonce)
            or not claims.get("sub")):
        raise ValueError("invalid id_token claims")
    return str(claims["sub"])


def google_user(sub: str) -> tuple[int, bool]:
    """Find or create the account for a Google «sub». Returns (user_id, created)."""
    sub_hash = google_sub_hash(sub)
    now = _utcnow()
    with db() as conn:
        for _ in range(10):
            row = conn.execute("SELECT id FROM users WHERE google_sub_hash = ?", (sub_hash,)).fetchone()
            if row:
                return row["id"], False
            login = "citizen_" + secrets.token_hex(3)
            try:
                cur = conn.execute(
                    "INSERT INTO users (username, password_hash, daily_requests_used, last_reset_date, "
                    "created_at, google_sub_hash, username_lc) VALUES (?, ?, 0, ?, ?, ?, ?)",
                    (login, NO_PASSWORD, now.date().isoformat(), _iso(now), sub_hash, username_key(login)))
                bump(conn, "registrations")
                notify_admin_event("new_user", conn)
                return cur.lastrowid, True
            except sqlite3.IntegrityError:
                continue                      # login taken or a parallel first sign-in: look again
    raise RuntimeError("could not create a Google account")


def _auth_redirect(result: str) -> RedirectResponse:
    resp = RedirectResponse(f"/?auth={result}#account", status_code=303)
    resp.delete_cookie(OAUTH_COOKIE, path=OAUTH_COOKIE_PATH, secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return resp


@app.get("/api/auth/providers")
def auth_providers():
    return {"google": GOOGLE_ENABLED}


@app.get("/api/auth/google")
def google_start():
    if not GOOGLE_ENABLED:
        return _auth_redirect("google_unavailable")
    state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": GOOGLE_CLIENT_ID, "redirect_uri": GOOGLE_REDIRECT_URI, "response_type": "code",
        "scope": "openid", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    }
    resp = RedirectResponse(f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}", status_code=302)
    # state (CSRF), nonce (replay) and the PKCE verifier live only in this short httpOnly cookie
    resp.set_cookie(OAUTH_COOKIE, f"{state}.{nonce}.{verifier}", max_age=OAUTH_TTL, httponly=True,
                    secure=COOKIE_SECURE, samesite="lax", path=OAUTH_COOKIE_PATH)
    return resp


@app.get("/api/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if not GOOGLE_ENABLED:
        return _auth_redirect("google_unavailable")
    if error:
        return _auth_redirect("google_cancelled")
    parts = request.cookies.get(OAUTH_COOKIE, "").split(".")
    if len(parts) != 3 or not code or not state or not secrets.compare_digest(parts[0], state):
        return _auth_redirect("google_state")
    _, nonce, verifier = parts
    try:
        body = urllib.parse.urlencode({
            "code": code, "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uri": GOOGLE_REDIRECT_URI, "grant_type": "authorization_code", "code_verifier": verifier,
        }).encode()
        req = urllib.request.Request(GOOGLE_TOKEN_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded",
                                              "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            id_token = json.loads(r.read())["id_token"]
        sub = check_google_claims(jwt.decode(id_token, options={"verify_signature": False}), nonce)
    except Exception:
        return _auth_redirect("google_error")
    user_id, created = google_user(sub)
    del sub, id_token
    with db() as conn:
        banned = is_banned_row(conn.execute("SELECT is_banned FROM users WHERE id = ?", (user_id,)).fetchone())
    if banned:                                   # no session; the reason is NOT put into the URL
        return _auth_redirect("google_banned")
    resp = _auth_redirect("google_new" if created else "google_ok")
    _issue_token(resp, user_id)
    return resp


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return {"ok": True}


@app.get("/api/me")
def me(user: sqlite3.Row = Depends(current_user)):
    return {**_profile(user), "support_unread": support_unread(user)}


@app.patch("/api/me/username")
def change_username(body: NicknameIn, user: sqlite3.Row = Depends(current_user)):
    """Change the nickname. The JWT carries only the user id, so the session stays valid and the
    new nickname is what /api/me returns after any reload — no token re-issue is needed."""
    if is_admin_row(user) or user["username_lc"] == ADMIN_LOGIN:
        raise HTTPException(403, tr("admin_nick_locked"))
    nick = validate_nickname(body.username)
    if nick == user["username"]:
        return _profile(user)
    now = _utcnow()
    if user["username_changed_at"]:
        wait = dt.datetime.fromisoformat(user["username_changed_at"]) + NICK_COOLDOWN - now
        if wait.total_seconds() > 0:
            minutes = max(1, -(-int(wait.total_seconds()) // 60))
            raise HTTPException(429, tr("nick_cooldown", minutes=minutes))
    key = username_key(nick)
    try:
        with db() as conn:
            taken = conn.execute("SELECT 1 FROM users WHERE username_lc = ? AND id != ?", (key, user["id"])).fetchone()
            if taken:
                raise HTTPException(409, tr("nick_taken"))
            conn.execute("UPDATE users SET username = ?, username_lc = ?, username_changed_at = ? WHERE id = ?",
                         (nick, key, _iso(now), user["id"]))
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(409, tr("nick_taken"))
    return _profile(row)


@app.post("/api/consent")
def give_consent(body: ConsentIn, user: sqlite3.Row = Depends(current_user)):
    """For accounts created before consent was recorded, or after a new document version."""
    if body.consent is not True:
        raise HTTPException(400, tr("consent_required"))
    with db() as conn:
        conn.execute("UPDATE users SET consent_version = ?, consent_given_at = ? WHERE id = ?",
                     (CONSENT_VERSION, _iso(_utcnow()), user["id"]))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    return _profile(row)


# ---------------------------------------------------------------- contact verification (Zero-PII)
class VerifyEmailIn(BaseModel):
    email: str = Field(max_length=254)


class VerifyCodeIn(BaseModel):
    code: str = Field(max_length=12)


def _secret_hash(kind: str, user_id: int, secret: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"{kind}:{user_id}:{secret}".encode(), hashlib.sha256).hexdigest()


def contact_taken(conn: sqlite3.Connection, chash: str, user_id: int) -> bool:
    """«1 contact = 1 account»: is this confirmed e-mail / Telegram already bound to ANOTHER account?"""
    return conn.execute("SELECT 1 FROM users WHERE verified_hash = ? AND id != ?", (chash, user_id)).fetchone() is not None


def _mark_verified(conn: sqlite3.Connection, user_id: int, channel: str, chash: str) -> None:
    """Bind the contact. The UNIQUE index on users.verified_hash rejects a race with another account."""
    conn.execute("UPDATE users SET contact_verified = 1, verified_channel = ?, verified_hash = ? WHERE id = ?",
                 (channel, chash, user_id))
    conn.execute("DELETE FROM contact_codes WHERE user_id = ?", (user_id,))


@app.post("/api/me/verify/email")
async def verify_email_start(body: VerifyEmailIn, user: sqlite3.Row = Depends(active_user)):
    """Send a 6-digit code via Resend. Only HMAC(e-mail) and HMAC(code) are kept, for 15 minutes;
    the address itself is dropped as soon as the e-mail is handed to Resend."""
    email = body.email.strip().lower()           # normalised BEFORE hashing: User@Mail.kz == user@mail.kz
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, tr("sos_email"))
    with db() as conn:                           # checked before any code is sent
        if contact_taken(conn, contact_hash("email", email), user["id"]):
            raise HTTPException(409, tr("contact_taken_email"))
    if not mailer.enabled():
        raise HTTPException(503, tr("sos_mail_off"))
    # ≤ 3 codes per address AND per account within 10 minutes (HMAC-keyed counters only)
    if not await run_in_threadpool(mail_allowed, email, f"verify-user:{user['id']}"):
        raise HTTPException(429, tr("verify_limit"))
    code = f"{secrets.randbelow(10 ** 6):06d}"
    now = _utcnow()
    with db() as conn:
        conn.execute("DELETE FROM contact_codes WHERE user_id = ? AND channel = 'email'", (user["id"],))
        conn.execute("INSERT INTO contact_codes (user_id, channel, contact_hash, secret_hash, created_at, expires_at) "
                     "VALUES (?, 'email', ?, ?, ?, ?)", (user["id"], contact_hash("email", email),
                                                         _secret_hash("code", user["id"], code), _iso(now), _iso(now + CODE_TTL)))
    subject, text = mailer.code_email(code)
    res = await mailer.send_email(email, subject, text)
    del email, code                                   # nothing but the hashes survives this request
    if not res["ok"]:
        raise HTTPException(502, tr("verify_send_failed"))
    return {"sent": True, "expires_in": int(CODE_TTL.total_seconds())}


@app.post("/api/me/verify/email/confirm")
def verify_email_confirm(body: VerifyCodeIn, user: sqlite3.Row = Depends(active_user)):
    code = re.sub(r"\D", "", body.code)
    with db() as conn:
        row = conn.execute("SELECT * FROM contact_codes WHERE user_id = ? AND channel = 'email' AND expires_at > ? "
                           "ORDER BY id DESC LIMIT 1", (user["id"], _now_iso())).fetchone()
        if row is None:
            raise HTTPException(400, tr("verify_expired"))
        if row["attempts"] >= CODE_TRIES:
            raise HTTPException(429, tr("verify_tries"))
        ok = hmac.compare_digest(row["secret_hash"], _secret_hash("code", user["id"], code))
        taken = ok and contact_taken(conn, row["contact_hash"], user["id"])
        if ok and not taken:
            _mark_verified(conn, user["id"], "email", row["contact_hash"])
        elif not ok:   # counted in its own committed transaction — raising inside `with` would roll it back
            conn.execute("UPDATE contact_codes SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
        fresh = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    if taken:                                    # bound to another account meanwhile
        raise HTTPException(409, tr("contact_taken_email"))
    if not ok:
        raise HTTPException(400, tr("verify_wrong"))
    return _profile(fresh)


@app.post("/api/me/verify/telegram")
def verify_telegram_start(user: sqlite3.Row = Depends(active_user)):
    """One-time deep link t.me/<bot>?start=verify_<token>; the bot binds HMAC(chat_id) to the account."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME and TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(503, tr("verify_tg_off"))
    token = secrets.token_urlsafe(24)                 # 32 chars of [A-Za-z0-9_-]: fits Telegram's start payload
    now = _utcnow()
    with db() as conn:
        conn.execute("DELETE FROM contact_codes WHERE user_id = ? AND channel = 'telegram'", (user["id"],))
        conn.execute("INSERT INTO contact_codes (user_id, channel, secret_hash, created_at, expires_at) "
                     "VALUES (?, 'telegram', ?, ?, ?)", (user["id"], _tg_token_hash(token), _iso(now), _iso(now + CODE_TTL)))
    return {"url": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=verify_{token}", "expires_in": int(CODE_TTL.total_seconds())}


def _tg_token_hash(token: str) -> str:
    return hmac.new(CONTACT_SALT.encode(), f"tg-link:{token}".encode(), hashlib.sha256).hexdigest()


def verify_telegram_link(token: str, chat_id: str) -> str:
    """Called by the bot on «/start verify_<token>». Returns "ok", "taken" (this chat is bound to another
    account — 1 contact = 1 account) or "bad" (unknown / expired / used link)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token or ""):
        return "bad"
    chash = contact_hash("telegram", str(chat_id).strip())
    with db() as conn:
        row = conn.execute("SELECT user_id FROM contact_codes WHERE channel = 'telegram' AND secret_hash = ? "
                           "AND expires_at > ?", (_tg_token_hash(token), _now_iso())).fetchone()
        if row is None:
            return "bad"
        taken = contact_taken(conn, chash, row["user_id"])
        if not taken:
            try:
                _mark_verified(conn, row["user_id"], "telegram", chash)
            except sqlite3.IntegrityError:
                taken = True
        if taken:   # the site's poll turns this mark into HTTP 409 (attempts = -1: «chat already linked»)
            conn.execute("UPDATE contact_codes SET attempts = -1 WHERE channel = 'telegram' AND secret_hash = ?",
                         (_tg_token_hash(token),))
            return "taken"
    return "ok"


@app.get("/api/me/verify/telegram/status")
def verify_telegram_status(user: sqlite3.Row = Depends(active_user)):
    """Polled by the profile page while the user is in the bot: verified / pending, or 409 when the
    bot reported that this Telegram chat is already bound to another account."""
    with db() as conn:
        fresh = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if fresh["contact_verified"] and fresh["verified_channel"] == "telegram":
            return {"status": "verified", "profile": _profile(fresh)}
        refused = conn.execute("SELECT id FROM contact_codes WHERE user_id = ? AND channel = 'telegram' "
                               "AND attempts = -1", (user["id"],)).fetchone()
        if refused:
            conn.execute("DELETE FROM contact_codes WHERE id = ?", (refused["id"],))
    if refused:
        raise HTTPException(409, tr("contact_taken_telegram"))
    return {"status": "pending"}


# ---------------------------------------------------------------- AI Response Analyzer gate
@app.post("/api/lawyer/run")
def lawyer_run(user: sqlite3.Row = Depends(lawyer_user)):
    """Access check only: signed in + current consent + confirmed contact. Nothing is charged here —
    the daily limit is charged by /api/lawyer/analyze, and only for an answer the AI actually gave."""
    with db() as conn:
        used = conn.execute("SELECT daily_requests_used FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    return {"allowed": True, "daily_requests_used": used}


# ---------------------------------------------------------------- AI Response Analyzer: paired analysis + personal archive
LEGAL_DOCS_KEEP = 50                  # newest records per account
AI_PER_DAY = int(os.environ.get("GEMINI_DAILY_LIMIT", "20"))   # successful AI runs per account per day


class AnalyzeIn(BaseModel):
    application: str = Field(default="", max_length=60000)      # 1. the citizen's original application (optional)
    response: str = Field(max_length=60000)                     # 2. the authority's response (required)
    authority: str = Field(default="", max_length=200)
    target_type: str = Field(default="complaint", max_length=16)
    appeal_date: str = Field(default="", max_length=10)
    response_date: str = Field(default="", max_length=10)
    title: str = Field(default="", max_length=160)


def _clean(text: str) -> str:
    """Server-side shredder — runs AGAIN on everything that is sent to the AI or stored."""
    return scrub_pii((text or "").strip())[0]


def save_legal_doc(user_id: int, title: str, authority: str, target: str, application: str, response: str,
                   output: str) -> int:
    """`output` must already be anonymised by the caller: the server-added footer (adilet.zan.kz links,
    AI marking) is appended after the shredder and must not be run through it again."""
    with db() as conn:
        doc_id = conn.execute(
            "INSERT INTO user_legal_docs (user_id, title, authority, target_type, sanitized_application, "
            "sanitized_response, generated_output, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, _clean(title)[:160], _clean(authority)[:200], target, _clean(application), _clean(response),
             output, _now_iso())).lastrowid
        # keep only the newest LEGAL_DOCS_KEEP records of this account
        conn.execute("DELETE FROM user_legal_docs WHERE user_id = ? AND id NOT IN (SELECT id FROM user_legal_docs "
                     "WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?)", (user_id, user_id, LEGAL_DOCS_KEEP))
    return doc_id


@app.get("/api/lawyer/config")
def lawyer_config():
    # keys_count: how many Gemini keys are in the pool — the number only, never a key or any part of it
    eng = analyzer()
    return {"ai": eng.enabled(), "models": eng.MODELS if eng.enabled() else [], "keep": LEGAL_DOCS_KEEP,
            "smas_disabled": smas_disabled(), "keys_count": gemini.keys_count()}


@app.post("/api/lawyer/analyze")
async def lawyer_analyze(body: AnalyzeIn, user: sqlite3.Row = Depends(lawyer_user)):
    """«1. Your application / situation + 2. The authority's response». Both texts arrive already anonymised by
    the browser and are anonymised again here. Scenario (gemini.scenario_of): both documents -> cross-check;
    the response only -> the subject is restored from it; no response (or target «application») -> a
    reasoned document from scratch. Gemini (deterministic, Structured Output JSON — gemini.py) runs as ONE
    single-pass call (model chain gemini-3.5-flash-lite -> gemini-3.5-flash -> gemini-3.6-flash, ONLY through
    WARP, 55 s per attempt, one repeat on 503): the scope (criminal, labour, offences, land, tax and civil matters -> «out_of_scope» with a
    plain-words notice naming the area, nothing saved), the facts and the legal qualification: the model's own checks
    (competence / signer, time limits, hearing, requisites, jurisdiction, pre-trial order, wording risks),
    the demand-by-demand matrix, classification, analysis, articles with validated adilet.zan.kz links and
    an individual draft (eOtinish complaint, SMAS claim or a first application) whose first line is the AI
    marking. Every field of the answer passes the
    Zero-PII shredder again before it is returned (`ai`) or stored (`output`, the same content as text).
    STRICTLY AI ONLY: there is no local / template / keyword substitute. Without an AI answer (no key, quota,
    429 / 503, timeouts, invalid JSON — on every model and route of the chain) the request ends with
    HTTP 503 {"detail": "ai_unavailable", "message": ...} in the user's language: nothing is stored in the
    archive and the daily limit is NOT charged. The daily limit itself -> HTTP 429 «ai_limit», also uncharged."""
    prep = _analyze_prepare(body, user)
    _claim_run(user)                                   # 409 while this user's previous run is still going
    try:
        status, payload = await _analyze_run(prep, user, LANG.get())
    finally:
        _release_run(user)
    if status == 403:
        return JSONResponse({"detail": payload["message"], "code": payload["code"]}, status_code=403)
    if status == 503:
        return JSONResponse({"detail": "ai_unavailable", "code": "ai_unavailable", "message": payload["message"]},
                            status_code=503, headers={"Retry-After": "90", "Cache-Control": "no-store"})
    return payload


def _smas_guard(target: str, user: sqlite3.Row) -> None:
    if target == "smas" and not is_admin_row(user) and smas_disabled():
        raise CodedError(403, "smas_disabled", tr("smas_disabled"))


def _analyze_prepare(body: AnalyzeIn, user: sqlite3.Row) -> dict:
    """Server-side Zero-PII pass + the checks that end the request BEFORE any AI call (plain JSON errors, also for
    the stream: 400 «law_need_text», 429 «ai_limit» — nothing charged, nothing stored)."""
    target = body.target_type if body.target_type in ("complaint", "smas", "application") else "complaint"
    # SMAS claims «under revision»: refused FIRST — before the shredder, the daily-limit lookup and any AI call
    # (nothing charged, nothing stored); the administrator keeps generating them; the eOtinish complaint and the
    # first application are not affected. _analyze_run() checks it once more right before Gemini.
    _smas_guard(target, user)
    application, response = _clean(body.application), _clean(body.response)
    # three scenarios: both documents (cross-check), the response only (subject restored from it), or a
    # document from scratch from the described situation (no response yet) — at least one text is needed
    if len(response) < 30 and len(application) < 30:
        raise HTTPException(400, tr("law_need_text"))
    scenario = gemini.scenario_of(application, response, target)
    if len(response) < 30:
        response = ""
    with db() as conn:
        used_ai = conn.execute("SELECT daily_requests_used FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    if used_ai >= AI_PER_DAY and not is_admin_row(user):
        raise CodedError(429, "ai_limit", tr("ai_limit", n=AI_PER_DAY))     # nothing charged, nothing stored
    return {"application": application, "response": response, "target": target, "scenario": scenario,
            "authority": _clean(body.authority), "appeal_date": body.appeal_date, "response_date": body.response_date,
            "title": body.title}


async def _no_event(_event: str, _data: dict) -> None:
    pass


def _never_gone() -> bool:
    return False


# One analysis per user at a time: user id -> time.monotonic() of its start. A second parallel run (a second tab, a
# double click) gets 409 «analysis_running» while the first one runs or waits in the queue. A claim older than the
# longest possible run is stale (a stream that never started) and is dropped.
_ACTIVE_RUNS: dict[int, float] = {}
_RUN_STALE = gemini.QUEUE_MAX_WAIT + 120


def _claim_run(user: sqlite3.Row) -> None:
    now = time.monotonic()
    started = _ACTIVE_RUNS.get(user["id"])
    if started is not None and now - started < _RUN_STALE:
        raise CodedError(409, "analysis_running", tr("analysis_running"))
    _ACTIVE_RUNS[user["id"]] = now


def _release_run(user: sqlite3.Row) -> None:
    _ACTIVE_RUNS.pop(user["id"], None)


async def _analyze_run(prep: dict, user: sqlite3.Row, lang: str, emit=_no_event, gone=_never_gone,
                       patient: bool = False) -> tuple[int, dict]:
    """The AI run itself -> (200, answer) | (503, {"message": ...}). `emit(event, data)` is awaited at the REAL
    moments of the run (SSE progress): sanitize done -> extract running/done -> qualify running/done ->
    verify running/done.
    The events carry step names and statuses only — never a text."""
    application, response, target, authority = prep["application"], prep["response"], prep["target"], prep["authority"]

    async def step(name: str, status: str) -> None:
        await emit("step", {"step": name, "status": status})

    async def progress(stage: str, elapsed_sec: int = 0, wait_sec: int = 0, queue_len: int = 0) -> None:
        # the patient queue (every Gemini key rests after a 429, Google is overloaded, or every call slot is busy):
        # a packet every 5 s — the stage name, seconds and the number of waiting requests only, never a text
        await emit(stage, {"stage": stage, "elapsed": elapsed_sec, "wait": wait_sec, "queue_len": queue_len})

    # second line of defence (the switch may have been turned on while the request waited): no SMAS generation
    # for an ordinary user, whatever reached this point — nothing charged, nothing stored, no AI call
    if target == "smas" and not is_admin_row(user) and smas_disabled():
        print("lawyer: smas_disabled", flush=True)
        return 403, {"code": "smas_disabled", "message": tr("smas_disabled")}
    await step("sanitize", "done")              # the server's own Zero-PII pass (_analyze_prepare) is finished

    def charge() -> int:
        """Only a real AI answer counts towards the daily limit (and the anonymous «AI analyses» counter)."""
        with db() as conn:
            if not is_admin_row(user):
                bump(conn, "ai_analyses")
                notify_admin_event("ai_run", conn)      # the administrator's own runs are not reported
            conn.execute("UPDATE users SET daily_requests_used = daily_requests_used + 1 WHERE id = ?", (user["id"],))
            return conn.execute("SELECT daily_requests_used FROM users WHERE id = ?", (user["id"],)).fetchone()[0]

    eng = analyzer()
    res = await eng.analyze(application, response, {
        "authority": authority, "target_type": target, "scenario": prep["scenario"],
        "appeal_date": prep["appeal_date"], "response_date": prep["response_date"]}, lang, on_step=step,
        on_progress=progress, should_stop=gone, max_wait=gemini.QUEUE_MAX_WAIT if patient else None) \
        if eng.enabled() else None
    if res is None:
        # no AI answer: an honest «the model is unavailable» — no substitute text, no archive record, no charge
        print("lawyer: ai_unavailable", "no-key" if not eng.enabled() else "chain-failed", flush=True)
        return 503, {"message": tr("ai_unavailable")}
    if res["status"] == "out_of_scope":
        used = charge()                                                  # the model did answer (the scope decision)
        category = res["area"]
        print("lawyer: out_of_scope", category or "-", flush=True)      # category only — never the text
        # one short sentence naming the area in plain words + what Khalen K does + where to go instead
        area = tr(f"scope_area_{category}") if category in gemini.AREAS else tr("scope_area_other")
        return 200, {"status": "out_of_scope", "category": category, "mode": "ai", "model": res["model"],
                     "notice": f"{area} {tr('law_out_of_scope')}", "output": "", "doc_id": None,
                     "sanitized_application": application, "sanitized_response": response, "daily_requests_used": used}
    # the mandatory guards only: every field anonymised again, criminal-code articles dropped, adilet.zan.kz links
    # validated, empty «Дата / Подпись» removed, the AI marking (Art. 21, Law No. 230-VIII) as the first line
    await step("verify", "running")
    ai = gemini.finalize(res["result"], lang, _clean)
    output = gemini.render_text(ai, lang, target)
    await step("verify", "done")
    title = prep["title"].strip() or " · ".join(x for x in (authority or tr("law_doc_title"), _today()) if x)
    doc_id = await run_in_threadpool(save_legal_doc, user["id"], title, authority, target, application, response, output)
    used = charge()
    return 200, {"status": "in_scope", "mode": "ai", "model": res["model"], "models": res["models"],
                 "notice": None, "ai": ai, "output": output, "doc_id": doc_id, "target_type": target,
                 "scenario": prep["scenario"], "sanitized_application": application, "sanitized_response": response,
                 "daily_requests_used": used}


SSE_HEARTBEAT = 10          # s: an SSE comment line while a stage runs, so no proxy closes an idle connection
_SSE_TASKS: set = set()     # runs whose client went away still finish (the record lands in the archive)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


@app.post("/api/lawyer/analyze-stream")
async def lawyer_analyze_stream(body: AnalyzeIn, user: sqlite3.Row = Depends(lawyer_user)):
    """The same analysis as POST /api/lawyer/analyze, with REAL progress as Server-Sent Events (text/event-stream):
    `queued` {"stage": "queued", "elapsed": <s>, "wait": <s>, "queue_len": <n>} — every 5 s while the run waits for a free
    Gemini key (every key rests after a 429) or for Google's overload to pass; the ceiling is gemini.QUEUE_MAX_WAIT
    (600 s) and the wait ends as soon as the client goes away (the tab closed / reloaded);
    `step` {"step": sanitize|extract|qualify|verify, "status": running|done} — sent when the stage actually
    starts / ends on the server (sanitize: the server's Zero-PII pass; extract: the context and the scenario of
    the dispute; qualify: the single deterministic Gemini pass; verify: adilet.zan.kz links, Criminal Code
    filter, Zero-PII, Art. 21 marking); then exactly one `result` (the same JSON as /api/lawyer/analyze; 1 request
    charged, saved to the cabinet) or `error` {"code": "ai_unavailable", "message": ...} (nothing charged or
    stored). Sign-in, consent, contact, 400 and the daily limit (429) are answered as plain JSON before the stream.
    Zero-Log: the events carry no text except the final result; nothing of it is printed."""
    prep = _analyze_prepare(body, user)
    _claim_run(user)             # 409 while this user's previous run is still going (released when the run ends)
    lang = LANG.get()            # the language middleware resets LANG before a streamed body is sent
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put(_sse(event, data))

    async def worker() -> None:
        LANG.set(lang)
        try:
            status, payload = await _analyze_run(prep, user, lang, emit, gone=client_gone.is_set, patient=True)
            if status == 403:
                await emit("error", {"code": payload["code"], "message": payload["message"]})
            elif status == 503:
                await emit("error", {"code": "ai_unavailable", "message": payload["message"]})
            else:
                await emit("result", payload)
        except Exception as exc:  # noqa: BLE001 — the type only, never a message (it could carry user data)
            print("lawyer-stream: error", type(exc).__name__, flush=True)
            await emit("error", {"code": "server_error", "message": tr("server_error")})
        finally:
            _release_run(user)
            await queue.put(None)

    client_gone = asyncio.Event()      # the browser closed / reloaded the tab: a queue wait ends at its next pulse

    async def events():
        task = asyncio.create_task(worker())
        _SSE_TASKS.add(task)
        task.add_done_callback(_SSE_TASKS.discard)
        try:
            yield ": khalen-k analyzer\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), SSE_HEARTBEAT)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item is None:
                    break
                yield item
        finally:
            client_gone.set()          # normal end or a disconnect (the generator is cancelled / closed)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _doc_public(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "title": r["title"], "authority": r["authority"], "target_type": r["target_type"],
            "application": r["sanitized_application"], "response": r["sanitized_response"],
            "output": r["generated_output"], "created_at": r["created_at"]}


@app.get("/api/me/docs")
def my_docs(user: sqlite3.Row = Depends(current_user)):
    """The personal archive (newest first). Viewing / deleting your own data needs no other condition."""
    with db() as conn:
        rows = conn.execute("SELECT * FROM user_legal_docs WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                            (user["id"], LEGAL_DOCS_KEEP)).fetchall()
    return [_doc_public(r) for r in rows]


@app.delete("/api/me/docs/{doc_id}")
def my_doc_delete(doc_id: int, user: sqlite3.Row = Depends(current_user)):
    with db() as conn:
        n = conn.execute("DELETE FROM user_legal_docs WHERE id = ? AND user_id = ?", (doc_id, user["id"])).rowcount
    if not n:
        raise HTTPException(404, tr("doc_not_found"))
    return {"deleted": True}


@app.get("/api/me/sos")
def my_sos(user: sqlite3.Row = Depends(current_user)):
    """«My SOS cases»: alerts I posted (active and closed) + alerts I closed as a volunteer."""
    closer = is_closer(user)
    with db() as conn:
        created = conn.execute("SELECT * FROM sos_alerts WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 200",
                               (user["id"],)).fetchall()
        closed = conn.execute("SELECT * FROM sos_alerts WHERE report_user_id = ? AND status = 'resolved' "
                              "ORDER BY resolved_at DESC, id DESC LIMIT 200", (user["id"],)).fetchall()
    return {"created": [_public_alert(r, user, closer) for r in created],
            "closed": [_public_alert(r, user, closer) for r in closed]}


@app.delete("/api/account")
def delete_account(response: Response, user: sqlite3.Row = Depends(current_user)):
    """Alias of DELETE /api/me — deletes the account and everything linked to it."""
    return delete_me(response, user)


@app.delete("/api/me")
def delete_me(response: Response, user: sqlite3.Row = Depends(current_user)):
    """Irreversibly delete the account and everything linked to it.
    Sessions are stateless JWTs bound to the user id; once the row is gone every
    outstanding token fails in current_user(), and AUTOINCREMENT never reuses the id.
    The administrator account («khalen» or any row with the admin flag) can NEVER be deleted: HTTP 403
    «admin_delete_forbidden», checked BEFORE anything is touched (alerts, posts, archive, the row itself)."""
    if is_protected_account(user):
        raise CodedError(403, "admin_delete_forbidden", tr("admin_delete_forbidden"))
    delete_alerts("user_id = ?", (user["id"],))          # SOS alerts + all their photos on disk
    delete_alerts("report_user_id = ?", (user["id"],))   # archive records with reports this user wrote
    with db() as conn:
        posts = conn.execute("DELETE FROM victories WHERE user_id = ?", (user["id"],)).rowcount
        docs = conn.execute("DELETE FROM user_legal_docs WHERE user_id = ?", (user["id"],)).rowcount   # personal archive
        conn.execute("DELETE FROM arnur_votes WHERE user_id = ?", (user["id"],))   # «Arnur» reactions (also ON DELETE CASCADE)
        conn.execute("DELETE FROM support_messages WHERE user_id = ?", (user["id"],))   # chat with Khalen (also CASCADE)
        conn.execute("DELETE FROM support_rate WHERE user_id = ?", (user["id"],))
        conn.execute("DELETE FROM contact_codes WHERE user_id = ?", (user["id"],))
        conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))      # frees the confirmed contact (HMAC) too
    response.delete_cookie(COOKIE_NAME, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return {"deleted": True, "victories_deleted": posts, "legal_docs_deleted": docs}


@app.get("/api/victories/tags")
def victory_tags():
    return VICTORY_TAGS


@app.get("/api/victories")
def list_victories(limit: int = 50):
    limit = max(1, min(limit, 100))
    with db() as conn:
        rows = conn.execute("SELECT id, title, tags, before_text, after_text, created_at, is_demo "
                            "FROM victories WHERE moderation = 'ok' ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r["id"], "title": r["title"],
             "tags": [t for t in r["tags"].split(",") if t],
             "before": r["before_text"], "after": r["after_text"],
             "created_at": r["created_at"], "is_demo": bool(r["is_demo"])} for r in rows]


@app.post("/api/victories", status_code=201)
async def add_victory(item: VictoryIn, user: sqlite3.Row = Depends(active_user)):
    """A story for the «Victory feed». Not the administrator: local heuristics, then the AI check (12 s, no queue).
    Spam -> 422 content_rejected (nothing stored, an alert in ME); the AI unavailable -> 202 premoderation; else 201."""
    admin = is_admin_row(user)
    if not admin and await run_in_threadpool(victories_submit_disabled):   # closed for moderation: the administrator only
        raise CodedError(403, "victories_submit_disabled", tr("victories_submit_disabled"))
    if item.consent is not True:
        raise HTTPException(400, tr("victory_consent"))
    tags = list(dict.fromkeys(t for t in item.tags if t in VICTORY_TAGS))[:4]
    title, n1 = scrub_pii(item.title.strip())
    before, n2 = scrub_pii(item.before.strip())
    after, n3 = scrub_pii(item.after.strip())
    lang = LANG.get()
    state = "ok"
    if not admin:
        if await run_in_threadpool(_victories_today, user["id"]) >= VICTORIES_PER_DAY:
            raise HTTPException(429, tr("victory_limit", n=VICTORIES_PER_DAY))
        body = "\n".join((title, before, after))
        prev = await run_in_threadpool(_recent_texts, "victories", user["id"])
        chk = moderation.check(body, prev)
        if chk.hard:
            await run_in_threadpool(_spam_alert, "victories", user["id"], "heuristic", chk.hard, "", body)
            return _rejected("victories", chk.hard)
        res = await gemini.moderate("victories", moderation.ai_text(title, before, after), lang)
        await run_in_threadpool(_count_moderation)
        if _is_spam(res):
            await run_in_threadpool(_spam_alert, "victories", user["id"], "ai", res["category"], res["reason"], body)
            return _rejected("victories", res["category"])
        state = "ok" if res is not None else "pending"
        print("moderation: victories", "unavailable" if res is None else res["verdict"], flush=True)

    def store():
        now = _utcnow()
        with db() as conn:
            recent = conn.execute("SELECT COUNT(*) FROM victories WHERE user_id = ? AND created_at >= ?",
                                  (user["id"], _iso(now - dt.timedelta(days=1)))).fetchone()[0]
            if recent >= VICTORIES_PER_DAY and not admin:
                raise HTTPException(429, tr("victory_limit", n=VICTORIES_PER_DAY))
            cur = conn.execute(
                "INSERT INTO victories (user_id, title, tags, before_text, after_text, created_at, "
                "is_demo, moderation) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (user["id"], title, ",".join(tags), before, after, _iso(now), state))
            if not admin and state == "ok":
                bump(conn, "victories_posted")
            return cur.lastrowid

    vid = await run_in_threadpool(store)
    if state == "pending":
        return JSONResponse({"id": vid, "status": "pending", "detail": tr("content_pending"),
                             "pii_removed_on_server": n1 + n2 + n3}, status_code=202)
    return {"id": vid, "status": "ok", "pii_removed_on_server": n1 + n2 + n3}


# ---------------------------------------------------------------- AI anti-spam: shared helpers
MOD_SPAM_CONFIDENCE = 0.85                       # decision of 12.12.2026: only an obvious spam is rejected
SPAM_ALERTS_KEEP = dt.timedelta(days=90)
REJECTED_VICTORIES_KEEP = dt.timedelta(days=30)
MOD_RECHECK_EVERY = 300                          # s: the background re-check of pending / unchecked records
MOD_RECHECK_BATCH = 10
MOD_RECHECK_BUDGET = 12.0                        # s per record in the re-check (no long queue in the loop)
PUBLIC_SOS = "moderation IN ('ok', 'unchecked')"
_MOD_INFLIGHT: set[int] = set()                  # SOS alerts whose background check is running in this process


def _is_spam(res: dict | None) -> bool:
    return bool(res and res["verdict"] == "spam" and res["confidence"] >= MOD_SPAM_CONFIDENCE)


def _rejected(module: str, category: str) -> JSONResponse:
    return JSONResponse({"detail": tr(f"content_rejected_{module}"), "code": "content_rejected", "category": category},
                        status_code=422)


def _victories_today(user_id: int) -> int:
    with db() as conn:
        return conn.execute("SELECT COUNT(*) FROM victories WHERE user_id = ? AND created_at >= ?",
                            (user_id, _iso(_utcnow() - dt.timedelta(days=1)))).fetchone()[0]


# The SOS daily limit counts EVERY attempt of the last 24 h: stored alerts (published, pending, hidden as spam) AND the
# attempts the local heuristics refused at once (they are not stored as alerts, only as a «heuristic» spam alert) —
# a flooder cannot keep hitting the filter.
SOS_TODAY_SQL = ("SELECT (SELECT COUNT(*) FROM sos_alerts WHERE user_id = ? AND created_at >= ?) + "
                 "(SELECT COUNT(*) FROM spam_alerts WHERE module = 'sos' AND source = 'heuristic' AND user_id = ? "
                 "AND created_at >= ?)")


def _sos_attempts(conn, user_id: int) -> int:
    since = _iso(_utcnow() - dt.timedelta(days=1))
    return conn.execute(SOS_TODAY_SQL, (user_id, since, user_id, since)).fetchone()[0]


def _sos_today(user_id: int) -> int:
    with db() as conn:
        return _sos_attempts(conn, user_id)


def _recent_texts(module: str, user_id: int) -> list[str]:
    """The author's own texts of the last 24 hours (the flood heuristic), in the same shape as the new text."""
    since = _iso(_utcnow() - dt.timedelta(days=1))
    with db() as conn:
        if module == "sos":
            rows = conn.execute("SELECT landmark, description FROM sos_alerts WHERE user_id = ? AND created_at >= ?",
                                (user_id, since)).fetchall()
            return ["\n".join((r["landmark"], r["description"])) for r in rows]
        rows = conn.execute("SELECT title, before_text, after_text FROM victories WHERE user_id = ? AND created_at >= ?",
                            (user_id, since)).fetchall()
        return ["\n".join((r["title"], r["before_text"], r["after_text"])) for r in rows]


def _count_moderation() -> None:
    with db() as conn:
        bump(conn, "ai_moderations")


def _spam_alert(module: str, user_id: int | None, source: str, category: str, reason: str, text: str) -> None:
    """One alert for ME (+ the «spam_alert» event: push / Telegram — the type only). The reason and the fragment are
    anonymised again; no IP, no contact. Zero-Log: the module and the source only."""
    with db() as conn:
        conn.execute("INSERT INTO spam_alerts (module, user_id, source, category, reason, snippet, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (module, user_id, source, category[:32], moderation.clean_reason(reason),
                      moderation.snippet(text), _now_iso()))
        bump(conn, "spam_alerts")
        notify_admin_event("spam_alert", conn)
    print("moderation:", module, "spam", source, flush=True)


def _sos_text(row) -> str:
    return "\n".join((row["landmark"] or "", row["description"] or ""))


def _sos_outcome(alert_id: int, res: dict | None, source: str, only_from: tuple) -> str | None:
    """Applies one AI result to an alert that is still in `only_from` (an administrator's decision is never undone).
    None (the AI unavailable): clean text -> unchecked (published), soft signals -> pending (premoderation)."""
    with db() as conn:
        row = conn.execute("SELECT * FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    if row is None or row["moderation"] not in only_from:
        return None
    text = _sos_text(row)
    if _is_spam(res):
        new = "hidden"
    elif res is not None:
        new = "ok"
    else:
        new = row["moderation"] if row["moderation"] == "unchecked" else (
            "unchecked" if moderation.check(text).clean else "pending")
    if new == row["moderation"]:
        return new
    with db() as conn:
        changed = conn.execute("UPDATE sos_alerts SET moderation = ? WHERE id = ? AND moderation IN (SELECT value FROM "
                               "json_each(?))", (new, alert_id, json.dumps(list(only_from)))).rowcount
    if not changed:
        return None
    if new == "hidden":
        _spam_alert("sos", row["user_id"], source, res["category"], res["reason"], text)
    print("moderation: sos", new, source, flush=True)
    return new


async def _publish_sos(alert_id: int, was: str) -> None:
    """Volunteers get an alert once: when it becomes public for the first time (never for «unchecked» -> «ok»)."""
    if was in ("pending", "hidden") and not sos_disabled():
        await broadcast_alert(alert_id)


async def sos_moderate(alert_id: int, lang: str) -> None:
    """The background check of a new alert (the client already has 202): up to 300 s, the patient queue included."""
    _MOD_INFLIGHT.add(alert_id)
    try:
        with db() as conn:
            row = conn.execute("SELECT landmark, description FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
        if row is None:
            return
        res = await gemini.moderate("sos", moderation.ai_text(row["landmark"], row["description"]), lang)
        await run_in_threadpool(_count_moderation)
        new = await run_in_threadpool(_sos_outcome, alert_id, res, "ai", ("pending",))
        if new in ("ok", "unchecked"):
            await _publish_sos(alert_id, "pending")
    except Exception as e:                       # noqa: BLE001 — the alert stays pending, the re-check picks it up
        print("moderation: sos error", type(e).__name__, flush=True)
    finally:
        _MOD_INFLIGHT.discard(alert_id)


async def moderation_recheck() -> dict:
    """Every 5 minutes: pending stories, SOS alerts left pending (a restart during the check) or published
    unchecked are checked again with a short budget. ok -> published (an SOS alert is mailed if it was not yet);
    spam -> rejected / hidden + an alert (source «recheck»); the AI still unavailable -> left as it is."""
    now = _utcnow()
    sos_orphan = _iso(now - dt.timedelta(seconds=gemini.MOD_BUDGET["sos"] + 60))
    young = _iso(now - dt.timedelta(minutes=1))
    with db() as conn:
        wins = conn.execute("SELECT id, user_id, title, before_text, after_text FROM victories WHERE moderation = 'pending' "
                            "AND created_at <= ? ORDER BY id LIMIT ?", (young, MOD_RECHECK_BATCH)).fetchall()
        sos = conn.execute("SELECT id, moderation FROM sos_alerts WHERE status = 'active' AND ((moderation = 'pending' "
                           "AND created_at <= ?) OR (moderation = 'unchecked' AND created_at <= ?)) ORDER BY id LIMIT ?",
                           (sos_orphan, young, MOD_RECHECK_BATCH)).fetchall()
    done = {"victories": 0, "sos": 0}
    for w in wins:
        res = await gemini.moderate("victories", moderation.ai_text(w["title"], w["before_text"], w["after_text"]),
                                    budget=MOD_RECHECK_BUDGET)
        if res is None:
            break                                # the AI is still unavailable: try the rest next time
        await run_in_threadpool(_count_moderation)
        new = "rejected" if _is_spam(res) else "ok"
        with db() as conn:
            changed = conn.execute("UPDATE victories SET moderation = ? WHERE id = ? AND moderation = 'pending'",
                                   (new, w["id"])).rowcount
            if changed and new == "ok":
                bump(conn, "victories_posted")
        if changed and new == "rejected":
            await run_in_threadpool(_spam_alert, "victories", w["user_id"], "recheck", res["category"], res["reason"],
                                    "\n".join((w["title"], w["before_text"], w["after_text"])))
        done["victories"] += changed
    for r in sos:
        if r["id"] in _MOD_INFLIGHT:
            continue
        with db() as conn:
            row = conn.execute("SELECT landmark, description FROM sos_alerts WHERE id = ?", (r["id"],)).fetchone()
        res = await gemini.moderate("sos", moderation.ai_text(row["landmark"], row["description"]),
                                    budget=MOD_RECHECK_BUDGET)
        if res is not None:
            await run_in_threadpool(_count_moderation)
        elif r["moderation"] == "unchecked":
            continue
        new = await run_in_threadpool(_sos_outcome, r["id"], res, "recheck", (r["moderation"],))
        if new in ("ok", "unchecked"):
            await _publish_sos(r["id"], r["moderation"])
        done["sos"] += new is not None
    return done


async def _moderation_loop():
    while True:
        await asyncio.sleep(MOD_RECHECK_EVERY)
        try:
            await moderation_recheck()
        except Exception as e:  # noqa: BLE001 — keep the loop alive, log only the type
            print("moderation-recheck:", type(e).__name__, flush=True)


# ---------------------------------------------------------------- Zero-PII analytics
def record_hit(metric: str, ip: str, ua: str) -> None:
    """Count one event. For page views a same-day visitor hash is derived in memory from
    date|IP|User-Agent with a secret salt; only the hash is stored, and only for 7 days."""
    day = _today()
    with db() as conn:
        if metric == "page_views" and ANALYTICS_SALT and ip:
            visitor = hmac.new(ANALYTICS_SALT.encode(), f"{day}|{ip}|{ua}".encode(), hashlib.sha256).hexdigest()
            cur = conn.execute("INSERT OR IGNORE INTO analytics_uniques (date, visitor_hash) VALUES (?, ?)",
                               (day, visitor))
            if cur.rowcount:
                bump(conn, "unique_visitors", 1, day)
            cutoff = (_utcnow().date() - dt.timedelta(days=UNIQUES_KEEP_DAYS - 1)).isoformat()
            conn.execute("DELETE FROM analytics_uniques WHERE date < ?", (cutoff,))
        bump(conn, metric, 1, day)


class HitIn(BaseModel):
    event: str = Field(max_length=32)


@app.post("/api/analytics/hit", status_code=204)
def analytics_hit(body: HitIn, request: Request):
    metric = CLIENT_EVENTS.get(body.event)
    if metric is None:
        raise HTTPException(400, tr("unknown_event"))
    # respect «do not track» browser settings and never count the administrator
    if request.headers.get("sec-gpc") == "1" or request.headers.get("dnt") == "1":
        return Response(status_code=204)
    user = optional_user(request)
    if is_admin_row(user):
        return Response(status_code=204)
    ip = request.headers.get("x-real-ip", "")      # only nginx's /api/analytics/hit location sets it
    ua = request.headers.get("user-agent", "")[:300]
    record_hit(metric, ip, ua)
    del ip, ua
    if metric == "ai_analyses" and user is not None:
        with db() as conn:
            conn.execute("UPDATE users SET daily_requests_used = daily_requests_used + 1 WHERE id = ?", (user["id"],))
    return Response(status_code=204)


# ---------------------------------------------------------------- «Семейный SOS» (private, not on the public site)
# The sender (mum's phone) authenticates with X-Family-Token, the receivers (Arnur's phone app and the Windows
# tray app) with X-Receiver-Token — each compared in constant time with its own key from .env. No account,
# no cookie, no UI on khalen-k.com. Zero-PII: only id, note, read flag and time are stored; nothing is printed.
FAMILY_NOTE_MAX = 300
FAMILY_RATE_N, FAMILY_RATE_WINDOW = 10, dt.timedelta(minutes=10)
FAMILY_LIST_N = 20
FAMILY_HISTORY_MAX = 10_000    # /history returns at most this many newest signals ("truncated": true beyond it)
FAMILY_TZ_DEFAULT = 300        # minutes east of UTC: Kazakhstan, UTC+5
FAMILY_DEFAULT_NOTE = "🆘 ПОЗВАТЬ НА ПОМОЩЬ"
FAMILY_SSE_POLL = 1.0          # s between reads: a signal reaches the receivers within ~1 s
FAMILY_SSE_PING = 15           # s: SSE comment so no proxy / NAT closes the idle connection
FAMILY_SSE_MAX = 25 * 60       # s: the stream ends, the receiver reconnects with Last-Event-ID


class FamilySosIn(BaseModel):
    note: str = Field(default="", max_length=FAMILY_NOTE_MAX)


def _family_token_ok(given: str | None, expected: str) -> bool:
    if len(expected) < 32 or not given:
        return False                                  # channel closed / no key sent
    return hmac.compare_digest(given.strip().encode("utf-8"), expected.encode("utf-8"))


def family_sender(request: Request) -> None:
    if not _family_token_ok(request.headers.get("x-family-token"), FAMILY_SOS_TOKEN):
        raise HTTPException(403, "forbidden")


def family_receiver(request: Request) -> None:
    if not _family_token_ok(request.headers.get("x-receiver-token"), FAMILY_RECEIVER_TOKEN):
        raise HTTPException(403, "forbidden")


def _family_note(s: str) -> str:
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))
    text, _ = scrub_basic(s.strip())
    text = text.strip()[:FAMILY_NOTE_MAX]
    return text or FAMILY_DEFAULT_NOTE


def _family_row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "note": r["note"] or "", "is_read": bool(r["is_read"]), "created_at": r["created_at"],
            "reply": r["reply"] or ""}


FAMILY_REPLY_MAX = 200
FAMILY_DEFAULT_REPLY = "Принято!"


class FamilyAckIn(BaseModel):
    reply: str | None = Field(default=None, max_length=FAMILY_REPLY_MAX)


def _family_reply(s: str | None) -> str:
    """Arnur's short answer: control characters dropped, IIN / phones scrubbed, ≤ 200; empty -> «Принято!»."""
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (s or "").replace("\r\n", "\n").replace("\r", "\n"))
    text, _ = scrub_basic(s.strip())
    return text.strip()[:FAMILY_REPLY_MAX] or FAMILY_DEFAULT_REPLY


@app.post("/api/family-sos", status_code=201)
def family_sos_send(body: FamilySosIn, _s: None = Depends(family_sender)):
    """Mum's phone: one signal. ≤ 10 per 10 minutes (counted from the stored signals — no IP is kept)."""
    note = _family_note(body.note)
    now = _utcnow()
    with db() as conn:
        recent = conn.execute("SELECT COUNT(*) FROM family_sos_alerts WHERE created_at >= ?",
                              (_iso(now - FAMILY_RATE_WINDOW),)).fetchone()[0]
        if recent >= FAMILY_RATE_N:
            raise CodedError(429, "family_rate_limited", "too many signals")
        cur = conn.execute("INSERT INTO family_sos_alerts (note, is_read, created_at) VALUES (?, 0, ?)",
                           (note, _iso(now)))
        row = conn.execute("SELECT * FROM family_sos_alerts WHERE id = ?", (cur.lastrowid,)).fetchone()
    # the receivers' SSE streams read the table (every uvicorn worker sees it); Telegram is a duplicate
    if ADMIN_TELEGRAM_CHAT_ID and TELEGRAM_BOT_TOKEN:
        threading.Thread(target=_admin_telegram, args=("🆘 СЕМЕЙНЫЙ SOS: " + html_escape(note, quote=False),),
                         daemon=True).start()
    return _family_row(row)


@app.get("/api/family-sos/list")
def family_sos_list(_r: None = Depends(family_receiver)):
    with db() as conn:
        rows = conn.execute("SELECT * FROM family_sos_alerts ORDER BY id DESC LIMIT ?", (FAMILY_LIST_N,)).fetchall()
        unread = conn.execute("SELECT COUNT(*) FROM family_sos_alerts WHERE is_read = 0").fetchone()[0]
    return JSONResponse({"alerts": [_family_row(r) for r in rows], "unread": unread},
                        headers={"Cache-Control": "no-store"})


@app.post("/api/family-sos/ack/{alert_id:int}")
def family_sos_ack(alert_id: int, body: FamilyAckIn | None = None, _r: None = Depends(family_receiver)):
    """«Принято» from Arnur's phone / PC, with an optional short answer {"reply": "..."} (≤ 200 characters,
    IIN / phones scrubbed; empty -> «Принято!»). A later answer to the same signal replaces the earlier one."""
    reply = _family_reply(body.reply if body else None)
    with db() as conn:
        n = conn.execute("UPDATE family_sos_alerts SET is_read = 1, reply = ? WHERE id = ?", (reply, alert_id)).rowcount
    if not n:
        raise HTTPException(404, "not found")
    return {"id": alert_id, "is_read": True, "reply": reply}


@app.get("/api/family-sos/status/{alert_id:int}")
def family_sos_status(alert_id: int, _s: None = Depends(family_sender)):
    """Mum's phone polls its own signal: {"id", "is_read", "reply"} — nothing else (X-Family-Token)."""
    with db() as conn:
        r = conn.execute("SELECT id, is_read, reply FROM family_sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    if r is None:
        raise HTTPException(404, "not found")
    return JSONResponse({"id": r["id"], "is_read": bool(r["is_read"]), "reply": (r["reply"] or "") if r["is_read"] else ""},
                        headers={"Cache-Control": "no-store"})


MONTHS_RU = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
             "Ноябрь", "Декабрь")


def _family_week(local: dt.datetime) -> dict:
    """ISO week (Monday..Sunday) of a local time: key «2026-W49», start/end dates."""
    y, w, wd = local.isocalendar()
    start = local.date() - dt.timedelta(days=wd - 1)
    return {"key": f"{y}-W{w:02d}", "year": y, "week": w, "start": start.isoformat(),
            "end": (start + dt.timedelta(days=6)).isoformat()}


def family_history(rows: list, group: str, tz_minutes: int) -> dict:
    """Group signals (newest first) by local month -> ISO week, or by ISO week only.
    A week that crosses a month boundary appears under both months, each with its own signals."""
    off = dt.timedelta(minutes=tz_minutes)
    months: dict[str, dict] = {}
    weeks: dict[tuple, dict] = {}
    total = unread = 0
    for r in rows:                                                     # rows: ORDER BY id DESC
        item = _family_row(r)
        try:
            ts = dt.datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=dt.timezone.utc)
        local = ts.astimezone(dt.timezone(off))
        item["local_time"] = local.isoformat(timespec="seconds")
        wk = _family_week(local)
        mkey = f"{local.year}-{local.month:02d}" if group == "month" else ""
        if group == "month" and mkey not in months:
            months[mkey] = {"key": mkey, "label": f"{MONTHS_RU[local.month - 1]} {local.year}",
                            "count": 0, "unread": 0, "weeks": []}
        bucket = weeks.get((mkey, wk["key"]))
        if bucket is None:
            bucket = weeks[(mkey, wk["key"])] = {**wk, "count": 0, "unread": 0, "alerts": []}
            (months[mkey]["weeks"] if group == "month" else []).append(bucket)
        bucket["alerts"].append(item)
        bucket["count"] += 1
        total += 1
        if not item["is_read"]:
            bucket["unread"] += 1
            unread += 1
        if group == "month":
            months[mkey]["count"] += 1
            months[mkey]["unread"] += 0 if item["is_read"] else 1
    out = {"group": group, "tz": tz_minutes, "total": total, "unread": unread}
    if group == "month":
        out["months"] = list(months.values())                         # insertion order = newest first
    else:
        out["weeks"] = list(weeks.values())
    return out


@app.get("/api/family-sos/history")
def family_sos_history(group: str = Query("month", pattern="^(month|week)$"),
                       tz: int = Query(FAMILY_TZ_DEFAULT, ge=-720, le=840),
                       _r: None = Depends(family_receiver)):
    """The whole stored history for the receivers, newest first: group=month -> months[] -> weeks[] -> alerts[],
    group=week -> weeks[] -> alerts[]. `tz` = the receiver's offset from UTC in minutes (300 = UTC+5); month and
    ISO-week (Mon..Sun) boundaries are taken in that local time. Read-only."""
    with db() as conn:
        rows = conn.execute("SELECT * FROM family_sos_alerts ORDER BY id DESC LIMIT ?",
                            (FAMILY_HISTORY_MAX + 1,)).fetchall()
    truncated = len(rows) > FAMILY_HISTORY_MAX
    data = family_history(rows[:FAMILY_HISTORY_MAX], group, tz)
    data["truncated"] = truncated
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


def _family_after(last_id: int) -> list[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT * FROM family_sos_alerts WHERE id > ? ORDER BY id LIMIT 50", (last_id,)).fetchall()


def _family_max() -> int:
    with db() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM family_sos_alerts").fetchone()[0]


def _family_unread_upto(last_id: int) -> set[int]:
    with db() as conn:
        return {r[0] for r in conn.execute("SELECT id FROM family_sos_alerts WHERE is_read = 0 AND id <= ?", (last_id,))}


def _family_read_from(first_id: int) -> list[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT id, reply FROM family_sos_alerts WHERE is_read = 1 AND id >= ? ORDER BY id",
                            (first_id,)).fetchall()


@app.get("/api/family-sos/events")
async def family_sos_events(request: Request, _r: None = Depends(family_receiver)):
    """SSE for the receivers: `event: sos`, `id: <n>`, data {"id", "note", "is_read", "created_at", "reply"} the
    moment a signal is stored; `event: ack` (no id line), data {"id", "reply"} within ~1 s of «Принято» from ANY
    receiver (so the other device silences its alarm); `: ping` every 15 s. Starts after the newest signal, or after
    Last-Event-ID on a reconnect (a signal sent while the receiver was offline is delivered on reconnect, never
    twice). Every uvicorn worker reads the table, so the ack reaches streams held by the other worker too."""
    raw = (request.headers.get("last-event-id") or "").strip()
    newest = await run_in_threadpool(_family_max)
    last = min(int(raw), newest) if raw.isdigit() else newest
    pending = await run_in_threadpool(_family_unread_upto, last)   # unread signal ids this stream may announce read

    async def stream():
        nonlocal last
        yield "retry: 3000\n\n"
        started = idle = time.monotonic()
        while time.monotonic() - started < FAMILY_SSE_MAX:
            if await request.is_disconnected():
                return
            for r in await run_in_threadpool(_family_after, last):
                last = r["id"]
                if not r["is_read"]:
                    pending.add(r["id"])
                yield f"id: {r['id']}\n" + _sse("sos", _family_row(r))
                idle = time.monotonic()
            if pending:
                for r in await run_in_threadpool(_family_read_from, min(pending)):
                    if r["id"] in pending:
                        pending.discard(r["id"])
                        yield _sse("ack", {"id": r["id"], "reply": r["reply"] or FAMILY_DEFAULT_REPLY})
                        idle = time.monotonic()
            if time.monotonic() - idle >= FAMILY_SSE_PING:
                yield ": ping\n\n"
                idle = time.monotonic()
            await asyncio.sleep(FAMILY_SSE_POLL)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- administrator («ME»)
def admin_user(user: sqlite3.Row = Depends(current_user)) -> sqlite3.Row:
    if not is_admin_row(user):
        raise HTTPException(403, tr("admin_only"))
    return user


@app.get("/api/admin/stats")
def admin_stats(_admin: sqlite3.Row = Depends(admin_user)):
    today = _utcnow().date()
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(14)]          # newest first
    with db() as conn:
        rows = conn.execute("SELECT date, metric, count FROM analytics_daily").fetchall()
        users_total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        users_banned = conn.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1").fetchone()[0]
        spam_unread = conn.execute("SELECT COUNT(*) FROM spam_alerts WHERE is_read = 0").fetchone()[0]
        mod_pending = (conn.execute("SELECT COUNT(*) FROM victories WHERE moderation = 'pending'").fetchone()[0]
                       + conn.execute("SELECT COUNT(*) FROM sos_alerts WHERE moderation IN ('pending', 'hidden')").fetchone()[0])
        victories_total = conn.execute("SELECT COUNT(*) FROM victories WHERE is_demo = 0").fetchone()[0]
    per_day: dict[str, dict[str, int]] = {}
    for r in rows:
        per_day.setdefault(r["date"], {})[r["metric"]] = r["count"]

    def total(dates=None):
        picked = per_day.values() if dates is None else (per_day.get(d, {}) for d in dates)
        out = dict.fromkeys(METRICS, 0)
        for m in picked:
            for k in METRICS:
                out[k] += m.get(k, 0)
        return out

    return {
        "today": total([days[0]]), "last7": total(days[:7]), "all_time": total(),
        "days": [{"date": d, **{k: per_day.get(d, {}).get(k, 0) for k in METRICS}} for d in days],
        "users_total": users_total, "users_banned": users_banned, "victories_total": victories_total,
        "spam_alerts_unread": spam_unread, "moderation_pending": mod_pending,
        "generated_at": _iso(_utcnow()),
    }


@app.get("/api/admin/pulse")
def admin_pulse(_admin: sqlite3.Row = Depends(admin_user)):
    """The light pulse for the personal app's background check: three numbers only.
    ai_runs_today — successful AI analyzer runs today (UTC, the administrator's own excluded);
    users_total — accounts; support_unread — user chat messages not read yet."""
    with db() as conn:
        ai = conn.execute("SELECT count FROM analytics_daily WHERE date = ? AND metric = 'ai_analyses'",
                          (_today(),)).fetchone()
        users_total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        unread = conn.execute("SELECT COUNT(*) FROM support_messages WHERE sender_role = 'user' AND is_read = 0").fetchone()[0]
    return JSONResponse({"ai_runs_today": ai[0] if ai else 0, "users_total": users_total, "support_unread": unread},
                        headers={"Cache-Control": "no-store"})


ADMIN_TEST_LIMIT, ADMIN_TEST_WINDOW = 10, dt.timedelta(minutes=10)


@app.post("/api/admin/test-event")
def admin_test_event(_admin: sqlite3.Row = Depends(admin_user)):
    """«🔔 Тестовое уведомление в приложение» in ME: writes one «test» event, so the personal app's push (and the
    Telegram notice, if configured) can be checked in one click. khalen only; ≤ 10 per 10 minutes."""
    now = _utcnow()
    with db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM admin_events WHERE event_type = 'test' AND created_at >= ?",
                         (_iso(now - ADMIN_TEST_WINDOW),)).fetchone()[0]
        if n >= ADMIN_TEST_LIMIT:
            raise CodedError(429, "test_event_limited", tr("admin_test_limited"))
        notify_admin_event("test", conn)
        event_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM admin_events").fetchone()[0]
    return {"ok": True, "type": "test", "id": event_id}


ADMIN_SSE_POLL = 2.0            # s between reads of admin_events
ADMIN_SSE_MAX = 25 * 60          # s: the stream ends, the client reconnects (and re-proves the admin session)


def _admin_events_after(last_id: int) -> list[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT id, event_type, created_at FROM admin_events WHERE id > ? ORDER BY id LIMIT 50",
                            (last_id,)).fetchall()


def _admin_events_max() -> int:
    with db() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM admin_events").fetchone()[0]


@app.get("/api/admin/events")
async def admin_events(request: Request, _admin: sqlite3.Row = Depends(admin_user)):
    """Server-Sent Events for the administrator: `event: <support_message|new_user|ai_run>`, `id: <n>`,
    data {"type", "id", "at"} — nothing else. Starts after the newest stored event, or after Last-Event-ID
    on a reconnect (so nothing is lost or repeated). Heartbeat comment every SSE_HEARTBEAT s."""
    raw = (request.headers.get("last-event-id") or "").strip()
    newest = await run_in_threadpool(_admin_events_max)
    last = min(int(raw), newest) if raw.isdigit() else newest

    async def stream():
        nonlocal last
        yield "retry: 5000\n\n"
        started = idle = time.monotonic()
        while time.monotonic() - started < ADMIN_SSE_MAX:
            if await request.is_disconnected():
                return
            rows = await run_in_threadpool(_admin_events_after, last)
            for r in rows:
                last = r["id"]
                yield (f"id: {r['id']}\n" + _sse(r["event_type"], {"type": r["event_type"], "id": r["id"],
                                                                     "at": r["created_at"]}))
                idle = time.monotonic()
            if time.monotonic() - idle >= SSE_HEARTBEAT:
                yield ": ping\n\n"
                idle = time.monotonic()
            await asyncio.sleep(ADMIN_SSE_POLL)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/admin/users")
def admin_users(_admin: sqlite3.Row = Depends(admin_user)):
    today = _today()
    with db() as conn:
        rows = conn.execute("SELECT id, username, google_sub_hash, created_at, daily_requests_used, "
                            "last_reset_date, is_admin, username_lc FROM users ORDER BY id DESC").fetchall()
    return [{"id": r["id"], "username": r["username"],
             "auth_method": "google" if r["google_sub_hash"] else "password",
             "created_at": r["created_at"],
             "requests_today": r["daily_requests_used"] if r["last_reset_date"] == today else 0,
             "is_admin": is_admin_row(r)} for r in rows]


# ---- account management: a paginated list (the «Manage accounts» window) + blocking without deleting anything.
# The reason is anonymised by scrub_pii BEFORE it is stored; a ban ends every session at once (session_epoch + 1) and
# deletes a live password-reset link; every ban / unban goes to admin_actions (account number, action, reason, time).
ACCOUNT_STATUS = ("all", "active", "banned")
# fixed SQL only: the search and the status are ? parameters (no f-string query)
_ACC_SEARCH = "(? = '' OR id = ? OR username_lc LIKE ? ESCAPE '\\')"
_ACC_STATUS = "(? = 'all' OR (? = 'banned' AND is_banned = 1) OR (? = 'active' AND is_banned = 0))"
_ACC_COUNTS_SQL = ("SELECT COUNT(*), COALESCE(SUM(is_banned = 0), 0), COALESCE(SUM(is_banned = 1), 0) "
                   "FROM users WHERE " + _ACC_SEARCH)
_ACC_PAGE_SQL = "SELECT * FROM users WHERE " + _ACC_SEARCH + " AND " + _ACC_STATUS + " ORDER BY id DESC LIMIT ? OFFSET ?"
BAN_REASON_MIN, BAN_REASON_MAX = 3, 300


class BanIn(BaseModel):
    reason: str = Field(max_length=2000)


def _account_item(r, today: str, actions: list) -> dict:
    channel = "google" if r["google_sub_hash"] else (r["verified_channel"] if r["contact_verified"] else None)
    return {"id": r["id"], "username": r["username"], "created_at": r["created_at"], "channel": channel,
            "requests_today": r["daily_requests_used"] if r["last_reset_date"] == today else 0,
            "is_admin": is_admin_row(r), "protected": is_protected_account(r),
            "is_banned": is_banned_row(r), "ban_reason": r["ban_reason"], "banned_at": r["banned_at"],
            "actions": actions}


def _account_actions(conn: sqlite3.Connection, ids: list[int]) -> dict[int, list]:
    out: dict[int, list] = {i: [] for i in ids}
    if ids:
        for a in conn.execute("SELECT user_id, action, reason, created_at FROM admin_actions "
                              "WHERE user_id IN (SELECT value FROM json_each(?)) ORDER BY id DESC", (json.dumps(ids),)):
            if len(out[a["user_id"]]) < 5:
                out[a["user_id"]].append({"action": a["action"], "reason": a["reason"], "created_at": a["created_at"]})
    return out


def _account_by_id(conn: sqlite3.Connection, user_id: int) -> dict:
    r = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _account_item(r, _today(), _account_actions(conn, [user_id])[user_id])


@app.get("/api/admin/accounts")
def admin_accounts(page: int = Query(1, ge=1, le=1_000_000), limit: int = Query(25, ge=1, le=1000),
                   q: str = Query("", max_length=64), status: str = Query("all", max_length=10),
                   _admin: sqlite3.Row = Depends(admin_user)):
    """One page of accounts (newest first): search by a part of the nickname or by the exact ID, a status filter."""
    if status not in ACCOUNT_STATUS:
        raise CodedError(400, "bad_status", tr("bad_status"))
    limit = min(50, max(10, limit))
    q = q.strip()[:32]
    like = "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    by_id = int(q) if q.isdigit() and len(q) <= 12 else -1     # the exact ID, or no ID match at all
    search = (q, by_id, like)
    today = _today()
    with db() as conn:
        n_all, n_active, n_banned = conn.execute(_ACC_COUNTS_SQL, search).fetchone()
        counts = {"all": n_all, "active": n_active, "banned": n_banned}
        total = counts[status]
        pages = max(1, -(-total // limit))
        page = min(page, pages)
        rows = conn.execute(_ACC_PAGE_SQL, (*search, status, status, status, limit, (page - 1) * limit)).fetchall()
        actions = _account_actions(conn, [r["id"] for r in rows])
    return {"items": [_account_item(r, today, actions[r["id"]]) for r in rows], "page": page, "limit": limit,
            "total": total, "pages": pages, "counts": counts}


@app.post("/api/admin/accounts/{user_id}/ban")
def admin_ban(user_id: int, body: BanIn, admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        raise HTTPException(404, tr("user_not_found"))
    if is_protected_account(target) or target["id"] == admin["id"]:      # «khalen» and self-blocking: never
        raise CodedError(403, "ban_protected", tr("ban_protected"))
    reason = body.reason.strip()
    if not BAN_REASON_MIN <= len(reason) <= BAN_REASON_MAX:
        raise CodedError(400, "ban_reason_len", tr("ban_reason_len"))
    reason = scrub_pii(reason)[0].strip()        # IIN / phones / e-mail / names removed BEFORE storing
    if not BAN_REASON_MIN <= len(reason) <= BAN_REASON_MAX:
        raise CodedError(400, "ban_reason_len", tr("ban_reason_len"))
    now = _iso(_utcnow())
    with db() as conn:                           # ONE transaction: flag + reason + every session ends + reset links + log
        conn.execute("UPDATE users SET is_banned = 1, ban_reason = ?, banned_at = ?, session_epoch = session_epoch + 1 "
                     "WHERE id = ?", (reason, now, user_id))
        conn.execute("DELETE FROM password_reset_links WHERE user_id = ?", (user_id,))
        conn.execute("INSERT INTO admin_actions (action, user_id, reason, created_at) VALUES ('ban', ?, ?, ?)",
                     (user_id, reason, now))
        item = _account_by_id(conn, user_id)
    print("admin: ban", flush=True)              # no account, no login, no reason
    return item


@app.post("/api/admin/accounts/{user_id}/unban")
def admin_unban(user_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(404, tr("user_not_found"))
        if not is_banned_row(target):
            raise CodedError(409, "not_banned", tr("not_banned"))
        conn.execute("UPDATE users SET is_banned = 0, ban_reason = NULL, banned_at = NULL WHERE id = ?", (user_id,))
        conn.execute("INSERT INTO admin_actions (action, user_id, reason, created_at) VALUES ('unban', ?, NULL, ?)",
                     (user_id, _iso(_utcnow())))
        item = _account_by_id(conn, user_id)
    print("admin: unban", flush=True)
    return item


# ---- AI anti-spam in ME: the alert log and the premoderation queue
_SPAM_PAGE_SQL = ("SELECT a.*, u.username, u.is_banned FROM spam_alerts a LEFT JOIN users u ON u.id = a.user_id "
                  "WHERE (? = 0 OR a.is_read = 0) ORDER BY a.id DESC LIMIT ? OFFSET ?")
_SPAM_COUNT_SQL = "SELECT COUNT(*) FROM spam_alerts WHERE (? = 0 OR is_read = 0)"


class SpamReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=200)     # None = every alert


@app.get("/api/admin/spam-alerts")
def admin_spam_alerts(page: int = Query(1, ge=1, le=100_000), unread: int = Query(0, ge=0, le=1),
                      _admin: sqlite3.Row = Depends(admin_user)):
    limit = 25
    with db() as conn:
        total = conn.execute(_SPAM_COUNT_SQL, (unread,)).fetchone()[0]
        n_unread = conn.execute(_SPAM_COUNT_SQL, (1,)).fetchone()[0]
        pages = max(1, -(-total // limit))
        page = min(page, pages)
        rows = conn.execute(_SPAM_PAGE_SQL, (unread, limit, (page - 1) * limit)).fetchall()
    return {"items": [{"id": r["id"], "module": r["module"], "user_id": r["user_id"], "username": r["username"],
                       "is_banned": bool(r["is_banned"]), "source": r["source"], "category": r["category"],
                       "reason": r["reason"], "snippet": r["snippet"], "is_read": bool(r["is_read"]),
                       "created_at": r["created_at"]} for r in rows],
            "page": page, "pages": pages, "total": total, "unread": n_unread}


@app.post("/api/admin/spam-alerts/read")
def admin_spam_read(body: SpamReadIn, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        if body.ids is None:
            n = conn.execute("UPDATE spam_alerts SET is_read = 1 WHERE is_read = 0").rowcount
        else:
            n = conn.execute("UPDATE spam_alerts SET is_read = 1 WHERE is_read = 0 AND id IN "
                             "(SELECT value FROM json_each(?))", (json.dumps(body.ids),)).rowcount
    return {"marked": n}


@app.get("/api/admin/moderation")
def admin_moderation(_admin: sqlite3.Row = Depends(admin_user)):
    """Premoderation: stories waiting (the AI was unavailable), SOS alerts pending or hidden as spam."""
    with db() as conn:
        wins = conn.execute("SELECT v.id, v.title, v.tags, v.before_text, v.after_text, v.created_at, v.user_id, "
                            "u.username FROM victories v LEFT JOIN users u ON u.id = v.user_id "
                            "WHERE v.moderation = 'pending' ORDER BY v.id").fetchall()
        sos = conn.execute("SELECT s.id, s.region, s.category, s.landmark, s.description, s.moderation, s.created_at, "
                           "s.user_id, u.username FROM sos_alerts s LEFT JOIN users u ON u.id = s.user_id "
                           "WHERE s.status = 'active' AND s.moderation IN ('pending', 'hidden') ORDER BY s.id").fetchall()
    return {"victories": [{"id": r["id"], "title": r["title"], "tags": [t for t in r["tags"].split(",") if t],
                           "before": r["before_text"], "after": r["after_text"], "created_at": r["created_at"],
                           "user_id": r["user_id"], "username": r["username"]} for r in wins],
            "sos": [{"id": r["id"], "region": r["region"], "category": r["category"], "landmark": r["landmark"],
                     "description": r["description"], "moderation": r["moderation"],
                     "checking": r["id"] in _MOD_INFLIGHT, "created_at": r["created_at"],
                     "user_id": r["user_id"], "username": r["username"]} for r in sos]}


@app.post("/api/admin/moderation/{module}/{item_id}/{decision}")
async def admin_moderation_decide(module: str, item_id: int, decision: str, background: BackgroundTasks,
                                  _admin: sqlite3.Row = Depends(admin_user)):
    """approve: the story goes to the feed / the alert is published (and mailed to volunteers if it never was);
    reject: the story is marked rejected (deleted after 30 days) / the alert is deleted with its photos."""
    if module not in ("victories", "sos") or decision not in ("approve", "reject"):
        raise HTTPException(404, tr("sos_not_found"))

    def apply():
        with db() as conn:
            if module == "victories":
                row = conn.execute("SELECT moderation FROM victories WHERE id = ?", (item_id,)).fetchone()
                if row is None:
                    raise HTTPException(404, tr("victory_not_found"))
                conn.execute("UPDATE victories SET moderation = ? WHERE id = ?",
                             ("ok" if decision == "approve" else "rejected", item_id))
                return row["moderation"]
            row = conn.execute("SELECT moderation FROM sos_alerts WHERE id = ? AND status = 'active'", (item_id,)).fetchone()
            if row is None:
                raise HTTPException(404, tr("sos_not_found"))
            if decision == "approve":
                conn.execute("UPDATE sos_alerts SET moderation = 'ok' WHERE id = ?", (item_id,))
            return row["moderation"]

    was = await run_in_threadpool(apply)
    if module == "sos" and decision == "reject":
        await run_in_threadpool(delete_alerts, "id = ?", (item_id,))
    elif module == "sos" and was in ("pending", "hidden") and not sos_disabled():
        background.add_task(broadcast_alert, item_id)
    print("moderation:", module, decision, "admin", flush=True)
    return {"ok": True, "module": module, "id": item_id, "decision": decision}


@app.get("/api/admin/victories")
def admin_victories(_admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        rows = conn.execute("SELECT v.id, v.title, v.tags, v.created_at, v.is_demo, u.username "
                            "FROM victories v LEFT JOIN users u ON u.id = v.user_id "
                            "ORDER BY v.created_at DESC").fetchall()
    return [{"id": r["id"], "title": r["title"], "tags": [t for t in r["tags"].split(",") if t],
             "created_at": r["created_at"], "is_demo": bool(r["is_demo"]), "author": r["username"]} for r in rows]


@app.delete("/api/admin/victories/{victory_id}")
def admin_delete_victory(victory_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        deleted = conn.execute("DELETE FROM victories WHERE id = ?", (victory_id,)).rowcount
    if not deleted:
        raise HTTPException(404, tr("victory_not_found"))
    return {"deleted": True}


# ---------------------------------------------------------------- public attestation (Verifiable Backend)
# SHA-256 of the open files that are live right now, so anyone can compare them with the public repository:
#   the hash is taken over the text with CRLF -> LF (a Windows checkout, the Linux server and GitHub agree);
#   BUILD_COMMIT is written by deploy/scripts/update.sh («<short hash>» or «<short hash>-dirty»).
# Cached by (mtime, size): a web-only deploy (no backend restart) is reflected at once. Never any secret here.
ATTEST_FILES = {
    "app.py": os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"),
    "seo.py": os.path.join(os.path.dirname(os.path.abspath(__file__)), "seo.py"),
    "app.js": os.path.join(os.environ.get("SEO_WEB_ROOT", "/var/www/html"), "app.js"),
    "index.html": os.path.join(os.environ.get("SEO_WEB_ROOT", "/var/www/html"), "index.html"),
}
BUILD_COMMIT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BUILD_COMMIT")
_attest_cache: dict[str, tuple] = {}


def _file_sha256(path: str) -> str | None:
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        hit = _attest_cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()
        _attest_cache[path] = (key, digest)
        return digest
    except OSError:
        return None


def attestation() -> dict:
    try:
        with open(BUILD_COMMIT_FILE, encoding="ascii") as f:
            commit = re.sub(r"[^0-9a-z\-]", "", f.read().strip().lower())[:48] or None
    except (OSError, UnicodeDecodeError):
        commit = None
    return {"commit": commit, "sha256": {name: _file_sha256(path) for name, path in ATTEST_FILES.items()}}


attestation()   # hash once at start-up


# K-Ai APPK (Android) update manifest with the live SMAS switch. nginx serves /kai/appk/version.json from here;
# the static file stays the base (versionCode, apkUrl, sha256, changelog …) and the nginx fallback.
APPK_VERSION_FILE = os.path.join(os.environ.get("SEO_WEB_ROOT", "/var/www/html"), "kai", "appk", "version.json")


@app.get("/api/appk/version.json")
def appk_version():
    try:
        with open(APPK_VERSION_FILE, encoding="utf-8") as f:
            manifest = json.load(f)
        if not isinstance(manifest, dict):
            raise ValueError
    except (OSError, ValueError):
        raise HTTPException(404, "Not found")
    manifest["smasDisabled"] = smas_disabled()
    return JSONResponse(manifest, headers={"Cache-Control": "no-cache"})


@app.get("/api/status")
def platform_status():
    """Public: lets the page decide whether to show the maintenance stub; plus the code attestation."""
    return {"sleep": sleep_enabled(), "smas_disabled": smas_disabled(), "sos_disabled": sos_disabled(),
            "victories_submit_disabled": victories_submit_disabled(), "attestation": attestation()}


class SleepIn(BaseModel):
    enabled: bool


class SmasIn(BaseModel):
    disabled: bool


@app.post("/api/admin/smas-mode")
def admin_smas_mode(body: SmasIn, _admin: sqlite3.Row = Depends(admin_user)):
    """ME: «Temporarily disable SMAS claim generation» (for everyone except the administrator)."""
    set_smas_disabled(body.disabled)
    return {"smas_disabled": smas_disabled()}


class SosModeIn(BaseModel):
    disabled: bool


@app.post("/api/admin/sos-mode")
def admin_sos_mode(body: SosModeIn, _admin: sqlite3.Row = Depends(admin_user)):
    """ME: «Temporarily disable the „SOS: Paws“ module (under revision)» — for everyone except the administrator."""
    set_sos_disabled(body.disabled)
    return {"sos_disabled": sos_disabled()}


@app.post("/api/admin/victories-mode")
def admin_victories_mode(body: SosModeIn, _admin: sqlite3.Row = Depends(admin_user)):
    """ME: «Close new stories to the Victory feed» — the feed stays readable; the administrator can still publish."""
    set_victories_submit_disabled(body.disabled)
    return {"victories_submit_disabled": victories_submit_disabled()}


@app.post("/api/admin/sleep-mode")
def admin_sleep_mode(body: SleepIn, _admin: sqlite3.Row = Depends(admin_user)):
    set_sleep(body.enabled)
    return {"sleep": sleep_enabled()}


# ================================================================ «Arnur»: manifestos and monologues of «khalen»
# Read by everyone (no account, no session); written ONLY by the administrator «ME» (session cookie +
# admin_user + the CSRF middleware above). The texts are stored as plain text with a light markup
# (##, ###, **, -, 1., >, https://…) that the page renders itself with full HTML escaping — no HTML is
# ever stored or produced by the server.
ARNUR_AUTHOR = "khalen"
ARNUR_LANGS = ("all", "kk", "ru", "en")
ARNUR_MAX_BODY = 30_000
ARNUR_MAX_TITLE = 200
ARNUR_LANG_RE = r"^(all|kk|ru|en)$"


class ArnurIn(BaseModel):
    lang: str = Field(default="all", pattern=ARNUR_LANG_RE)
    title: str = Field(default="", max_length=ARNUR_MAX_TITLE)
    body: str = Field(min_length=1, max_length=ARNUR_MAX_BODY)
    is_pinned: bool = False


class ArnurPatch(BaseModel):          # every field optional: «Закрепить» sends only is_pinned
    lang: str | None = Field(default=None, pattern=ARNUR_LANG_RE)
    title: str | None = Field(default=None, max_length=ARNUR_MAX_TITLE)
    body: str | None = Field(default=None, min_length=1, max_length=ARNUR_MAX_BODY)
    is_pinned: bool | None = None


def _arnur_text(s: str) -> tuple[str, int]:
    """Basic sanitizer: stray IINs / phones only; line breaks normalised, paragraphs and markup kept."""
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return scrub_basic(s.strip())


def _arnur_row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "lang": r["lang"], "title": r["title"], "body": r["body"],
            "is_pinned": bool(r["is_pinned"]), "author": ARNUR_AUTHOR,
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _arnur_votes(conn: sqlite3.Connection, post_id: int, user_id: int | None) -> dict:
    likes, dislikes = conn.execute("SELECT COALESCE(SUM(vote = 1), 0), COALESCE(SUM(vote = -1), 0) FROM arnur_votes "
                                   "WHERE post_id = ?", (post_id,)).fetchone()
    mine = conn.execute("SELECT vote FROM arnur_votes WHERE post_id = ? AND user_id = ?",
                        (post_id, user_id)).fetchone() if user_id else None
    return {"likes_count": likes, "dislikes_count": dislikes, "user_vote": mine["vote"] if mine else 0}


@app.get("/api/arnur")
def arnur_list(request: Request, lang: str = ""):
    """Public. Pinned first, then newest. ?lang=kk|ru|en -> the posts in that language + «all languages».
    Every post carries likes_count / dislikes_count and user_vote (1 / -1 / 0 — always 0 for guests)."""
    sql = ("SELECT p.*, COALESCE(SUM(v.vote = 1), 0) AS likes_count, COALESCE(SUM(v.vote = -1), 0) AS dislikes_count "
           "FROM arnur_posts p LEFT JOIN arnur_votes v ON v.post_id = p.id")
    args: tuple = ()
    if lang in ("kk", "ru", "en"):
        sql += " WHERE p.lang IN ('all', ?)"
        args = (lang,)
    viewer = optional_user(request) if request.cookies.get(COOKIE_NAME) or request.headers.get("authorization") else None
    with db() as conn:
        rows = conn.execute(sql + " GROUP BY p.id ORDER BY p.is_pinned DESC, p.created_at DESC, p.id DESC LIMIT 200",
                            args).fetchall()
        mine = {r["post_id"]: r["vote"] for r in conn.execute(
            "SELECT post_id, vote FROM arnur_votes WHERE user_id = ?", (viewer["id"],))} if viewer else {}
    return [{**_arnur_row(r), "likes_count": r["likes_count"], "dislikes_count": r["dislikes_count"],
             "user_vote": mine.get(r["id"], 0)} for r in rows]


class ArnurVoteIn(BaseModel):
    vote: int = Field(ge=-1, le=1)          # 1 = like, -1 = dislike, 0 = remove my vote


@app.post("/api/arnur/{post_id}/vote")
def arnur_vote(post_id: int, body: ArnurVoteIn, user: sqlite3.Row = Depends(active_user)):
    """Like / dislike a post (comments do not exist). Signed in (401) + current consent + a CONFIRMED e-mail or
    Telegram (403 «contact_required»). The CSRF middleware refuses foreign origins. Toggle: sending the vote that
    is already active removes it, 0 removes it too. Stored: post id + account id + sign — no IP, no contact."""
    if not contact_ok(user):
        raise CodedError(403, "contact_required", tr("arnur_contact_required"))
    with db() as conn:
        if conn.execute("SELECT 1 FROM arnur_posts WHERE id = ?", (post_id,)).fetchone() is None:
            raise HTTPException(404, tr("arnur_not_found"))
        cur = conn.execute("SELECT vote FROM arnur_votes WHERE post_id = ? AND user_id = ?", (post_id, user["id"])).fetchone()
        new = 0 if body.vote == 0 or (cur is not None and cur["vote"] == body.vote) else body.vote
        if new == 0:
            conn.execute("DELETE FROM arnur_votes WHERE post_id = ? AND user_id = ?", (post_id, user["id"]))
        else:
            conn.execute("INSERT INTO arnur_votes (post_id, user_id, vote, updated_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(post_id, user_id) DO UPDATE SET vote = excluded.vote, updated_at = excluded.updated_at",
                         (post_id, user["id"], new, _iso(_utcnow())))
        return {"post_id": post_id, **_arnur_votes(conn, post_id, user["id"])}


@app.post("/api/admin/arnur", status_code=201)
def arnur_create(body: ArnurIn, _admin: sqlite3.Row = Depends(admin_user)):
    title, n1 = _arnur_text(body.title)
    text, n2 = _arnur_text(body.body)
    if not text:
        raise HTTPException(400, tr("arnur_empty"))
    now = _iso(_utcnow())
    with db() as conn:
        cur = conn.execute("INSERT INTO arnur_posts (lang, title, body, is_pinned, created_at, updated_at) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (body.lang, title, text, int(body.is_pinned), now, now))
        row = conn.execute("SELECT * FROM arnur_posts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {**_arnur_row(row), "pii_removed_on_server": n1 + n2}


@app.put("/api/admin/arnur/{post_id}")
def arnur_update(post_id: int, body: ArnurPatch, _admin: sqlite3.Row = Depends(admin_user)):
    removed = 0
    title = text = None
    if body.title is not None:
        title, n = _arnur_text(body.title); removed += n
    if body.body is not None:
        text, n = _arnur_text(body.body); removed += n
        if not text:
            raise HTTPException(400, tr("arnur_empty"))
    pinned = None if body.is_pinned is None else int(body.is_pinned)
    with db() as conn:
        if any(v is not None for v in (body.lang, title, text, pinned)):
            # a fixed, fully parameterised statement: a field left out (None) keeps its stored value
            conn.execute("UPDATE arnur_posts SET lang = COALESCE(?, lang), title = COALESCE(?, title), "
                         "body = COALESCE(?, body), is_pinned = COALESCE(?, is_pinned), updated_at = ? WHERE id = ?",
                         (body.lang, title, text, pinned, _iso(_utcnow()), post_id))
        row = conn.execute("SELECT * FROM arnur_posts WHERE id = ?", (post_id,)).fetchone()
    if row is None:
        raise HTTPException(404, tr("arnur_not_found"))
    return {**_arnur_row(row), "pii_removed_on_server": removed}


@app.delete("/api/admin/arnur/{post_id}")
def arnur_delete(post_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        conn.execute("DELETE FROM arnur_votes WHERE post_id = ?", (post_id,))      # its reactions (also ON DELETE CASCADE)
        deleted = conn.execute("DELETE FROM arnur_posts WHERE id = ?", (post_id,)).rowcount
    if not deleted:
        raise HTTPException(404, tr("arnur_not_found"))
    return {"deleted": True}


# ================================================================ «Обратиться к Khalen»: private support chat
# A user with a CONFIRMED e-mail / Telegram writes to the administrator «khalen»; only the administrator answers
# (from «ME»). Stored: account id, side, scrubbed text (IIN / phones removed), read flag, time — no IP, no contact.
# The user may clear the whole dialog at any time; deleting the account removes it (ON DELETE CASCADE as well).
SUPPORT_USER_MAX = 2000
SUPPORT_ADMIN_MAX = 4000
SUPPORT_RATE_N = 5
SUPPORT_RATE_WINDOW = dt.timedelta(minutes=10)
SUPPORT_HISTORY_LIMIT = 500


class SupportIn(BaseModel):
    body: str = Field(min_length=1, max_length=SUPPORT_USER_MAX)


class SupportReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=SUPPORT_ADMIN_MAX)


def support_unread(row) -> int:
    """For a user: the administrator's replies not read yet. For the administrator: all unread user messages."""
    with db() as conn:
        if is_admin_row(row):
            return conn.execute("SELECT COUNT(*) FROM support_messages WHERE sender_role = 'user' AND is_read = 0").fetchone()[0]
        return conn.execute("SELECT COUNT(*) FROM support_messages WHERE user_id = ? AND sender_role = 'admin' "
                            "AND is_read = 0", (row["id"],)).fetchone()[0]


def support_user(user: sqlite3.Row = Depends(active_user)) -> sqlite3.Row:
    """Signed in (401) + current consent + a confirmed contact (403 «contact_required»).
    The administrator answers in «ME» and has no dialog of their own (403 «admin_use_panel»)."""
    if is_admin_row(user):
        raise CodedError(403, "admin_use_panel", tr("support_admin_panel"))
    if not contact_ok(user):
        raise CodedError(403, "contact_required", tr("support_contact_required"))
    return user


def _support_row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "sender_role": r["sender_role"], "body": r["body"], "is_read": bool(r["is_read"]),
            "created_at": r["created_at"], "author": ADMIN_LOGIN if r["sender_role"] == "admin" else None}


def _support_thread(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM (SELECT * FROM support_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?) "
                        "ORDER BY id ASC", (user_id, SUPPORT_HISTORY_LIMIT)).fetchall()
    return [_support_row(r) for r in rows]


def _support_text(s: str) -> tuple[str, int]:
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return scrub_basic(s.strip())


@app.get("/api/support/messages")
def support_messages(user: sqlite3.Row = Depends(support_user)):
    """The user's dialog with «khalen», oldest first. Opening it marks the administrator's replies as read."""
    with db() as conn:
        msgs = _support_thread(conn, user["id"])
        conn.execute("UPDATE support_messages SET is_read = 1 WHERE user_id = ? AND sender_role = 'admin' AND is_read = 0",
                     (user["id"],))
    return {"messages": msgs, "max_length": SUPPORT_USER_MAX}


@app.post("/api/support/messages", status_code=201)
def support_send(body: SupportIn, user: sqlite3.Row = Depends(support_user)):
    text, removed = _support_text(body.body)
    if not text:
        raise HTTPException(400, tr("support_empty"))
    now = _utcnow()
    since = _iso(now - SUPPORT_RATE_WINDOW)
    with db() as conn:
        conn.execute("DELETE FROM support_rate WHERE created_at < ?", (since,))
        sent = conn.execute("SELECT COUNT(*) FROM support_rate WHERE user_id = ? AND created_at >= ?",
                            (user["id"], since)).fetchone()[0]
        if sent >= SUPPORT_RATE_N:
            raise CodedError(429, "support_rate_limited", tr("support_rate_limited", n=SUPPORT_RATE_N))
        conn.execute("INSERT INTO support_rate (user_id, created_at) VALUES (?, ?)", (user["id"], _iso(now)))
        cur = conn.execute("INSERT INTO support_messages (user_id, sender_role, body, is_read, created_at) "
                           "VALUES (?, 'user', ?, 0, ?)", (user["id"], text, _iso(now)))
        row = conn.execute("SELECT * FROM support_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        notify_admin_event("support_message", conn)
    return {**_support_row(row), "pii_removed_on_server": removed}


@app.delete("/api/support/messages")
def support_clear(user: sqlite3.Row = Depends(support_user)):
    """Clears the whole dialog for good (both sides). The rate-limit counter is kept until it expires."""
    with db() as conn:
        n = conn.execute("DELETE FROM support_messages WHERE user_id = ?", (user["id"],)).rowcount
    return {"deleted": n}


@app.get("/api/admin/support/threads")
def admin_support_threads(_admin: sqlite3.Row = Depends(admin_user)):
    """One row per dialog: unread first, then the newest. Only the account id and nickname — no contact."""
    with db() as conn:
        # unread first, then the newest (ids grow with time, so they also break ties within the same second)
        rows = conn.execute(
            "SELECT t.user_id, u.username, t.total, t.unread, l.sender_role, l.body, l.created_at FROM "
            "(SELECT user_id, COUNT(*) AS total, MAX(id) AS last_id, "
            "SUM(CASE WHEN sender_role = 'user' AND is_read = 0 THEN 1 ELSE 0 END) AS unread "
            "FROM support_messages GROUP BY user_id) t "
            "JOIN users u ON u.id = t.user_id JOIN support_messages l ON l.id = t.last_id "
            "ORDER BY (t.unread > 0) DESC, t.last_id DESC").fetchall()
    return [{"user_id": r["user_id"], "username": r["username"], "total": r["total"], "unread": r["unread"],
             "last_message": r["body"][:160], "last_sender": r["sender_role"], "last_at": r["created_at"]} for r in rows]


def _support_target(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT id, username, is_admin, username_lc FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or is_admin_row(row):
        raise HTTPException(404, tr("support_thread_not_found"))
    return row


@app.get("/api/admin/support/threads/{user_id}")
def admin_support_thread(user_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    """The full dialog; opening it marks the user's messages as read."""
    with db() as conn:
        target = _support_target(conn, user_id)
        msgs = _support_thread(conn, user_id)
        conn.execute("UPDATE support_messages SET is_read = 1 WHERE user_id = ? AND sender_role = 'user' AND is_read = 0",
                     (user_id,))
    return {"user_id": user_id, "username": target["username"], "messages": msgs, "max_length": SUPPORT_ADMIN_MAX}


@app.post("/api/admin/support/threads/{user_id}/reply", status_code=201)
def admin_support_reply(user_id: int, body: SupportReplyIn, _admin: sqlite3.Row = Depends(admin_user)):
    text, removed = _support_text(body.body)
    if not text:
        raise HTTPException(400, tr("support_empty"))
    with db() as conn:
        _support_target(conn, user_id)
        cur = conn.execute("INSERT INTO support_messages (user_id, sender_role, body, is_read, created_at) "
                           "VALUES (?, 'admin', ?, 0, ?)", (user_id, text, _iso(_utcnow())))
        conn.execute("UPDATE support_messages SET is_read = 1 WHERE user_id = ? AND sender_role = 'user' AND is_read = 0",
                     (user_id,))
        row = conn.execute("SELECT * FROM support_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {**_support_row(row), "pii_removed_on_server": removed}


@app.delete("/api/admin/support/threads/{user_id}")
def admin_support_delete(user_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        n = conn.execute("DELETE FROM support_messages WHERE user_id = ?", (user_id,)).rowcount
    if not n:
        raise HTTPException(404, tr("support_thread_not_found"))
    return {"deleted": n}


# ================================================================ SOS: Paws («SOS: Хвостатые»)
# ---------------------------------------------------------------- GeoIP (in memory only)
_geo_reader = None
_geo_checked = False


def geo_reader():
    global _geo_reader, _geo_checked
    if not _geo_checked:
        _geo_checked = True
        if maxminddb is not None and os.path.exists(GEOIP_PATH):
            try:
                _geo_reader = maxminddb.open_database(GEOIP_PATH, maxminddb.MODE_MMAP)
            except (OSError, ValueError):
                _geo_reader = None
    return _geo_reader


def region_for_ip(ip: str) -> str | None:
    reader = geo_reader()
    if reader is None or not ip:
        return None
    try:
        return region_from_record(reader.get(ip))
    except ValueError:              # malformed address
        return None


@app.get("/api/geo/detect")
def geo_detect(request: Request):
    """Suggest the visitor's region. The IP (nginx passes it only to this endpoint) is looked up in
    the local DB-IP database in RAM and dropped at once: it is never stored or logged."""
    ip = request.headers.get("x-real-ip", "")
    region = region_for_ip(ip)
    del ip
    return {"region": region, "available": geo_reader() is not None}


# ---------------------------------------------------------------- helpers
def _now_iso() -> str:
    return _iso(_utcnow())


def _key_hash(kind: str, value: str) -> str:
    salt = (ANALYTICS_SALT or JWT_SECRET).encode()
    return hmac.new(salt, f"{kind}:{value.strip().lower()}".encode(), hashlib.sha256).hexdigest()


def mail_allowed(email: str, ip: str | None = None) -> bool:
    """≤ MAIL_LIMIT e-mails per address and per IP within MAIL_WINDOW. Only HMAC hashes are kept."""
    keys = [_key_hash("to", email)] + ([_key_hash("ip", ip)] if ip else [])
    since = _iso(_utcnow() - MAIL_WINDOW)
    with db() as conn:
        for k in keys:
            n = conn.execute("SELECT COUNT(*) FROM mail_events WHERE key_hash = ? AND created_at >= ?",
                             (k, since)).fetchone()[0]
            if n >= MAIL_LIMIT:
                return False
        now = _now_iso()
        conn.executemany("INSERT INTO mail_events (key_hash, created_at) VALUES (?, ?)", [(k, now) for k in keys])
    return True


def alert_files(r) -> list[str]:
    """Every photo file of an alert: its own photos AND the rescue-report photos."""
    return photos.names_of(r["photos_json"]) + photos.names_of(r["report_photos_json"])


def delete_alerts(where: str, args: tuple) -> tuple[int, int]:
    """Delete SOS alerts matching `where` together with all their photo files. Returns (alerts, files)."""
    with db() as conn:
        rows = conn.execute(f"SELECT id, photos_json, report_photos_json FROM sos_alerts WHERE {where}", args).fetchall()
        if rows:
            conn.execute(f"DELETE FROM sos_alerts WHERE id IN ({','.join('?' * len(rows))})", [r["id"] for r in rows])
    files = photos.delete_files([n for r in rows for n in alert_files(r)])
    return len(rows), files


# Closed alerts with a rescue photo report form the public archive («💚 Rescue photo reports»):
# no contact (wiped on closing), names/IINs/phones scrubbed, photos EXIF-free. Like active alerts they
# are never removed automatically — only by the administrator or when the owning account is deleted.
ARCHIVED = "status = 'resolved' AND report_text != '' AND moderation IN ('ok', 'unchecked')"


def wipe_closed_contacts(conn: sqlite3.Connection) -> int:
    """Zero-PII guarantee: a closed alert never keeps the author's contact in the database."""
    return conn.execute("UPDATE sos_alerts SET contact_info = '' WHERE status != 'active' AND contact_info != ''").rowcount


def sos_cleanup() -> dict:
    """Hourly housekeeping. It NEVER deletes SOS alerts or reports (no time limit any more); it only
    re-wipes contacts of closed alerts, drops unconfirmed subscriptions (48 h), old mail-limit hashes
    (1 day) and photo files that belong to no record."""
    now = _utcnow()
    with db() as conn:
        wiped = wipe_closed_contacts(conn)
        # unconfirmed entries expire with their link: a self-subscription after 48 h, an administrator's
        # invitation after 7 days (no «I'm in» = no consent, so the address is not kept)
        where, args = _expired_pending_sql(now)
        # an administrator's invitation left unanswered for 7 days -> «expired» in the administrator's log
        pending = _remove_volunteers(conn, f"source = 'admin' AND {where}", args, "expired")
        pending += conn.execute(f"DELETE FROM sos_volunteers WHERE {where}", args).rowcount
        events = conn.execute("DELETE FROM mail_events WHERE created_at <= ?",
                              (_iso(now - dt.timedelta(days=1)),)).rowcount
        conn.execute("DELETE FROM contact_codes WHERE expires_at <= ?", (_iso(now),))   # 15-minute codes / links
        conn.execute("DELETE FROM pending_registrations WHERE expires_at <= ?", (_iso(now),))   # unconfirmed sign-ups
        _reset_cleanup(conn)                     # password-reset links (15 min) and resend cooldowns
        conn.execute("DELETE FROM spam_alerts WHERE created_at < ?", (_iso(now - SPAM_ALERTS_KEEP),))
        conn.execute("DELETE FROM victories WHERE moderation = 'rejected' AND created_at < ?",
                     (_iso(now - REJECTED_VICTORIES_KEEP),))
        live = {n for r in conn.execute("SELECT photos_json, report_photos_json FROM sos_alerts") for n in alert_files(r)}
    orphans = photos.sweep_orphans(live)          # files left behind by a crash or a manual DB edit
    return {"photos": orphans, "pending": pending, "events": events, "contacts_wiped": wiped}


async def _cleanup_loop():
    while True:
        try:
            await run_in_threadpool(sos_cleanup)
        except Exception as e:  # noqa: BLE001 — keep the loop alive, log only the type
            print("sos-cleanup:", type(e).__name__, flush=True)
        await asyncio.sleep(3600)


def _region_names(code: str) -> tuple:
    return REGIONS.get(code, (code, code, code))


def _unsubscribe_url(token: str) -> str:
    return f"{mailer.SITE}/api/sos/unsubscribe?token={token}"


def _public_alert(r: sqlite3.Row, viewer, closer: bool | None = None) -> dict:
    if closer is None:
        closer = is_closer(viewer)
    is_admin = is_admin_row(viewer)
    mine = viewer is not None and r["user_id"] == viewer["id"]
    return {
        "id": r["id"], "region": r["region"], "category": r["category"], "landmark": r["landmark"],
        "description": r["description"], "status": r["status"], "created_at": r["created_at"],
        # contacts are shown only to signed-in users (and e-mailed to verified volunteers), only while active
        # a closed alert never carries a contact (wiped in the DB on closing AND never put into the answer)
        "contact_info": (r["contact_info"] or None) if viewer is not None and r["status"] == "active" else None,
        "contact_hidden": viewer is None and r["status"] == "active",
        "photos": [f"/api/sos/photos/{n}" for n in photos.existing(photos.names_of(r["photos_json"]))],
        # closing is possible only with a rescue photo report — any signed-in user (author, volunteer, admin)
        # …and only by confirmed volunteers / shelters from the registry (or the administrator)
        "mine": mine, "can_report": closer and r["status"] == "active",
        "report": {
            "text": r["report_text"], "resolved_at": r["resolved_at"],
            "photos": [f"/api/sos/photos/{n}" for n in photos.existing(photos.names_of(r["report_photos_json"]))],
            "by_author": r["report_user_id"] is not None and r["report_user_id"] == r["user_id"],
        } if r["status"] == "resolved" and r["report_text"] else None,
        "can_delete": is_admin,
        "moderation": r["moderation"] if (mine or is_admin) else None,
    }


# ---------------------------------------------------------------- broadcast
async def broadcast_alert(alert_id: int) -> dict:
    """E-mail (Resend) and, if configured, Telegram to verified volunteers of the alert's region.
    Zero-Log: only counts are printed."""
    with db() as conn:
        alert = conn.execute("SELECT * FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
        if alert is None or alert["moderation"] not in ("ok", "unchecked"):     # never mail a hidden / pending alert
            return {"email": 0, "telegram": 0}
        vols = conn.execute("SELECT id, channel, destination, unsubscribe_token, source, lang FROM sos_volunteers "
                            "WHERE region = ? AND is_verified = 1", (alert["region"],)).fetchall()
    data, region = dict(alert), _region_names(alert["region"])
    files = await run_in_threadpool(_alert_attachments, data.get("photos_json"))   # read once for all recipients
    sent = {"email": 0, "telegram": 0, "limited": 0, "tg_removed": 0, "tg_failed": 0}
    for v in vols:
        try:
            await _deliver(v, data, region, sent, files)
        except Exception as e:  # noqa: BLE001 — one bad recipient must never stop the broadcast
            print("sos-broadcast: error", type(e).__name__, flush=True)
    print("sos-broadcast:", " ".join(f"{k}={n}" for k, n in sent.items()), flush=True)
    return sent


def _alert_attachments(photos_json: str | None) -> list[dict]:
    """The alert's own photos (max 2) as INLINE Resend attachments (content_id sos1 / sos2, shown in the
    body via <img src="cid:sos1">): tiny in-memory copies — 640 px, JPEG q72, no EXIF/GPS (photos.email_copy).
    The 1280 px files on disk stay as they are for the card on the site."""
    out = []
    for i, name in enumerate(photos.existing(photos.names_of(photos_json))[:2], 1):
        with open(photos.photo_path(name), "rb") as f:
            small = photos.email_copy(f.read())
        out.append({"filename": f"sos{i}.jpg", "content": base64.b64encode(small).decode("ascii"),
                    "content_id": f"sos{i}"})
    return out


async def _deliver(v, data: dict, region: tuple, sent: dict, files: list[dict] | None = None) -> None:
    """One recipient of a broadcast (e-mail or Telegram)."""
    if v["channel"] == "email" and mailer.enabled():
        if not mail_allowed(v["destination"]):
            sent["limited"] += 1
            return
        unsub = _unsubscribe_url(v["unsubscribe_token"])
        subject, text, html_body = mailer.sos_email(data, region, unsub, attached=len(files or []))
        if (await mailer.send_email(v["destination"], subject, text, unsub, attachments=files,
                                    html_body=html_body))["ok"]:
            sent["email"] += 1
        await asyncio.sleep(0.6)          # Resend default limit: 2 requests / second
    elif v["channel"] == "telegram" and TELEGRAM_BOT_TOKEN:
        text, markup = telegram_bot.alert_message(data, v["lang"] or "ru", alert_url(data["id"]),
                                                  bool(photos.names_of(data.get("photos_json"))))
        status, resp = await telegram_bot.send(TELEGRAM_BOT_TOKEN, v["destination"], text, markup)
        if status == 200:
            sent["telegram"] += 1
        elif telegram_bot.is_gone(status, resp) and v["source"] == "self":
            # the volunteer blocked the bot / deleted the chat: drop the subscription, keep going
            with db() as conn:
                _remove_volunteers(conn, "id = ?", (v["id"],), "bot_blocked")
            sent["tg_removed"] += 1
        else:                       # shelters added by the admin are kept; the admin sees the failure count
            sent["tg_failed"] += 1
        await asyncio.sleep(0.05)   # Telegram: ≤ 30 messages / second


def alert_url(alert_id: int) -> str:
    """Link from an e-mail / Telegram message straight to the alert's own page on the website."""
    return f"{mailer.SITE}/#sos/signal/{int(alert_id)}"


# ---------------------------------------------------------------- Telegram bot (webhook)
class _TgStore:
    """Subscriptions of Telegram chats (channel='telegram', destination=str(chat_id), is_verified=1)."""

    @staticmethod
    def sos_paused() -> bool:
        """«SOS: Paws» under revision: the bot takes no new subscriptions (/stop keeps working)."""
        return sos_disabled()

    @staticmethod
    def subscribe(chat_id: str, region: str, lang: str) -> None:
        with db() as conn:
            # one self-made subscription per chat: choosing a region replaces the previous one
            conn.execute("DELETE FROM sos_volunteers WHERE channel = 'telegram' AND destination = ? AND source = 'self'",
                         (chat_id,))
            conn.execute("INSERT OR IGNORE INTO sos_volunteers (region, channel, destination, source, is_verified, "
                         "unsubscribe_token, created_at, lang) VALUES (?, 'telegram', ?, 'self', 1, ?, ?, ?)",
                         (region, chat_id, secrets.token_urlsafe(32), _now_iso(), lang))
            conn.execute("UPDATE sos_volunteers SET lang = ? WHERE channel = 'telegram' AND destination = ?", (lang, chat_id))

    @staticmethod
    def unsubscribe(chat_id: str) -> int:
        with db() as conn:
            return _remove_volunteers(conn, "channel = 'telegram' AND destination = ?", (chat_id,), "bot_stop")

    @staticmethod
    def status(chat_id: str):
        with db() as conn:
            r = conn.execute("SELECT region, lang FROM sos_volunteers WHERE channel = 'telegram' AND destination = ? "
                             "ORDER BY (source = 'self') DESC, id DESC LIMIT 1", (chat_id,)).fetchone()
        return (r["region"], r["lang"]) if r else None

    @staticmethod
    def verify_account(token: str, chat_id: str) -> str:
        return verify_telegram_link(token, chat_id)

    @staticmethod
    def verify_registration(token: str, chat_id: str) -> str:
        return confirm_registration_link(token, chat_id)

    @staticmethod
    def reset_link(chat_id: str) -> tuple[str, object]:
        return telegram_reset_link(chat_id)


async def _tg_process(update: dict) -> None:
    try:
        await telegram_bot.handle_update(update, TELEGRAM_BOT_TOKEN, _TgStore)
    except Exception as e:  # noqa: BLE001 — Zero-Log: the type only, never the update
        print("telegram: update error", type(e).__name__, flush=True)


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request, background: BackgroundTasks):
    """Telegram → us. Only requests carrying our secret token (set with setWebhook) are accepted."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(404, tr("sos_not_found"))
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not hmac.compare_digest(got.encode(), TELEGRAM_WEBHOOK_SECRET.encode()):
        raise HTTPException(403, "Forbidden")
    try:
        update = await request.json()
    except ValueError:
        return {"ok": True}                 # malformed: acknowledge so Telegram does not retry forever
    if isinstance(update, dict):
        background.add_task(_tg_process, update)    # answer Telegram at once, work afterwards
    return {"ok": True}


# ---------------------------------------------------------------- public endpoints
@app.get("/api/sos/config")
def sos_config():
    return {"regions": regions_list(), "categories": list(SOS_CATEGORIES),
            "email": mailer.enabled(), "telegram": bool(TELEGRAM_BOT_TOKEN),
            "telegram_bot": TELEGRAM_BOT_USERNAME if TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET else "",
            "sos_disabled": sos_disabled()}


@app.get("/api/sos/{alert_id:int}")
@app.get("/api/sos/alert/{alert_id}")
def sos_one(alert_id: int, request: Request):
    """One alert (active or in the rescue archive) — the page #sos/signal/{id} or #sos/report/{id} and the
    target of the links in e-mails / Telegram. The contact goes ONLY to a signed-in viewer and ONLY while the
    alert is active; a closed record has no contact at all (wiped in the DB on closing, never in the answer)."""
    with db() as conn:
        r = conn.execute(f"SELECT * FROM sos_alerts WHERE id = ? AND ((status = 'active' AND moderation IN ('ok', 'unchecked')) OR ({ARCHIVED}))",
                         (alert_id,)).fetchone()
    if r is None:
        raise HTTPException(404, tr("sos_not_found"))
    return _public_alert(r, optional_user(request))


SOS_PAGE = 30


@app.get("/api/sos")
def sos_list(request: Request, region: str = "", view: str = "active",
             before: str = Query("", max_length=40), before_id: int = 0):
    """view=active — animals that need help; view=reports — the «Before → After» archive of rescue
    photo reports. Nothing expires, so both feeds are paged: newest first, keyset cursor = the last
    card's (created_at | resolved_at, id)."""
    viewer = optional_user(request)
    if view not in ("active", "reports"):
        raise HTTPException(400, tr("sos_not_found"))
    key = "created_at" if view == "active" else "resolved_at"
    q = "SELECT * FROM sos_alerts WHERE " + ("status = 'active' AND moderation IN ('ok', 'unchecked')" if view == "active" else ARCHIVED)
    args: list = []
    order, limit = f"{key} DESC, id DESC", SOS_PAGE
    if before:          # the id breaks ties between records from the same second
        before = before.replace(" ", "+")             # an unencoded «+00:00» arrives as « 00:00»
        q += f" AND ({key} < ? OR ({key} = ? AND id < ?))"
        args += [before, before, before_id]
    if region:
        if region not in REGIONS:
            raise HTTPException(400, tr("sos_region"))
        q += " AND region = ?"
        args.append(region)
    with db() as conn:
        rows = conn.execute(f"{q} ORDER BY {order} LIMIT {limit}", args).fetchall()
    closer = is_closer(viewer)                        # one registry lookup for the whole page
    return [_public_alert(r, viewer, closer) for r in rows]


class SosIn(BaseModel):
    region: str = Field(max_length=8)
    category: str = Field(max_length=16)
    landmark: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=1000)
    contact_info: str = Field(min_length=5, max_length=100)
    consent: bool = False
    photos: list[str] = Field(default_factory=list, max_length=photos.MAX_PHOTOS + 1)   # data: URLs


@app.post("/api/sos", status_code=201)
async def sos_create(item: SosIn, background: BackgroundTasks, user: sqlite3.Row = Depends(active_user)):
    """The administrator: published at once (201). Anyone else: local heuristics (obvious junk -> 422 at once), then the
    alert is SAVED as «pending» and the answer is 202 {id, status, queued}; the AI check (≤ 300 s, the patient queue
    included) runs in the background: ok / unsure -> published and mailed to volunteers; spam -> hidden + an alert in
    ME; the AI unavailable for 300 s -> published «unchecked» (or premoderation if the heuristics saw soft signals)."""
    await run_in_threadpool(sos_guard, user)          # «under revision»: the administrator only
    if not contact_ok(user):                          # a confirmed e-mail / Telegram, as for the AI and the chat
        raise CodedError(403, "contact_required", tr("sos_contact_required"))
    if item.consent is not True:
        raise HTTPException(400, tr("sos_consent"))
    if item.region not in REGIONS:
        raise HTTPException(400, tr("sos_region"))
    if item.category not in SOS_CATEGORIES:
        raise HTTPException(400, tr("sos_category"))
    contact = " ".join(item.contact_info.split())
    if not CONTACT_RE.fullmatch(contact):
        raise HTTPException(400, tr("sos_contact"))
    description, _ = scrub_pii(item.description.strip())     # names / IINs out of the public text
    landmark = " ".join(item.landmark.split())
    admin = is_admin_row(user)
    lang = LANG.get()
    # photos are validated and re-encoded (EXIF/GPS wiped) BEFORE anything is stored
    if len(item.photos) > photos.MAX_PHOTOS:
        raise HTTPException(400, tr("sos_photo_count", n=photos.MAX_PHOTOS))
    if not admin:
        if await run_in_threadpool(_sos_today, user["id"]) >= SOS_PER_DAY:     # the daily limit first: no AI spent
            raise HTTPException(429, tr("sos_limit", n=SOS_PER_DAY))
        body = "\n".join((landmark, description))
        prev = await run_in_threadpool(_recent_texts, "sos", user["id"])
        chk = moderation.check(body, prev)
        if chk.hard:                                  # the contact never goes into the alert log
            await run_in_threadpool(_spam_alert, "sos", user["id"], "heuristic", chk.hard, "",
                                    moderation.ai_text(landmark, description))
            return _rejected("sos", chk.hard)

    def decode():
        try:
            return [photos.clean_photo(photos.decode_data_url(p)) for p in item.photos]
        except photos.PhotoError as e:
            raise HTTPException(400, tr(str(e)))

    cleaned = await run_in_threadpool(decode)

    def store() -> int:
        now = _utcnow()
        with db() as conn:
            if not admin and _sos_attempts(conn, user["id"]) >= SOS_PER_DAY:
                raise HTTPException(429, tr("sos_limit", n=SOS_PER_DAY))
            alert_id = conn.execute(
                "INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, "
                "created_at, expires_at, moderation) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, '', ?)",   # '' = no expiry
                (user["id"], item.region, item.category, landmark, description, contact, _iso(now),
                 "ok" if admin else "pending")).lastrowid
        if cleaned:
            try:
                names = photos.save_photos(alert_id, cleaned)
            except OSError:
                delete_alerts("id = ?", (alert_id,))
                photos.delete_files([f"{alert_id}_{i}.jpg" for i in range(1, photos.MAX_PHOTOS + 1)])
                raise HTTPException(500, tr("sos_photo_invalid"))
            with db() as conn:
                conn.execute("UPDATE sos_alerts SET photos_json = ? WHERE id = ?", (json.dumps(names), alert_id))
        return alert_id

    alert_id = await run_in_threadpool(store)
    if not admin:
        background.add_task(sos_moderate, alert_id, lang)       # after the answer: the client polls /api/sos/status
        return JSONResponse({"id": alert_id, "status": "pending", "queued": gemini.is_queue_busy()}, status_code=202)
    with db() as conn:
        row = conn.execute("SELECT * FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    if not sos_disabled():           # «under revision»: the administrator's test alerts are not mailed to volunteers
        background.add_task(broadcast_alert, alert_id)    # published even if e-mail is not configured
    return _public_alert(row, user)


@app.get("/api/sos/status/{alert_id}")
def sos_status(alert_id: int, user: sqlite3.Row = Depends(current_user)):
    """The author (or the administrator) follows the check of a new alert: pending | ok | unchecked | hidden,
    queued — every Gemini key rests now and the check waits in the queue; review — premoderation by the administrator.
    Anyone else -> 404 (whether the alert exists is not revealed)."""
    with db() as conn:
        r = conn.execute("SELECT user_id, moderation FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    if r is None or (r["user_id"] != user["id"] and not is_admin_row(user)):
        raise HTTPException(404, tr("sos_not_found"))
    status = r["moderation"]
    checking = status == "pending" and alert_id in _MOD_INFLIGHT
    out = {"id": alert_id, "status": status, "queued": checking and gemini.is_queue_busy(),
           "review": status == "pending" and not checking}
    if status == "hidden":
        out["detail"] = tr("content_rejected_sos")
    return out


@app.get("/api/sos/photos/{filename}")
def sos_photo(filename: str):
    """Serve a photo of an active alert or of the rescue archive. The name must match
    «<id>_[r]<1|2>.jpg» exactly (no paths, no «..»), and the photo must belong to that record."""
    path = photos.photo_path(filename)
    if path is None:
        raise HTTPException(404, tr("sos_not_found"))
    alert_id = int(photos.NAME_RE.fullmatch(filename).group(1))
    with db() as conn:
        row = conn.execute("SELECT photos_json, report_photos_json FROM sos_alerts WHERE id = ? "
                           f"AND ((status = 'active' AND moderation IN ('ok', 'unchecked')) OR ({ARCHIVED}))", (alert_id,)).fetchone()
    if row is None or filename not in alert_files(row) or not os.path.isfile(path):
        raise HTTPException(404, tr("sos_not_found"))
    return FileResponse(path, media_type="image/jpeg", headers={
        "Cache-Control": "public, max-age=3600",          # short: an admin may remove a record at any time
        "Content-Disposition": f'inline; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
    })


@app.delete("/api/admin/sos/{alert_id}")
def admin_sos_delete_alert(alert_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    alerts, files = delete_alerts("id = ?", (alert_id,))
    if not alerts:
        raise HTTPException(404, tr("sos_not_found"))
    return {"deleted": True, "photos_deleted": files}


@app.delete("/api/admin/sos/{alert_id}/report")
def admin_sos_delete_report(alert_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    """Remove an incorrect record from the rescue archive with ALL its photo files (the alert's own
    and the report's). The contact is already gone, so the alert cannot be reopened."""
    reports, files = delete_alerts(f"id = ? AND {ARCHIVED}", (alert_id,))
    if not reports:
        raise HTTPException(404, tr("sos_not_found"))
    return {"deleted": True, "photos_deleted": files}


@app.post("/api/sos/{alert_id}/resolve")
def sos_resolve_removed(alert_id: int):
    """One-click «help given» is gone: an alert is closed only with a rescue photo report."""
    raise HTTPException(410, tr("sos_report_required"))


class ReportIn(BaseModel):
    text: str = Field(max_length=1000)
    photos: list[str] = Field(default_factory=list, max_length=photos.MAX_PHOTOS + 1)   # data: URLs


@app.post("/api/sos/{alert_id}/report")
def sos_report(alert_id: int, item: ReportIn, user: sqlite3.Row = Depends(active_user)):
    """Close an alert with a «rescue photo report»: 1–2 photos of the result (EXIF wiped, re-encoded)
    + a short text (≥ 10 characters, names/IINs/phones removed). The author's contact is WIPED from the
    database and the record joins the permanent rescue archive."""
    sos_guard(user)                                   # «under revision»: the administrator only
    if not is_closer(user):                           # only registry volunteers / shelters (or khalen)
        raise CodedError(403, "volunteer_required", tr("sos_volunteer_only"))
    if not item.photos:
        raise HTTPException(400, tr("sos_report_photo_required"))
    if len(item.photos) > photos.MAX_PHOTOS:
        raise HTTPException(400, tr("sos_photo_count", n=photos.MAX_PHOTOS))
    text = " ".join(item.text.split())
    if len(text) < 10:
        raise HTTPException(400, tr("sos_report_text"))
    text, _ = scrub_pii(text)
    with db() as conn:                                            # cheap checks before decoding images
        row = conn.execute("SELECT status, moderation FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    if row is None or row["moderation"] not in ("ok", "unchecked"):          # not public: nothing to close
        raise HTTPException(404, tr("sos_not_found"))
    if row["status"] != "active":
        raise HTTPException(409, tr("sos_report_closed"))
    try:
        cleaned = [photos.clean_photo(photos.decode_data_url(p)) for p in item.photos]
    except photos.PhotoError as e:
        raise HTTPException(400, tr(str(e)))
    now = _utcnow()
    with db() as conn:
        recent = conn.execute("SELECT COUNT(*) FROM sos_alerts WHERE report_user_id = ? AND resolved_at >= ?",
                              (user["id"], _iso(now - dt.timedelta(days=1)))).fetchone()[0]
        if recent >= SOS_REPORTS_PER_DAY and not is_admin_row(user):
            raise HTTPException(429, tr("sos_report_limit", n=SOS_REPORTS_PER_DAY))
        contact = (conn.execute("SELECT contact_info FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone() or [""])[0]
        # claim the alert atomically (of two simultaneous reports only one wins) and ERASE the contact
        # in the same transaction — a closed alert never keeps it, not even for a moment
        claimed = conn.execute(
            "UPDATE sos_alerts SET status = 'resolved', report_text = ?, report_user_id = ?, resolved_at = ?, "
            "contact_info = '' WHERE id = ? AND status = 'active'",
            (text, user["id"], _iso(now), alert_id)).rowcount
    if not claimed:
        raise HTTPException(409, tr("sos_report_closed"))
    try:
        names = photos.save_photos(alert_id, cleaned, prefix="r")
    except OSError:                                               # disk failure: reopen the alert as it was
        with db() as conn:
            conn.execute("UPDATE sos_alerts SET status = 'active', report_text = '', report_user_id = NULL, "
                         "resolved_at = NULL, contact_info = ? WHERE id = ?", (contact, alert_id))
        photos.delete_files([f"{alert_id}_r{i}.jpg" for i in range(1, photos.MAX_PHOTOS + 1)])
        raise HTTPException(500, tr("sos_photo_invalid"))
    with db() as conn:
        conn.execute("UPDATE sos_alerts SET report_photos_json = ? WHERE id = ?", (json.dumps(names), alert_id))
        row = conn.execute("SELECT * FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()
    return _public_alert(row, user)


class SubscribeIn(BaseModel):
    region: str = Field(max_length=8)
    email: str = Field(max_length=254)
    consent: bool = False


@app.post("/api/sos/subscribe", status_code=202)
async def sos_subscribe(body: SubscribeIn, request: Request):
    """E-mail subscription with double opt-in. The answer is the same whether the address is new,
    pending or already confirmed, so it cannot be used to probe who is subscribed."""
    sos_guard(optional_user(request))                 # «under revision»: no new subscriptions (except the admin)
    if body.consent is not True:
        raise HTTPException(400, tr("sos_consent"))
    if body.region not in REGIONS:
        raise HTTPException(400, tr("sos_region"))
    email = body.email.strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, tr("sos_email"))
    if not mailer.enabled():
        raise HTTPException(503, tr("sos_mail_off"))
    ip = request.headers.get("x-real-ip", "")

    def prepare():
        with db() as conn:
            row = conn.execute("SELECT * FROM sos_volunteers WHERE channel = 'email' AND destination = ? AND region = ?",
                               (email, body.region)).fetchone()
            if row is not None and row["is_verified"]:
                return None
            token, unsub = secrets.token_urlsafe(32), (row["unsubscribe_token"] if row else secrets.token_urlsafe(32))
            if row is None:
                conn.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, "
                             "verify_token, unsubscribe_token, created_at) VALUES (?, 'email', ?, 'self', 0, ?, ?, ?)",
                             (body.region, email, token, unsub, _now_iso()))
            else:
                conn.execute("UPDATE sos_volunteers SET verify_token = ?, created_at = ? WHERE id = ?",
                             (token, _now_iso(), row["id"]))
            return token, unsub

    tokens = await run_in_threadpool(prepare)
    if tokens is not None:
        if not await run_in_threadpool(mail_allowed, email, ip):
            del ip
            raise HTTPException(429, tr("sos_mail_limit"))
        verify_url = f"{mailer.SITE}/api/sos/verify?token={tokens[0]}"
        unsub_url = _unsubscribe_url(tokens[1])
        subject, text = mailer.verify_email(_region_names(body.region), verify_url, unsub_url)
        await mailer.send_email(email, subject, text, unsub_url)
    del ip
    return {"ok": True}


@app.get("/api/sos/verify")
def sos_verify(token: str = ""):
    if sos_disabled():               # «under revision»: a pending subscription is not activated (the link stays valid)
        return RedirectResponse("/?sos=paused#sos", status_code=303)
    where, args = _expired_pending_sql(_utcnow())
    with db() as conn:
        # the link works only within its lifetime (48 h self-subscription / 7 days invitation), even before cleanup ran
        row = conn.execute(f"SELECT id FROM sos_volunteers WHERE verify_token = ? AND is_verified = 0 AND NOT ({where})",
                           (token, *args)).fetchone() if token else None
        if row:
            conn.execute("UPDATE sos_volunteers SET is_verified = 1, verify_token = NULL WHERE id = ?", (row["id"],))
    return RedirectResponse(f"/?sos={'verified' if row else 'invalid'}#sos", status_code=303)


def _mask_contact(channel: str, destination: str) -> str:
    """The only trace of an unsubscribed address the administrator keeps: first 2 characters of the
    e-mail + its domain (al***@mail.ru); for Telegram the last 3 digits of the chat id (Telegram ***148)."""
    if channel != "email":
        tail = re.sub(r"\D", "", destination)[-3:]
        return f"Telegram ***{tail}" if tail else "Telegram ***"
    name, _, domain = destination.partition("@")
    return f"{name[:2]}***@{domain}" if domain else "***"


# reason in the log -> status shown to the administrator
UNSUB_STATUS = {"link": "declined", "bot_stop": "declined", "bot_blocked": "bot_blocked", "expired": "expired"}


def _remove_volunteers(conn: sqlite3.Connection, where: str, args: tuple, reason: str) -> int:
    """Unsubscribe: the open e-mail / Telegram id is deleted from the registry at once; the administrator's
    log keeps only the label (if the administrator set one) or a masked mark, region, source and date.
    `where` is a fixed SQL fragment from this module (values only as ? parameters)."""
    rows = conn.execute("SELECT region, channel, destination, label, source FROM sos_volunteers WHERE " + where,
                        args).fetchall()
    now = _now_iso()
    for r in rows:
        conn.execute("INSERT INTO sos_unsubscribed (region, channel, source, label, masked, reason, unsubscribed_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (r["region"], r["channel"], r["source"], r["label"] or "",
                      "" if r["label"] else _mask_contact(r["channel"], r["destination"]), reason, now))
    return conn.execute("DELETE FROM sos_volunteers WHERE " + where, args).rowcount


def _unsubscribe(token: str) -> bool:
    if not token:
        return False
    with db() as conn:
        return _remove_volunteers(conn, "unsubscribe_token = ?", (token,), "link") > 0


@app.get("/api/sos/unsubscribe")
def sos_unsubscribe(token: str = ""):
    _unsubscribe(token)
    return RedirectResponse("/?sos=unsubscribed#sos", status_code=303)


@app.post("/api/sos/unsubscribe")
def sos_unsubscribe_one_click(token: str = ""):
    """RFC 8058 one-click unsubscribe (List-Unsubscribe-Post) used by mail clients."""
    _unsubscribe(token)
    return {"unsubscribed": True}


# ---------------------------------------------------------------- admin: volunteers & shelters
def _mask_email(addr: str) -> str:
    name, _, domain = addr.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


@app.get("/api/admin/sos/volunteers")
def admin_sos_volunteers(_admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        rows = conn.execute("SELECT * FROM sos_volunteers ORDER BY region, source DESC, created_at DESC").fetchall()
        alerts = conn.execute("SELECT region, COUNT(*) AS n FROM sos_alerts WHERE status = 'active' AND moderation IN ('ok', 'unchecked') "
                              "GROUP BY region").fetchall()
    stats: dict[str, dict] = {}
    for r in rows:
        s = stats.setdefault(r["region"], {"region": r["region"], "verified": 0, "pending": 0, "shelters": 0, "alerts": 0})
        s["shelters" if r["source"] == "admin" else ("verified" if r["is_verified"] else "pending")] += 1
    for a in alerts:
        stats.setdefault(a["region"], {"region": a["region"], "verified": 0, "pending": 0, "shelters": 0, "alerts": 0})["alerts"] = a["n"]
    items = [{"id": r["id"], "region": r["region"], "channel": r["channel"], "label": r["label"],
              # shelters added by the admin are organisations; self-subscribed volunteers are masked
              "destination": r["destination"] if r["source"] == "admin"
              else (f"Telegram ···{r['destination'][-3:]}" if r["channel"] == "telegram" else _mask_email(r["destination"])),
              "source": r["source"], "is_verified": bool(r["is_verified"]), "created_at": r["created_at"]} for r in rows]
    with db() as conn:
        gone = [{**dict(r), "status": UNSUB_STATUS.get(r["reason"], "declined")}
                for r in conn.execute("SELECT id, region, channel, source, label, masked, reason, unsubscribed_at "
                                      "FROM sos_unsubscribed ORDER BY unsubscribed_at DESC, id DESC LIMIT 500")]
    return {"stats": sorted(stats.values(), key=lambda s: s["region"]), "items": items, "unsubscribed": gone,
            "email": mailer.enabled(), "telegram": bool(TELEGRAM_BOT_TOKEN)}


@app.delete("/api/admin/sos/unsubscribed/{rec_id}")
def admin_sos_unsub_clear(rec_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    """«Clear record» in the log of unsubscribed volunteers / shelters."""
    with db() as conn:
        if conn.execute("DELETE FROM sos_unsubscribed WHERE id = ?", (rec_id,)).rowcount == 0:
            raise HTTPException(404, tr("sos_not_found"))
    return {"deleted": True}


class VolunteerIn(BaseModel):
    region: str = Field(max_length=8)
    channel: str = Field(default="email", max_length=10)
    destination: str = Field(max_length=254)
    label: str = Field(default="", max_length=120)


@app.post("/api/admin/sos/volunteers", status_code=201)
async def admin_sos_add(body: VolunteerIn, _admin: sqlite3.Row = Depends(admin_user)):
    """A shelter / volunteer added by the administrator.
    * e-mail: a personal invitation from the founder (mailer.invite_email); alerts start only after
      «I'm in» (double opt-in), one-click unsubscribe in every e-mail. The administrator's word is
      enough for the RIGHT TO CLOSE alerts: whoever proves this address by registering gets it at once.
    * Telegram (chat id / @username of a shelter): as before — the bot cannot write first to a chat
      that never started it, so the entry is active right away."""
    if body.region not in REGIONS:
        raise HTTPException(400, tr("sos_region"))
    dest = body.destination.strip()
    if body.channel == "email":
        dest = dest.lower()
        if not EMAIL_RE.fullmatch(dest):
            raise HTTPException(400, tr("sos_email"))
    elif body.channel == "telegram":
        if not re.fullmatch(r"-?\d{5,20}|@[A-Za-z0-9_]{4,32}", dest):
            raise HTTPException(400, tr("sos_contact"))
    else:
        raise HTTPException(400, tr("sos_contact"))
    invite = body.channel == "email"
    verify_token = secrets.token_urlsafe(32) if invite else None
    unsub = secrets.token_urlsafe(32)
    label = " ".join(body.label.split())[:120]
    where, args = _expired_pending_sql(_utcnow())
    try:
        with db() as conn:
            # an expired, never-confirmed entry for this address may be invited again right away
            _remove_volunteers(conn, f"source = 'admin' AND channel = ? AND destination = ? AND {where}",
                               (body.channel, dest, *args), "expired")
            conn.execute(f"DELETE FROM sos_volunteers WHERE channel = ? AND destination = ? AND {where}",
                         (body.channel, dest, *args))
            vid = conn.execute("INSERT INTO sos_volunteers (region, channel, destination, label, source, is_verified, "
                               "verify_token, unsubscribe_token, created_at) VALUES (?, ?, ?, ?, 'admin', ?, ?, ?, ?)",
                               (body.region, body.channel, dest, label, 0 if invite else 1, verify_token, unsub,
                                _now_iso())).lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(409, tr("sos_duplicate"))
    invited = False
    if invite and mailer.enabled() and await run_in_threadpool(mail_allowed, dest):
        subject, text = mailer.invite_email(_region_names(body.region), label,      # plain text, admin's language
                                            f"{mailer.SITE}/api/sos/verify?token={verify_token}",
                                            _unsubscribe_url(unsub), LANG.get())
        invited = (await mailer.send_email(dest, subject, text, _unsubscribe_url(unsub)))["ok"]
    return {"id": vid, "invited": invited, "pending": invite}


@app.delete("/api/admin/sos/volunteers/{vol_id}")
def admin_sos_delete(vol_id: int, _admin: sqlite3.Row = Depends(admin_user)):
    with db() as conn:
        if conn.execute("DELETE FROM sos_volunteers WHERE id = ?", (vol_id,)).rowcount == 0:
            raise HTTPException(404, tr("sos_not_found"))
    return {"deleted": True}


class TestMailIn(BaseModel):
    to: str = Field(max_length=254)


@app.post("/api/admin/sos/test-email")
async def admin_test_email(body: TestMailIn, _admin: sqlite3.Row = Depends(admin_user)):
    to = body.to.strip().lower()
    if not EMAIL_RE.fullmatch(to):
        raise HTTPException(400, tr("sos_email"))
    if not mailer.enabled():
        raise HTTPException(503, tr("sos_mail_off"))
    if not await run_in_threadpool(mail_allowed, to):
        raise HTTPException(429, tr("sos_mail_limit"))
    subject, text = mailer.test_email()
    res = await mailer.send_email(to, subject, text)
    if not res["ok"]:
        raise HTTPException(502, tr("sos_mail_failed", status=res["status"] or "—"))
    return {"ok": True, "id": res["id"], "status": res["status"]}
