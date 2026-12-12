"""Encrypted dialogue state of the /pilot-agent test bench (pure stdlib).

* The table ``pilot_sessions`` in khalen.db keeps ONLY ciphertext: no plain text, no key, no IP.
  The ``sid`` column holds SHA-256 of the browser's session id, not the id itself.
* The 32-byte ``session_key`` lives only in the browser's localStorage. It reaches the server with
  each request, is used in memory and is never written anywhere — without it a row is unreadable.
* Cipher: HMAC-SHA256 in counter mode as a keystream (XOR), then encrypt-then-MAC with
  HMAC-SHA256 over version || sid || nonce || ciphertext. Separate encryption / MAC subkeys are
  derived from the session key and the sid (HKDF-like, one HMAC step each).
* Rows are never removed automatically: only POST /api/pilot/clear deletes one.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import zlib

DB_PATH = os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")
MAGIC = b"PA1"                 # blob format version
NONCE_LEN = 16
TAG_LEN = 32
KEY_LEN = 32
MAX_BLOB = 1_500_000           # bytes of ciphertext per session
MAX_PLAIN = 8_000_000          # zip-bomb guard on decompression
SID_RE = re.compile(r"[A-Za-z0-9_-]{22,64}")
KEY_RE = re.compile(r"[A-Za-z0-9_-]{43}=?")

_init_lock = threading.Lock()
_ready = False


class StateError(Exception):
    """Wrong key, tampered or foreign blob."""


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_key() -> str:
    return b64u(secrets.token_bytes(KEY_LEN))


def new_sid() -> str:
    return b64u(secrets.token_bytes(18))           # 24 chars, 144 bits


def parse_key(text: str) -> bytes:
    if not isinstance(text, str) or not KEY_RE.fullmatch(text):
        raise StateError("bad key format")
    raw = base64.urlsafe_b64decode(text.rstrip("=") + "=")
    if len(raw) != KEY_LEN:
        raise StateError("bad key length")
    return raw


def valid_sid(sid) -> bool:
    return isinstance(sid, str) and bool(SID_RE.fullmatch(sid))


def sid_hash(sid: str) -> str:
    return hashlib.sha256(b"pilot-sid|" + sid.encode()).hexdigest()


def _subkeys(key: bytes, sid: str) -> tuple[bytes, bytes]:
    prk = hmac.new(key, b"khalen-pilot-agent/v1|" + sid.encode(), hashlib.sha256).digest()
    return (hmac.new(prk, b"enc\x01", hashlib.sha256).digest(),
            hmac.new(prk, b"mac\x02", hashlib.sha256).digest())


def _xor_stream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """HMAC-SHA256(enc_key, nonce || counter) blocks XORed with the data (counter mode)."""
    if not data:
        return b""
    blocks = (len(data) + 31) // 32
    stream = b"".join(hmac.new(enc_key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                      for i in range(blocks))[:len(data)]
    n = len(data)
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(n, "big")


def seal(key: bytes, sid: str, obj) -> bytes:
    plain = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)
    enc_key, mac_key = _subkeys(key, sid)
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = _xor_stream(enc_key, nonce, plain)
    tag = hmac.new(mac_key, MAGIC + sid.encode() + nonce + ct, hashlib.sha256).digest()
    blob = MAGIC + nonce + ct + tag
    if len(blob) > MAX_BLOB:
        raise StateError("state too large")
    return blob


def unseal(key: bytes, sid: str, blob: bytes):
    blob = bytes(blob)
    if len(blob) < len(MAGIC) + NONCE_LEN + TAG_LEN or not blob.startswith(MAGIC):
        raise StateError("bad blob")
    nonce = blob[len(MAGIC):len(MAGIC) + NONCE_LEN]
    ct, tag = blob[len(MAGIC) + NONCE_LEN:-TAG_LEN], blob[-TAG_LEN:]
    enc_key, mac_key = _subkeys(key, sid)
    want = hmac.new(mac_key, MAGIC + sid.encode() + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(want, tag):          # checked BEFORE any decryption
        raise StateError("integrity check failed")
    d = zlib.decompressobj()
    plain = d.decompress(_xor_stream(enc_key, nonce, ct), MAX_PLAIN)
    if d.unconsumed_tail:
        raise StateError("state too large")
    return json.loads(plain.decode("utf-8"))


# ---------------------------------------------------------------- SQLite
def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_db() -> None:
    global _ready
    if _ready:
        return
    with _init_lock:
        if _ready:
            return
        conn = _conn()
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS pilot_sessions ("
                         "sid TEXT PRIMARY KEY, blob BLOB NOT NULL, "
                         "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
            conn.commit()
        finally:
            conn.close()
        _ready = True


def load(sid: str, key: bytes):
    """The decrypted state, or None when the session does not exist. StateError on a wrong key."""
    init_db()
    conn = _conn()
    try:
        row = conn.execute("SELECT blob FROM pilot_sessions WHERE sid = ?", (sid_hash(sid),)).fetchone()
    finally:
        conn.close()
    return None if row is None else unseal(key, sid, row[0])


def save(sid: str, key: bytes, state) -> int:
    init_db()
    blob = seal(key, sid, state)
    now = int(time.time())
    conn = _conn()
    try:
        with conn:
            conn.execute("INSERT INTO pilot_sessions (sid, blob, created_at, updated_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(sid) DO UPDATE SET blob = excluded.blob, updated_at = excluded.updated_at",
                         (sid_hash(sid), sqlite3.Binary(blob), now, now))
    finally:
        conn.close()
    return len(blob)


def delete(sid: str) -> bool:
    init_db()
    conn = _conn()
    try:
        with conn:
            return conn.execute("DELETE FROM pilot_sessions WHERE sid = ?", (sid_hash(sid),)).rowcount > 0
    finally:
        conn.close()
