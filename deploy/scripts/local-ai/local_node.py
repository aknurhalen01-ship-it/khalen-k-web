"""Proxy to the home GPU node k-ai-local (hidden page /local-ai).

The home PC publishes its current Cloudflare quick-tunnel address and its secret token in
/etc/k-ai-local/node.json (root:khalen 640, written over SSH by scripts/node_sync.ps1 on the PC).
These endpoints read that file on every call and never return the token or the tunnel URL:

    GET  /api/local-node/status  -> {"status": "online"|"offline", "model", "profiles", "modes"}
    POST /api/local-node/ask     -> the node's answer (whitelisted fields only)

DNS: the server's systemd-resolved caches NXDOMAIN for freshly created trycloudflare names, so a failed
system lookup falls back to DNS-over-HTTPS at 1.1.1.1; the request then goes to the IP with the proper
Host header and TLS SNI (the certificate is still verified against the tunnel host name).
Nothing about the request is logged or stored here.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import time
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

NODE_FILE = os.environ.get("LOCAL_NODE_FILE", "/etc/k-ai-local/node.json")
TUNNEL_RE = re.compile(r"^https://[a-z0-9-]+\.trycloudflare\.com$")
HEALTH_TIMEOUT = 3.0
ASK_TIMEOUT = httpx.Timeout(150.0, connect=5.0)
STATUS_TTL = 5.0          # seconds: several open tabs polling the status cause one health check
DNS_TTL = 300.0
MAX_ANSWER_BYTES = 512 * 1024

router = APIRouter()
_status_cache: tuple[float, dict] | None = None
_dns_cache: dict[str, tuple[str, float]] = {}
_ask_lock = asyncio.Lock()  # one generation per worker: the node itself also serialises on its 3 GB GPU


def _err(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail, "code": code}, status_code=status)


def _read_node() -> dict | None:
    try:
        with open(NODE_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").rstrip("/")
    token = str(raw.get("token") or "")
    if not TUNNEL_RE.match(url) or not token:
        url = ""
    return {"status": str(raw.get("status") or ""), "url": url, "token": token}


async def _resolve(host: str, client: httpx.AsyncClient) -> str | None:
    hit = _dns_cache.get(host)
    if hit and hit[1] > time.monotonic():
        return hit[0]
    ip = None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
        ip = infos[0][4][0] if infos else None
    except OSError:
        ip = None
    if ip is None:
        try:
            r = await client.get("https://1.1.1.1/dns-query", params={"name": host, "type": "A"},
                                 headers={"accept": "application/dns-json"}, timeout=HEALTH_TIMEOUT)
            ip = next((a["data"] for a in r.json().get("Answer", []) if a.get("type") == 1), None)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            ip = None
    if ip:
        _dns_cache[host] = (ip, time.monotonic() + DNS_TTL)
    return ip


async def _node_call(node: dict, method: str, path: str, timeout, payload: dict | None = None) -> httpx.Response:
    host = urlsplit(node["url"]).hostname or ""
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        ip = await _resolve(host, client)
        if not ip:
            raise httpx.ConnectError("dns")
        headers = {"Host": host, "Accept": "application/json"}
        if payload is not None:
            headers["X-Node-Token"] = node["token"]
        try:
            return await client.request(method, f"https://{ip}{path}", headers=headers, json=payload,
                                        extensions={"sni_hostname": host})
        except httpx.ConnectError:
            _dns_cache.pop(host, None)   # the tunnel may have moved — resolve afresh next time
            raise


async def _check_status() -> dict:
    node = _read_node()
    out = {"status": "offline", "model": None, "profiles": [], "modes": []}
    if not node or node["status"] != "online" or not node["url"]:
        return out
    try:
        r = await _node_call(node, "GET", "/api/health", HEALTH_TIMEOUT)
        h = r.json()
    except (httpx.HTTPError, ValueError):
        return out
    if r.status_code == 200 and isinstance(h, dict) and h.get("status") == "online":
        out.update(status="online", model=str(h.get("model") or "")[:64],
                   profiles=[p for p in h.get("profiles", []) if p in ("legal", "edu", "media")],
                   modes=[m for m in h.get("modes", ["qa"]) if m in ("qa", "draft")])
    return out


@router.get("/api/local-node/status")
async def local_node_status():
    global _status_cache
    now = time.monotonic()
    if _status_cache and _status_cache[0] > now:
        return _status_cache[1]
    out = await _check_status()
    _status_cache = (now + STATUS_TTL, out)
    return out


class LocalAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    profile: Literal["legal", "edu", "media"] = "legal"
    mode: Literal["qa", "draft"] = "qa"
    lang: Literal["ru", "both"] = "both"


_ADILET_URL = re.compile(r"^https://adilet\.zan\.kz/(?:rus|kaz)/docs/[A-Za-z0-9_]+(?:#[A-Za-z0-9_:~=%,.\-()]*)?$")


def _amend_links(v) -> list:
    """Links to amendment laws: only {label, url} pairs pointing at adilet.zan.kz."""
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, dict) and isinstance(x.get("label"), str) and isinstance(x.get("url"), str) \
                and _ADILET_URL.match(x["url"]) and 0 < len(x["label"]) <= 40:
            out.append({"label": x["label"], "url": x["url"]})
    return out[:60]


def _clean(d: dict) -> dict:
    """Only what the page shows — nothing else from the node passes through."""
    amend_keys = ("amendment_info", "amendment_date", "amendment_law", "amendment_label")

    def pick(x: dict, keys: tuple) -> dict:
        out = {k: x.get(k) for k in keys}
        if "amendment_info" in keys:
            out["amendment_links"] = _amend_links(x.get("amendment_links"))
        return out

    frags = []
    for f in d.get("fragments") or []:
        if isinstance(f, dict):
            frags.append(pick(f, ("n", "header", "parts", "subitems", "url", "status", "est_tokens",
                                  "truncated", "text", "paired_with") + amend_keys))
    sources = []
    for s in d.get("sources") or []:
        if isinstance(s, dict):
            sources.append(pick(s, ("act", "num", "header", "parts", "url", "status") + amend_keys))
    excluded = [{"norm": str(x.get("norm")), "reason": str(x.get("reason"))}
                for x in d.get("excluded_norms") or [] if isinstance(x, dict)]
    cites = []
    for c in d.get("kz_citations") or []:
        if isinstance(c, dict):
            cites.append(pick(c, ("header", "part", "subitems", "text", "truncated", "url", "status") + amend_keys))
    stats = d.get("stats") if isinstance(d.get("stats"), dict) else None
    return {
        "mode": d.get("mode"), "lang": d.get("lang"), "profile": d.get("profile"), "model": d.get("model"),
        "answer": str(d.get("answer") or ""), "warnings": [str(w) for w in d.get("warnings") or []],
        "draft_norms": [str(n) for n in d.get("draft_norms") or []],
        "fragments": frags, "sources": sources, "excluded_norms": excluded, "kz_citations": cites,
        "search_ms": d.get("search_ms"), "context_tokens_est": d.get("context_tokens_est"),
        "stats": {k: stats.get(k) for k in ("completion_tokens", "seconds", "tokens_per_sec")} if stats else None,
    }


@router.post("/api/local-node/ask")
async def local_node_ask(body: LocalAskIn):
    global _status_cache
    node = _read_node()
    if not node or node["status"] != "online" or not node["url"]:
        return _err(503, "offline", "Локальный вычислительный узел сейчас выключен.")
    if body.mode == "draft" and body.profile != "legal":
        return _err(400, "bad_profile", "Черновик документа доступен только в сфере «Право РК».")
    if _ask_lock.locked():
        return _err(429, "busy", "Домашняя GTX 1060 сейчас занята другим запросом — попробуйте через минуту.")
    async with _ask_lock:
        try:
            r = await _node_call(node, "POST", "/api/ask", ASK_TIMEOUT, body.model_dump())
        except httpx.TimeoutException:
            return _err(504, "timeout", "Узел не успел ответить. Попробуйте ещё раз или сократите текст.")
        except httpx.HTTPError:
            _status_cache = None
            return _err(503, "offline", "Локальный вычислительный узел не отвечает — возможно, он выключен.")
    if len(r.content) > MAX_ANSWER_BYTES:
        return _err(502, "too_big", "Узел вернул слишком большой ответ.")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code == 200 and isinstance(data, dict):
        return _clean(data)
    if r.status_code == 400 and isinstance(data, dict) and data.get("error"):
        return _err(400, "bad_request", str(data["error"])[:300])
    if r.status_code == 401:
        return _err(502, "node_auth", "Узел отклонил ключ доступа — перезапустите узел на домашнем ПК.")
    if r.status_code == 503:
        return _err(503, "model_down", "На узле не запущена модель (Ollama).")
    return _err(502, "node_error", f"Узел вернул ошибку HTTP {r.status_code}.")
