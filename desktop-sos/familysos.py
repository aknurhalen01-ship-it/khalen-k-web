"""FamilySOS Desktop — Windows receiver for «Семейный SOS» (see API.md).

Threads:
  * main thread  — tkinter UI only; it never does network I/O and never blocks.
  * "sse"        — GET /api/family-sos/list, then the SSE stream /api/family-sos/events (auto-reconnect,
                   Last-Event-ID). Pushes events into `ui_queue`.
  * "ack-<id>"   — one short-lived thread per «Принято» (POST /api/family-sos/ack/{id}).
  * "list"       — one short-lived thread per history refresh.
  * pystray      — the tray icon's own message loop; its menu callbacks only put commands into `ui_queue`.
The UI thread drains `ui_queue` every 100 ms (root.after), so tkinter is touched from one thread only.
"""
from __future__ import annotations

import argparse
import codecs
import ctypes
import datetime as dt
import json
import logging
import logging.handlers
import math
import os
import queue
import struct
import sys
import tempfile
import threading
import time
import tkinter as tk
import wave
from tkinter import messagebox

import requests

try:
    import winsound
except ImportError:  # not Windows — the app still starts, just silently
    winsound = None
try:
    import winreg
except ImportError:
    winreg = None

import pystray
from PIL import Image, ImageDraw

APP_NAME = "FamilySOS"
APP_TITLE = "FamilySOS — семейный SOS"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULT_SERVER = "https://khalen-k.com"
DEFAULT_REPLIES = ["Уже еду", "Звоню", "Всё хорошо, понял"]
REPLY_MAX = 200
SSE_READ_TIMEOUT = 45          # s: the server pings every 15 s, so 45 s of silence = dead connection
HTTP_TIMEOUT = (10, 20)        # (connect, read) for /list and /ack
BACKOFF = [3, 5, 10, 20, 30, 60]

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), APP_NAME)
os.makedirs(DATA_DIR, exist_ok=True)

log = logging.getLogger(APP_NAME)


def setup_logging() -> None:
    h = logging.handlers.RotatingFileHandler(os.path.join(DATA_DIR, "familysos.log"), maxBytes=512_000,
                                             backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    if not FROZEN:
        log.addHandler(logging.StreamHandler())


# ------------------------------------------------------------------------------------------- config
class ConfigError(Exception):
    pass


def load_config(path: str | None = None) -> dict:
    path = path or os.path.join(APP_DIR, "config.json")
    if not os.path.exists(path):
        raise ConfigError(f"Не найден файл настроек:\n{path}\n\n"
                          "Скопируйте config.example.json в config.json и впишите токен приёмника.")
    try:
        with open(path, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"Не удалось прочитать {path}:\n{e}") from e
    token = str(cfg.get("receiver_token", "")).strip()
    if len(token) < 32:
        raise ConfigError(f"В {path} нет корректного receiver_token (нужно ≥ 32 символов).")
    replies = cfg.get("quick_replies") or DEFAULT_REPLIES
    return {
        "server_url": str(cfg.get("server_url") or DEFAULT_SERVER).rstrip("/"),
        "receiver_token": token,
        "quick_replies": [str(r)[:REPLY_MAX] for r in replies if str(r).strip()][:6],
        "sound": bool(cfg.get("sound", True)),
    }


# ------------------------------------------------------------------------------------------- API client
class AuthError(Exception):
    pass


class Api:
    def __init__(self, server_url: str, token: str):
        self.base = server_url
        self.session = requests.Session()
        self.session.headers.update({"X-Receiver-Token": token, "User-Agent": f"{APP_NAME}-Desktop/1.0"})

    def _check(self, r: requests.Response) -> None:
        if r.status_code in (401, 403):
            raise AuthError("токен приёмника отклонён сервером (403)")
        r.raise_for_status()

    def list(self) -> dict:
        r = self.session.get(f"{self.base}/api/family-sos/list", timeout=HTTP_TIMEOUT)
        self._check(r)
        return r.json()

    def history(self, group: str, tz_minutes: int) -> dict:
        r = self.session.get(f"{self.base}/api/family-sos/history", params={"group": group, "tz": tz_minutes},
                             timeout=(10, 60))
        self._check(r)
        return r.json()

    def ack(self, alert_id: int, reply: str) -> dict:
        body = {"reply": reply[:REPLY_MAX]} if reply.strip() else {}
        r = self.session.post(f"{self.base}/api/family-sos/ack/{int(alert_id)}", json=body, timeout=HTTP_TIMEOUT)
        self._check(r)
        return r.json()

    def events(self, last_id: int | None, stop: threading.Event):
        """Yield (event, id, data_dict) from the SSE stream until it ends, errors or `stop` is set."""
        headers = {"Accept": "text/event-stream", "Cache-Control": "no-cache", "Accept-Encoding": "identity"}
        if last_id:
            headers["Last-Event-ID"] = str(last_id)
        with self.session.get(f"{self.base}/api/family-sos/events", headers=headers, stream=True,
                              timeout=(10, SSE_READ_TIMEOUT)) as r:
            self._check(r)
            yield ("open", None, None)
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            buf = ""
            event, ev_id, data = "message", None, []
            # chunk_size=None: chunks are handed over the moment they arrive (no waiting for a full buffer)
            for chunk in r.iter_content(chunk_size=None):
                if stop.is_set():
                    return
                buf += decoder.decode(chunk)
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.rstrip("\r")
                    if line == "":                       # blank line = dispatch
                        if data:
                            try:
                                payload = json.loads("\n".join(data))
                            except ValueError:
                                payload = None
                            yield (event, ev_id, payload)
                        event, ev_id, data = "message", None, []
                    elif line.startswith(":"):
                        yield ("ping", None, None)
                    else:
                        field, _, value = line.partition(":")
                        value = value[1:] if value.startswith(" ") else value
                        if field == "event":
                            event = value
                        elif field == "data":
                            data.append(value)
                        elif field == "id":
                            ev_id = value


class SseWorker(threading.Thread):
    """Background receiver: /list on every (re)connect, then the SSE stream. Never touches tkinter."""

    def __init__(self, api: Api, out: queue.Queue, stop: threading.Event):
        super().__init__(name="sse", daemon=True)
        self.api, self.out, self.stop = api, out, stop
        self.last_id = 0
        self.wake = threading.Event()        # «Переподключиться» from the tray

    def run(self) -> None:
        attempt = 0
        while not self.stop.is_set():
            try:
                self.out.put(("status", "connecting", "Подключение…"))
                data = self.api.list()
                self.out.put(("list", data))
                ids = [a.get("id", 0) for a in data.get("alerts", [])]
                self.last_id = max([self.last_id, *ids])
                for event, ev_id, payload in self.api.events(self.last_id, self.stop):
                    if event == "open":
                        attempt = 0
                        self.out.put(("status", "online", "На связи"))
                    elif event == "sos" and isinstance(payload, dict):
                        if ev_id and ev_id.isdigit():
                            self.last_id = max(self.last_id, int(ev_id))
                        self.out.put(("sos", payload))
                    elif event == "ack" and isinstance(payload, dict):
                        self.out.put(("ack", payload))
                    if self.wake.is_set():
                        self.wake.clear()
                        break
                log.info("SSE stream ended, reconnecting")
                delay = 1
            except AuthError as e:
                log.error("%s", e)
                self.out.put(("status", "error", "Токен отклонён (403) — проверьте config.json"))
                delay = 120
            except Exception as e:                       # network down, timeout, 5xx, 429 …
                log.warning("connection problem: %s", e.__class__.__name__ + ": " + str(e)[:200])
                delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
                attempt += 1
                self.out.put(("status", "offline", f"Нет связи — повтор через {delay} с"))
            if self.wake.wait(delay):
                self.wake.clear()


# ------------------------------------------------------------------------------------------- sound
class Alarm:
    """Loud looping siren via winsound.PlaySound(SND_ASYNC | SND_LOOP): starts and stops instantly."""

    def __init__(self, enabled: bool):
        self.enabled = enabled and winsound is not None
        self.active = False
        self.path = os.path.join(DATA_DIR, "siren.wav")
        if self.enabled and not os.path.exists(self.path):
            self._make_wav()

    def _make_wav(self) -> None:
        rate, frames = 22050, bytearray()
        for i in range(int(rate * 1.2)):                 # 1.2 s: two-tone siren 880 / 1320 Hz
            t = i / rate
            f = 880 if (t % 0.6) < 0.3 else 1320
            frames += struct.pack("<h", int(32000 * math.sin(2 * math.pi * f * t)))
        with wave.open(self.path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(bytes(frames))

    def start(self) -> None:
        if self.active:
            return
        self.active = True
        if self.enabled:
            try:
                winsound.PlaySound(self.path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
            except RuntimeError:
                winsound.PlaySound("SystemHand", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_LOOP)

    def stop(self) -> None:
        self.active = False
        if winsound is not None:
            winsound.PlaySound(None, winsound.SND_PURGE)


# ------------------------------------------------------------------------------------------- autostart
def autostart_command() -> str:
    if FROZEN:
        return f'"{sys.executable}" --minimized'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw if os.path.exists(pyw) else sys.executable}" "{os.path.abspath(__file__)}" --minimized'


def autostart_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    if winreg is None:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


# ------------------------------------------------------------------------------------------- tray icon
STATUS_COLORS = {"online": "#22a447", "connecting": "#e0a106", "offline": "#d23b3b", "error": "#d23b3b",
                 "alarm": "#ff2020"}


def tray_image(state: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=STATUS_COLORS.get(state, "#888888"), outline="white", width=3)
    d.text((17, 22), "SOS", fill="white")
    return img


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    word = one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
    return f"{n} {word}"


def local_tz_minutes() -> int:
    off = dt.datetime.now().astimezone().utcoffset()
    return int(off.total_seconds() // 60) if off is not None else 300


def short_date(iso_date: str) -> str:
    try:
        return dt.date.fromisoformat(iso_date).strftime("%d.%m")
    except ValueError:
        return iso_date


def local_time(iso: str) -> str:
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        t = t.astimezone()
        today = dt.datetime.now().astimezone().date()
        return t.strftime("%H:%M:%S") if t.date() == today else t.strftime("%d.%m.%Y %H:%M")
    except (ValueError, AttributeError):
        return iso or "—"


# ------------------------------------------------------------------------------------------- UI
BG, CARD, FG, MUTED = "#f4f5f7", "#ffffff", "#1d1f23", "#6b7280"
RED, RED_DARK, GREEN = "#d92d20", "#b42318", "#1f8a3b"


class ScrollFrame(tk.Frame):
    """Vertical scroll container; children go into `.body`."""

    def __init__(self, master, **kw):
        super().__init__(master, bg=BG, **kw)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=BG)
        self.win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120), "units")


class App:
    def __init__(self, cfg: dict, start_hidden: bool, mute: bool):
        self.cfg = cfg
        self.q: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.api = Api(cfg["server_url"], cfg["receiver_token"])
        self.alarm = Alarm(cfg["sound"] and not mute)
        self.alerts: dict[int, dict] = {}       # id -> alert (history, newest 20 + live ones)
        self.unread: list[int] = []             # ids waiting for «Принято», oldest first
        self.current: int | None = None         # alert shown in the red panel
        self.sending: set[int] = set()
        self.conn_state, self.conn_text = "connecting", "Подключение…"
        self.view = "recent"                    # recent | month | week
        self.history: dict[str, dict] = {}      # group -> last /history answer
        self.history_loading: set[str] = set()
        self.expanded: dict[str, set] = {"month": set(), "week": set()}   # open group keys per view
        self.expanded_init: set[str] = set()

        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG)
        self.root.minsize(520, 480)
        self.root.geometry(self._centered(640, 720))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self._icon_photo = tk.PhotoImage(data=self._png_bytes(tray_image("online")))
            self.root.iconphoto(True, self._icon_photo)
        except tk.TclError:
            pass
        self._build()
        if start_hidden:
            self.root.withdraw()

        self.tray = pystray.Icon(APP_NAME, tray_image("connecting"), APP_TITLE, menu=self._tray_menu())
        threading.Thread(target=self.tray.run, name="tray", daemon=True).start()
        self.worker = SseWorker(self.api, self.q, self.stop)
        self.worker.start()
        self.root.after(100, self.pump)

    # --- helpers
    @staticmethod
    def _png_bytes(img: Image.Image) -> bytes:
        import base64
        import io
        b = io.BytesIO()
        img.save(b, "PNG")
        return base64.b64encode(b.getvalue())

    def _centered(self, w: int, h: int) -> str:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 80)
        return f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - 20)}"

    # --- layout
    def _build(self) -> None:
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=16, pady=(14, 6))
        self.dot = tk.Label(top, text="●", font=("Segoe UI", 14), bg=BG, fg=STATUS_COLORS["connecting"])
        self.dot.pack(side="left")
        self.status_lbl = tk.Label(top, text=self.conn_text, font=("Segoe UI", 11), bg=BG, fg=FG)
        self.status_lbl.pack(side="left", padx=(6, 0))
        self.autostart_var = tk.BooleanVar(value=autostart_enabled())
        tk.Checkbutton(top, text="Запускать вместе с Windows", variable=self.autostart_var, bg=BG,
                       activebackground=BG, font=("Segoe UI", 10), command=self.toggle_autostart).pack(side="right")

        # red alert panel (packed only while something is unread)
        self.panel = tk.Frame(self.root, bg=RED, padx=18, pady=16)
        tk.Label(self.panel, text="🆘 СИГНАЛ ОТ МАМЫ", font=("Segoe UI", 20, "bold"), bg=RED, fg="white",
                 anchor="w").pack(fill="x")
        self.p_time = tk.Label(self.panel, font=("Segoe UI", 12), bg=RED, fg="#ffe4e1", anchor="w")
        self.p_time.pack(fill="x", pady=(2, 8))
        self.p_note = tk.Label(self.panel, font=("Segoe UI", 18, "bold"), bg=RED, fg="white", justify="left",
                               anchor="w", wraplength=560)
        self.p_note.pack(fill="x")
        self.panel.bind("<Configure>", lambda e: self.p_note.configure(wraplength=max(200, e.width - 40)))
        self.p_more = tk.Label(self.panel, font=("Segoe UI", 10), bg=RED, fg="#ffe4e1", anchor="w")
        self.p_more.pack(fill="x", pady=(6, 0))

        quick = tk.Frame(self.panel, bg=RED)
        quick.pack(fill="x", pady=(12, 6))
        for text in self.cfg["quick_replies"]:
            tk.Button(quick, text=text, font=("Segoe UI", 11), bg="white", fg=RED_DARK, relief="flat",
                      padx=10, pady=4, cursor="hand2",
                      command=lambda t=text: self.do_ack(t)).pack(side="left", padx=(0, 8), pady=2)
        row = tk.Frame(self.panel, bg=RED)
        row.pack(fill="x", pady=(4, 0))
        self.reply_var = tk.StringVar()
        self.reply_var.trace_add("write", lambda *_: self.reply_var.get().__len__() > REPLY_MAX and
                                 self.reply_var.set(self.reply_var.get()[:REPLY_MAX]))
        self.entry = tk.Entry(row, textvariable=self.reply_var, font=("Segoe UI", 12), relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda e: self.do_ack(self.reply_var.get()))
        self.ack_btn = tk.Button(row, text="✔ Принято", font=("Segoe UI", 14, "bold"), bg=GREEN, fg="white",
                                 activebackground="#176b2e", activeforeground="white", relief="flat",
                                 padx=18, pady=6, cursor="hand2", command=lambda: self.do_ack(self.reply_var.get()))
        self.ack_btn.pack(side="left", padx=(10, 0))
        self.p_err = tk.Label(self.panel, font=("Segoe UI", 10, "bold"), bg=RED, fg="#fff3a0", anchor="w",
                              justify="left")
        self.p_err.pack(fill="x", pady=(6, 0))

        # history
        self.hist_head = tk.Frame(self.root, bg=BG)
        self.hist_head.pack(fill="x", padx=16, pady=(10, 4))
        tk.Label(self.hist_head, text="История", font=("Segoe UI", 13, "bold"), bg=BG,
                 fg=FG).pack(side="left")
        tk.Button(self.hist_head, text="⟳ Обновить", font=("Segoe UI", 10), relief="flat", bg="#e5e7eb",
                  command=self.refresh).pack(side="right")
        self.view_var = tk.StringVar(value=self.view)
        seg = tk.Frame(self.hist_head, bg=BG)
        seg.pack(side="left", padx=(14, 0))
        for value, text in (("recent", "Последние 20"), ("month", "По месяцам"), ("week", "По неделям")):
            tk.Radiobutton(seg, text=text, value=value, variable=self.view_var, indicatoron=False,
                           font=("Segoe UI", 10), padx=8, pady=2, relief="flat", bd=0, bg="#e5e7eb",
                           selectcolor="#c7d2fe", activebackground="#dbeafe", cursor="hand2",
                           command=self.set_view).pack(side="left", padx=(0, 2))
        self.hist = ScrollFrame(self.root)
        self.hist.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self.empty_lbl = tk.Label(self.hist.body, text="Сигналов пока нет.", bg=BG, fg=MUTED, font=("Segoe UI", 11))
        self.empty_lbl.pack(pady=20)
        self.hist.body.bind("<Configure>", self._rewrap, add="+")

    def _rewrap(self, e=None) -> None:
        w = max(200, self.hist.canvas.winfo_width() - 40)
        for card in self.hist.body.winfo_children():
            for child in card.winfo_children():
                if getattr(child, "_wrap", False):
                    child.configure(wraplength=w)

    def _card(self, a: dict, indent: int = 0) -> None:
        unread = not a.get("is_read")
        card = tk.Frame(self.hist.body, bg=CARD, padx=12, pady=8, highlightthickness=1,
                        highlightbackground="#f2b8b5" if unread else "#e5e7eb")
        card.pack(fill="x", pady=4, padx=(indent, 0))
        tk.Label(card, bg=CARD, anchor="w", font=("Segoe UI", 10), fg=MUTED,
                 text=f"#{a['id']} · {local_time(a.get('created_at', ''))}").pack(fill="x")
        note = tk.Label(card, bg=CARD, anchor="w", justify="left", font=("Segoe UI", 12), fg=FG,
                        text=a.get("note") or "—")
        note._wrap = True
        note.pack(fill="x")
        if unread:
            st = tk.Frame(card, bg=CARD)
            st.pack(fill="x", pady=(4, 0))
            tk.Label(st, text="● Не подтверждён", bg=CARD, fg=RED, font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Button(st, text="Ответить", font=("Segoe UI", 10), relief="flat", bg="#fde2e1",
                      command=lambda x=a: self.answer_from_history(x)).pack(side="right")
        else:
            st = tk.Label(card, bg=CARD, anchor="w", justify="left", fg=GREEN, font=("Segoe UI", 10, "bold"),
                          text=f"✔ Принято: {a.get('reply') or 'Принято!'}")
            st._wrap = True
            st.pack(fill="x", pady=(4, 0))

    def _group_header(self, key: str, text: str, unread: int, level: int) -> bool:
        """A clickable «▼/▶ title — summary» row. Returns True when the group is expanded."""
        opened = key in self.expanded[self.view]
        row = tk.Frame(self.hist.body, bg="#e8eaf0" if level == 0 else BG, cursor="hand2")
        row.pack(fill="x", pady=(8 if level == 0 else 3, 2), padx=(level * 16, 0))
        lbl = tk.Label(row, text=f"{'▼' if opened else '▶'}  {text}", anchor="w", justify="left", cursor="hand2",
                       bg=row["bg"], fg=RED if unread else FG,
                       font=("Segoe UI", 12 if level == 0 else 11, "bold"), padx=8, pady=5)
        lbl._wrap = True
        lbl.pack(fill="x")
        for w in (row, lbl):
            w.bind("<Button-1>", lambda e, k=key: self.toggle_group(k))
        return opened

    def _summary(self, count: int, unread: int) -> str:
        s = plural(count, "сигнал", "сигнала", "сигналов")
        return s + (f", не подтверждено: {unread}" if unread else "")

    def _week_title(self, w: dict) -> str:
        return (f"Неделя {w.get('week', '?')} · {short_date(w.get('start', ''))}–{short_date(w.get('end', ''))}"
                f" — {self._summary(w.get('count', 0), w.get('unread', 0))}")

    def render_history(self) -> None:
        for w in self.hist.body.winfo_children():
            w.destroy()
        if self.view == "recent":
            items = sorted(self.alerts.values(), key=lambda a: a["id"], reverse=True)[:20]
            if not items:
                self._note_row("Сигналов пока нет.")
            for a in items:
                self._card(a)
        else:
            data = self.history.get(self.view)
            if data is None:
                self._note_row("Загрузка…" if self.view in self.history_loading else "Не удалось загрузить историю — нажмите «Обновить».")
            elif not data.get("total"):
                self._note_row("Сигналов пока нет.")
            else:
                self._note_row(f"Всего: {self._summary(data['total'], data.get('unread', 0))}"
                               + (" (показаны последние 10 000)" if data.get("truncated") else ""))
                if self.view == "month":
                    for m in data.get("months", []):
                        if self._group_header("m:" + m["key"], f"{m['label']} — {self._summary(m['count'], m['unread'])}",
                                              m["unread"], 0):
                            for w in m.get("weeks", []):
                                if self._group_header(f"m:{m['key']}/{w['key']}", self._week_title(w), w["unread"], 1):
                                    for a in w.get("alerts", []):
                                        self._card(a, indent=32)
                else:
                    for w in data.get("weeks", []):
                        if self._group_header("w:" + w["key"], f"{w['year']} · {self._week_title(w)}", w["unread"], 0):
                            for a in w.get("alerts", []):
                                self._card(a, indent=16)
        self.root.after_idle(self._rewrap)

    def _note_row(self, text: str) -> None:
        tk.Label(self.hist.body, text=text, bg=BG, fg=MUTED, font=("Segoe UI", 11), anchor="w").pack(fill="x", pady=8)

    # --- history views
    def set_view(self) -> None:
        self.view = self.view_var.get()
        if self.view != "recent" and self.view not in self.history:
            self.load_history(self.view)
        self.render_history()

    def toggle_group(self, key: str) -> None:
        s = self.expanded[self.view]
        s.symmetric_difference_update({key})
        self.render_history()

    def load_history(self, group: str) -> None:
        if group in self.history_loading:
            return
        self.history_loading.add(group)
        tz = local_tz_minutes()

        def work():
            try:
                self.q.put(("history", group, self.api.history(group, tz)))
            except Exception as e:
                log.warning("history failed: %s", e.__class__.__name__)
                self.q.put(("history_error", group))

        threading.Thread(target=work, name=f"history-{group}", daemon=True).start()

    def on_history(self, group: str, data: dict) -> None:
        self.history_loading.discard(group)
        self.history[group] = data
        if group not in self.expanded_init:          # first load: open the newest month and week
            self.expanded_init.add(group)
            if group == "month" and data.get("months"):
                m = data["months"][0]
                self.expanded["month"].add("m:" + m["key"])
                if m.get("weeks"):
                    self.expanded["month"].add(f"m:{m['key']}/{m['weeks'][0]['key']}")
            elif group == "week" and data.get("weeks"):
                self.expanded["week"].add("w:" + data["weeks"][0]["key"])
        if self.view == group:
            self.render_history()

    def invalidate_history(self) -> None:
        """Something changed (new signal / «Принято»): reload the grouped view that is open, drop the other."""
        for g in list(self.history):
            if g != self.view:
                self.history.pop(g, None)
        if self.view != "recent":
            self.load_history(self.view)

    def answer_from_history(self, a: dict) -> None:
        """«Ответить» on an old unread signal: open the red panel for it, without the siren."""
        self.alerts.setdefault(a["id"], {k: a[k] for k in ("id", "note", "is_read", "created_at", "reply") if k in a})
        if a["id"] not in self.unread and a["id"] not in self.sending:
            self.unread.append(a["id"])
            self.unread.sort()
        self.show_alert(a["id"])
        self.update_tray()

    # --- tray
    def _tray_menu(self) -> pystray.Menu:
        cmd = lambda name: (lambda icon, item: self.q.put(("cmd", name)))   # noqa: E731 — runs in tray thread
        return pystray.Menu(
            pystray.MenuItem(lambda item: f"Статус: {self.conn_text}", None, enabled=False),
            pystray.MenuItem("Открыть", cmd("show"), default=True),
            pystray.MenuItem("Переподключиться", cmd("reconnect")),
            pystray.MenuItem("Запускать вместе с Windows", cmd("autostart"),
                             checked=lambda item: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", cmd("quit")),
        )

    def update_tray(self) -> None:
        state = "alarm" if self.unread else self.conn_state
        try:
            self.tray.icon = tray_image(state)
            self.tray.title = (f"{APP_NAME}: НЕПРОЧИТАННЫЙ СИГНАЛ ({len(self.unread)})" if self.unread
                               else f"{APP_NAME}: {self.conn_text}")[:127]
            self.tray.update_menu()
        except Exception:                     # tray not ready yet — the next update will do it
            pass

    # --- event pump (UI thread)
    def pump(self) -> None:
        try:
            for _ in range(200):
                self.handle(self.q.get_nowait())
        except queue.Empty:
            pass
        if not self.stop.is_set():
            self.root.after(100, self.pump)

    def handle(self, msg: tuple) -> None:
        kind = msg[0]
        if kind == "status":
            _, self.conn_state, self.conn_text = msg
            self.dot.configure(fg=STATUS_COLORS.get(self.conn_state, MUTED))
            self.status_lbl.configure(text=self.conn_text)
            self.update_tray()
        elif kind == "list":
            self.merge_list(msg[1])
        elif kind == "list_error":
            self.status_lbl.configure(text=f"{self.conn_text} · история не обновилась")
        elif kind == "history":
            self.on_history(msg[1], msg[2])
        elif kind == "history_error":
            self.history_loading.discard(msg[1])
            if self.view == msg[1]:
                self.render_history()
        elif kind == "sos":
            a = msg[1]
            if not isinstance(a.get("id"), int):
                return
            self.alerts[a["id"]] = a
            log.info("SOS #%s received", a["id"])
            if not a.get("is_read"):
                self.add_unread(a["id"])
            self.invalidate_history()
            self.render_history()
        elif kind == "ack":
            aid = msg[1].get("id")
            if aid in self.alerts:
                self.alerts[aid].update(is_read=True, reply=msg[1].get("reply", ""))
            self.invalidate_history()
            self.resolve(aid)
        elif kind == "ack_ok":
            aid, data = msg[1], msg[2]
            self.sending.discard(aid)
            if aid in self.alerts:
                self.alerts[aid].update(is_read=True, reply=data.get("reply", ""))
            self.invalidate_history()
            self.resolve(aid)
        elif kind == "ack_fail":
            aid, err = msg[1], msg[2]
            self.sending.discard(aid)
            if aid == self.current:
                self.p_err.configure(text=f"Не отправлено: {err}. Нажмите ещё раз.")
                self.ack_btn.configure(state="normal")
        elif kind == "cmd":
            name = msg[1]
            if name == "show":
                self.show_window()
            elif name == "reconnect":
                self.worker.wake.set()
            elif name == "autostart":
                self.autostart_var.set(not autostart_enabled())
                self.toggle_autostart()
            elif name == "quit":
                self.quit()

    def merge_list(self, data: dict) -> None:
        alerts = [a for a in data.get("alerts", []) if isinstance(a.get("id"), int)]
        for a in alerts:
            self.alerts[a["id"]] = a
        keep = sorted(self.alerts)[-40:]
        self.alerts = {i: self.alerts[i] for i in keep}
        for a in sorted(alerts, key=lambda x: x["id"]):
            if a.get("is_read"):
                self.resolve(a["id"], redraw=False)
            else:
                self.add_unread(a["id"])
        self.render_history()

    # --- alert logic
    def add_unread(self, aid: int) -> None:
        if aid in self.unread or aid in self.sending:
            return
        self.unread.append(aid)
        self.unread.sort()
        if self.current is None:
            self.show_alert(self.unread[0])
        else:
            self._panel_counter()
        self.alarm.start()
        self.raise_window()
        self.update_tray()

    def show_alert(self, aid: int) -> None:
        a = self.alerts.get(aid)
        if a is None or a.get("is_read"):
            return
        self.current = aid
        self.p_time.configure(text=f"Получено: {local_time(a.get('created_at', ''))}   ·   #{aid}")
        self.p_note.configure(text=a.get("note") or "🆘 ПОЗВАТЬ НА ПОМОЩЬ")
        self.p_err.configure(text="")
        self.reply_var.set("")
        self.ack_btn.configure(state="disabled" if aid in self.sending else "normal")
        self._panel_counter()
        if not self.panel.winfo_ismapped():
            self.panel.pack(fill="x", padx=16, pady=(4, 6), before=self.hist_head)
        self.raise_window()
        self.entry.focus_set()

    def _panel_counter(self) -> None:
        rest = len(self.unread) - 1
        self.p_more.configure(text=f"Ещё не подтверждено сигналов: {rest}" if rest > 0 else "")

    def do_ack(self, reply: str) -> None:
        aid = self.current
        if aid is None or aid in self.sending:
            return
        self.alarm.stop()                          # silence instantly, before the network call
        self.sending.add(aid)
        self.ack_btn.configure(state="disabled")
        self.p_err.configure(text="Отправка…")
        reply = reply.strip()[:REPLY_MAX]

        def work():
            try:
                self.q.put(("ack_ok", aid, self.api.ack(aid, reply)))
            except Exception as e:
                log.warning("ack #%s failed: %s", aid, e.__class__.__name__)
                self.q.put(("ack_fail", aid, "нет связи с сервером" if not isinstance(e, AuthError) else str(e)))

        threading.Thread(target=work, name=f"ack-{aid}", daemon=True).start()

    def resolve(self, aid, redraw: bool = True) -> None:
        if aid in self.unread:
            self.unread.remove(aid)
        if aid == self.current:
            self.current = None
            if self.unread:
                self.show_alert(self.unread[0])
            else:
                self.panel.pack_forget()
        if not self.unread:
            self.alarm.stop()
            self.root.attributes("-topmost", False)
        else:
            self._panel_counter()
        self.update_tray()
        if redraw:
            self.render_history()

    def refresh(self) -> None:
        if self.view != "recent":
            self.load_history(self.view)
            self.render_history()

        def work():
            try:
                self.q.put(("list", self.api.list()))
            except Exception as e:
                log.warning("list failed: %s", e.__class__.__name__)
                self.q.put(("list_error",))

        threading.Thread(target=work, name="list", daemon=True).start()

    # --- window
    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def raise_window(self) -> None:
        self.root.deiconify()
        if self.root.state() == "iconic":
            self.root.state("normal")
        self.root.geometry(self._centered(max(self.root.winfo_width(), 640), max(self.root.winfo_height(), 720)))
        self.root.attributes("-topmost", True)
        self.root.lift()
        self.root.focus_force()
        try:  # flash the taskbar button too (Windows may refuse to steal focus, topmost still applies)
            ctypes.windll.user32.FlashWindow(int(self.root.frame(), 16), True)
        except Exception:
            pass

    def on_close(self) -> None:
        if self.unread:
            self.p_err.configure(text="Сначала ответьте «Принято» — тогда окно можно будет свернуть.")
            self.root.bell()
            return
        self.root.withdraw()                       # stays in the tray

    def toggle_autostart(self) -> None:
        try:
            set_autostart(self.autostart_var.get())
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Не удалось изменить автозапуск:\n{e}")
        self.autostart_var.set(autostart_enabled())
        self.update_tray()

    def quit(self) -> None:
        if self.unread and not messagebox.askyesno(APP_TITLE, "Есть неподтверждённый сигнал. Всё равно выйти?"):
            return
        self.stop.set()
        self.worker.wake.set()
        self.alarm.stop()
        try:
            self.tray.stop()
        except Exception:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


# ------------------------------------------------------------------------------------------- main
def single_instance() -> bool:
    try:
        ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FamilySOS-Desktop-Receiver")
        return ctypes.windll.kernel32.GetLastError() != 183      # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def check(cfg: dict, seconds: float) -> int:
    """Read-only self-test: GET /list + hold /events for `seconds`. Never sends or acknowledges anything."""
    api = Api(cfg["server_url"], cfg["receiver_token"])
    data = api.list()
    print(f"list: OK, alerts={len(data.get('alerts', []))}, unread={data.get('unread')}")
    tz = local_tz_minutes()
    for group in ("month", "week"):
        h = api.history(group, tz)
        groups = h.get("months" if group == "month" else "weeks", [])
        print(f"history[{group}, tz={tz}]: OK, total={h.get('total')}, unread={h.get('unread')}, "
              f"groups={[g.get('key') for g in groups]}")
    stop = threading.Event()
    threading.Timer(seconds, stop.set).start()
    seen = []
    try:
        for event, _, _ in api.events(None, stop):
            seen.append(event)
            if stop.is_set():
                break
    except requests.exceptions.ReadTimeout:
        pass
    print(f"events: {', '.join(seen) or 'nothing'} (held {seconds:.0f} s)")
    return 0 if "open" in seen else 1


def main() -> int:
    ap = argparse.ArgumentParser(prog=APP_NAME)
    ap.add_argument("--minimized", action="store_true", help="start in the tray (used by autostart)")
    ap.add_argument("--mute", action="store_true", help="no sound (testing)")
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--check", type=float, metavar="SECONDS", help="read-only API self-test, then exit")
    args = ap.parse_args()
    setup_logging()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        if args.check is not None:
            print(e)
            return 2
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror(APP_TITLE, str(e))
        return 2
    if args.check is not None:
        return check(cfg, args.check)
    if not single_instance():
        return 0
    log.info("start (server=%s, minimized=%s)", cfg["server_url"], args.minimized)
    App(cfg, start_hidden=args.minimized, mute=args.mute).run()
    log.info("exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
