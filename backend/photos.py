"""SOS photos: strict validation, EXIF/GPS wipe and storage.

The browser already redraws every photo through <canvas> (which drops all metadata); the server
does it again here as a second line of defence: magic bytes, format and pixel-count checks
(decompression bombs), orientation applied, then a fresh JPEG is encoded WITHOUT exif/icc/xmp."""
import base64
import binascii
import io
import json
import os
import re
import time

from PIL import Image, ImageOps

# Photos always live NEXT TO the database in use: a test run on a throw-away DB can never see (or
# «sweep as orphans») the production photos. SOS_PHOTO_DIR overrides it explicitly.
_DB_PATH = os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")
PHOTO_DIR = os.environ.get("SOS_PHOTO_DIR") or os.path.join(os.path.dirname(os.path.abspath(_DB_PATH)), "sos_photos")
MAX_PHOTOS = 2
MAX_BYTES = 2 * 1024 * 1024          # per file, after base64 decoding
MAX_PIXELS = 25_000_000              # 25 MP: anything bigger is refused before decoding
MAX_SIDE = 1280
JPEG_QUALITY = 82
# «<alert id>_<1|2>.jpg» — photos of the alert; «<alert id>_r<1|2>.jpg» — photos of the rescue report
NAME_RE = re.compile(r"(\d{1,10})_(r?)([12])\.jpg")
ALLOWED = {"JPEG", "PNG", "WEBP"}

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own decompression-bomb guard (raises above 2x)


class PhotoError(ValueError):
    """Raised with a message key from messages.py."""


def _sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def decode_data_url(value: str) -> bytes:
    """Accepts «data:image/…;base64,…» or bare base64. Size is checked before decoding."""
    if not isinstance(value, str):
        raise PhotoError("sos_photo_invalid")
    payload = value.split(",", 1)[1] if value.startswith("data:") else value
    if len(payload) > (MAX_BYTES * 4) // 3 + 8:
        raise PhotoError("sos_photo_big")
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise PhotoError("sos_photo_invalid")
    if len(data) > MAX_BYTES:
        raise PhotoError("sos_photo_big")
    return data


def clean_photo(data: bytes) -> bytes:
    """Validate an uploaded image and return a metadata-free JPEG (≤ 1280 px on the long side)."""
    fmt = _sniff(data)
    if fmt is None:
        raise PhotoError("sos_photo_type")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED or probe.format != fmt:
                raise PhotoError("sos_photo_type")
            w, h = probe.size
            if w * h > MAX_PIXELS or w < 1 or h < 1:
                raise PhotoError("sos_photo_big")
            probe.verify()                                   # structural check, no decoding
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)               # keep the picture upright, then drop EXIF
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            clean = Image.new("RGB", img.size)               # fresh image: no info dict, no exif, no icc
            clean.paste(img)
            out = io.BytesIO()
            clean.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
            return out.getvalue()
    except PhotoError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise PhotoError("sos_photo_big")
    except Exception:  # noqa: BLE001 — any decoder failure means «not a valid image»
        raise PhotoError("sos_photo_invalid")


EMAIL_SIDE = 640
EMAIL_QUALITY = 72
EMAIL_MAX_BYTES = 100 * 1024         # hard ceiling per photo in an SOS e-mail (target 40–65 KB)


def email_copy(data: bytes) -> bytes:
    """A tiny in-memory JPEG copy of a stored photo for SOS e-mails: ≤ 640 px, quality 72, optimised,
    no EXIF/GPS/ICC. The 1280 px file on disk (the site's card) is untouched. A very detailed photo that
    still exceeds EMAIL_MAX_BYTES is stepped down (quality, then size) so a letter always stays light."""
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        img = img.convert("RGB")
        steps = [(EMAIL_SIDE, EMAIL_QUALITY), (EMAIL_SIDE, 62), (EMAIL_SIDE, 52), (520, 52), (420, 48), (320, 45)]
        out = b""
        for side, quality in steps:
            small = img.copy()
            small.thumbnail((side, side), Image.LANCZOS)
            clean = Image.new("RGB", small.size)         # fresh image: no info dict, no exif, no icc
            clean.paste(small)
            buf = io.BytesIO()
            clean.save(buf, "JPEG", quality=quality, optimize=True)
            out = buf.getvalue()
            if len(out) <= EMAIL_MAX_BYTES:
                break
        return out


def save_photos(alert_id: int, cleaned: list[bytes], prefix: str = "") -> list[str]:
    """prefix "" — alert photos, "r" — rescue-report photos."""
    os.makedirs(PHOTO_DIR, mode=0o700, exist_ok=True)     # only the service user; nginx never reads them
    names = []
    for idx, blob in enumerate(cleaned, start=1):
        name = f"{alert_id}_{prefix}{idx}.jpg"
        path = os.path.join(PHOTO_DIR, name)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        names.append(name)
    return names


def photo_path(name: str) -> str | None:
    """Absolute path for a valid photo name, or None (regex + no path separators = no traversal)."""
    if not NAME_RE.fullmatch(name or ""):
        return None
    path = os.path.join(PHOTO_DIR, name)
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(PHOTO_DIR):
        return None
    return path


def names_of(photos_json: str | None) -> list[str]:
    try:
        names = json.loads(photos_json or "[]")
    except ValueError:
        return []
    return [n for n in names if isinstance(n, str) and NAME_RE.fullmatch(n)]


def existing(names: list[str]) -> list[str]:
    """Only names whose file is on disk — a lost file must not show up as a broken image."""
    return [n for n in names if (p := photo_path(n)) and os.path.isfile(p)]


def delete_files(names: list[str]) -> int:
    removed = 0
    for n in names:
        p = photo_path(n)
        if p and os.path.exists(p):
            os.remove(p)
            removed += 1
    return removed


ORPHAN_AGE = 24 * 3600          # a file must be a day old before it can be swept


def sweep_orphans(live_names: set[str]) -> int:
    """Delete files on disk that belong to no record (e.g. after a crash). Only files older than a day:
    a record that is being created right now (or a DB mix-up) never loses its fresh photos."""
    if not os.path.isdir(PHOTO_DIR):
        return 0
    removed = 0
    cutoff = time.time() - ORPHAN_AGE
    for n in os.listdir(PHOTO_DIR):
        p = os.path.join(PHOTO_DIR, n)
        try:
            old = os.path.getmtime(p) < cutoff
        except OSError:
            continue
        if old and ((NAME_RE.fullmatch(n) and n not in live_names) or n.endswith(".tmp")):
            os.remove(os.path.join(PHOTO_DIR, n))
            removed += 1
    return removed
