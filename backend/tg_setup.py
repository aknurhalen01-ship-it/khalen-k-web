"""Telegram bot setup, run by update.sh (as root):

  python tg_setup.py env       — before the backend restart: generates TELEGRAM_WEBHOOK_SECRET once and
                                 stores TELEGRAM_BOT_USERNAME from getMe in /opt/khalen-k/.env (chmod 600)
  python tg_setup.py webhook   — after the restart: setWebhook (with the secret token) + bot commands

Never prints the token, the secret or any chat data."""
import os
import re
import secrets
import sys

import httpx

ENV = os.environ.get("KHALEN_ENV", "/opt/khalen-k/.env")
SITE = "https://khalen-k.com"
API = "https://api.telegram.org"


def read_env() -> dict:
    out = {}
    if os.path.exists(ENV):
        for line in open(ENV, encoding="utf-8"):
            m = re.match(r'\s*([A-Z_][A-Z0-9_]*)\s*=\s*"?(.*?)"?\s*$', line)
            if m:
                out[m.group(1)] = m.group(2)
    return out


def set_env(key: str, value: str) -> bool:
    """Create or replace KEY="value" in .env, keep it chmod 600. Returns True if something changed."""
    lines = open(ENV, encoding="utf-8").read().splitlines() if os.path.exists(ENV) else []
    new = f'{key}="{value}"'
    if new in lines:
        return False
    lines = [l for l in lines if not re.match(rf"\s*{key}\s*=", l)] + [new]
    tmp = ENV + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, ENV)
    os.chmod(ENV, 0o600)
    return True


def api(token: str, method: str, payload: dict | None = None) -> dict:
    r = httpx.post(f"{API}/bot{token}/{method}", json=payload or {}, timeout=20)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"{method}: {r.status_code} {data.get('description', '')}")
    return data.get("result") or {}


COMMANDS = {
    "ru": [("start", "Выбрать язык и регион"), ("region", "Сменить регион"), ("stop", "Отписаться"), ("help", "Помощь")],
    "kk": [("start", "Тіл мен аймақты таңдау"), ("region", "Аймақты ауыстыру"), ("stop", "Жазылымнан бас тарту"), ("help", "Көмек")],
    "en": [("start", "Choose a language and region"), ("region", "Change the region"), ("stop", "Unsubscribe"), ("help", "Help")],
}


def main(mode: str) -> int:
    env = read_env()
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("telegram: TELEGRAM_BOT_TOKEN is empty - bot disabled")
        return 0
    if mode == "env":
        changed = False
        if not env.get("TELEGRAM_WEBHOOK_SECRET"):
            changed |= set_env("TELEGRAM_WEBHOOK_SECRET", secrets.token_urlsafe(48))
        me = api(token, "getMe")
        changed |= set_env("TELEGRAM_BOT_USERNAME", me.get("username", ""))
        os.chmod(ENV, 0o600)
        print(f"telegram: bot @{me.get('username')} (getMe ok), .env {'updated' if changed else 'unchanged'}, "
              f"mode {oct(os.stat(ENV).st_mode & 0o777)}")
        return 0
    if mode == "webhook":
        api(token, "setWebhook", {"url": f"{SITE}/api/telegram/webhook", "secret_token": env["TELEGRAM_WEBHOOK_SECRET"],
                                  "allowed_updates": ["message", "callback_query"], "max_connections": 10})
        for lang, cmds in COMMANDS.items():
            payload = {"commands": [{"command": c, "description": d} for c, d in cmds]}
            if lang != "ru":
                payload["language_code"] = lang
            api(token, "setMyCommands", payload)
        api(token, "setMyDescription", {"description": "SOS: Құйрықтылар · Хвостатые · Paws — khalen-k.com. "
                                        "Сигналы о животных, которым нужна помощь, в вашем регионе Казахстана."})
        info = api(token, "getWebhookInfo")
        print(f"telegram: webhook {'ok' if info.get('url') == SITE + '/api/telegram/webhook' else 'MISMATCH'}, "
              f"pending={info.get('pending_update_count', 0)}, last_error={info.get('last_error_message', '-') or '-'}")
        return 0
    print("usage: tg_setup.py env|webhook")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
    except Exception as e:  # noqa: BLE001 — never break the deploy because of Telegram; no secrets in the message
        print("telegram: setup failed:", type(e).__name__, str(e)[:200].replace(read_env().get("TELEGRAM_BOT_TOKEN", "#") or "#", "***"))
        sys.exit(0)
