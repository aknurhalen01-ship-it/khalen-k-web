"""Proxy to the home GPU node k-ai-local (hidden page /local-ai).

The home PC publishes its current Cloudflare quick-tunnel address and its secret token in
/etc/k-ai-local/node.json (root:khalen 640, written over SSH by scripts/node_sync.ps1 on the PC).
These endpoints read that file on every call and never return the token or the tunnel URL:

    GET  /api/local-node/status  -> {"status": "online"|"offline", "model", "profiles", "modes"}
    POST /api/local-node/ask     -> the node's answer (whitelisted fields only)

Modes: qa (consultation), draft (document draft; with case_state/history — built from a dialogue),
chat (multi-turn agent). In chat the browser sends the last <=4 turns (<=600 chars each) and the case
state (<=2 KB JSON) and gets the updated case state back: both live only in the browser tab (Zero-PII).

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
from pydantic import BaseModel, Field, field_validator

from pii import scrub

NODE_FILE = os.environ.get("LOCAL_NODE_FILE", "/etc/k-ai-local/node.json")
TUNNEL_RE = re.compile(r"^https://(?:[a-z0-9-]+\.trycloudflare\.com|[a-z0-9-]+\.khalen-k\.com)$")
HEALTH_TIMEOUT = 3.0
ASK_TIMEOUT = httpx.Timeout(180.0, connect=5.0)   # chat/draft: turn analysis + article pick + answer
HISTORY_MAX_TURNS, HISTORY_MAX_CHARS = 4, 600
CASE_STATE_MAX_BYTES = 2048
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
                   modes=[m for m in h.get("modes", ["qa"]) if m in ("qa", "draft", "chat")])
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
    mode: Literal["qa", "draft", "chat"] = "qa"
    lang: Literal["ru", "both"] = "both"
    ui_lang: Literal["ru", "kz"] = "ru"
    history: list[dict] = Field(default_factory=list)
    case_state: dict | None = None

    @field_validator("history", mode="before")
    @classmethod
    def _history(cls, v):
        """Last turns only, each {role: user|assistant, text <= 600 chars}; anything else is dropped."""
        items = [{"role": x["role"], "text": x["text"][:HISTORY_MAX_CHARS]}
                 for x in (v if isinstance(v, list) else [])
                 if isinstance(x, dict) and x.get("role") in ("user", "assistant")
                 and isinstance(x.get("text"), str) and x["text"].strip()]
        return items[-HISTORY_MAX_TURNS:]

    @field_validator("case_state")
    @classmethod
    def _case_state(cls, v):
        if v is not None and len(json.dumps(v, ensure_ascii=False).encode("utf-8")) > CASE_STATE_MAX_BYTES:
            raise ValueError("case_state is larger than 2 KB")
        return v


_ADILET_URL = re.compile(r"^https://adilet\.zan\.kz/(?:rus|kaz)/docs/[A-Za-z0-9_]+(?:#[A-Za-z0-9_:~=%,.\-()]*)?$")


def _amend_links(v) -> list:
    """Links to amendment laws: only {label, url} pairs pointing at adilet.zan.kz."""
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, dict) and isinstance(x.get("label"), str) and isinstance(x.get("url"), str) \
                and _ADILET_URL.match(x["url"]) and 0 < len(x["label"]) <= 40:
            out.append({"label": x["label"], "url": x["url"]})
    return out[:60]


def _strs(v, limit: int, max_chars: int) -> list:
    return [x[:max_chars] for x in (v if isinstance(v, list) else []) if isinstance(x, str)][:limit]


def _case_state(v) -> dict | None:
    """Case state the node returns in chat mode: known fields only (the browser sends it back next turn)."""
    if not isinstance(v, dict):
        return None
    act = v.get("act")
    return {"act": act if isinstance(act, str) and re.fullmatch(r"[A-Za-z0-9_]{1,20}", act) else None,
            "facts": _strs(v.get("facts"), 6, 160), "missing_info": _strs(v.get("missing_info"), 2, 200),
            "ready_for_draft": v.get("ready_for_draft") is True, "search_terms": _strs(v.get("search_terms"), 7, 80),
            "articles": [a for a in _strs(v.get("articles"), 3, 8) if re.fullmatch(r"\d+(?:-\d+)?", a)]}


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
    an = d.get("analysis") if isinstance(d.get("analysis"), dict) else {}
    return {
        "mode": d.get("mode"), "lang": d.get("lang"), "profile": d.get("profile"), "model": d.get("model"),
        "ui_lang": d.get("ui_lang") if d.get("ui_lang") in ("ru", "kz") else "ru",
        "case_state": _case_state(d.get("case_state")), "suggest_draft": d.get("suggest_draft") is True,
        # казахский диалог: логика на русском — в историю браузер кладёт русские версии реплик (history_turn)
        "answer_lang": d.get("answer_lang") if d.get("answer_lang") in ("ru", "kz") else "ru",
        "answer_ru": str(d.get("answer_ru") or "")[:4000] or None,
        "question_ru": str(d.get("question_ru") or "")[:2600] or None,
        "history_turn": [{"role": h["role"], "text": h["text"][:HISTORY_MAX_CHARS]}
                         for h in d.get("history_turn") or []
                         if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("text"), str)][:2],
        "analysis": {"source": str(an.get("source") or ""), "ms": an.get("ms"), "pick_ms": an.get("pick_ms"),
                     "qualification": str(an.get("qualification") or "")[:160],
                     "articles": _strs(an.get("articles"), 3, 8)},
        "answer": str(d.get("answer") or ""), "warnings": [str(w) for w in d.get("warnings") or []],
        "draft_norms": [str(n) for n in d.get("draft_norms") or []],
        "fragments": frags, "sources": sources, "excluded_norms": excluded, "kz_citations": cites,
        "search_ms": d.get("search_ms"), "context_tokens_est": d.get("context_tokens_est"),
        "stats": {k: stats.get(k) for k in ("completion_tokens", "seconds", "tokens_per_sec")} if stats else None,
    }


def _scrub_str(val: str) -> str:
    cleaned, _ = scrub(val)
    return cleaned


def _scrub_ask_payload(body: LocalAskIn) -> dict:
    """Mandatory server-side PII scrub before anything leaves for the home GPU node (Zero-PII):
    question, every history text and the free-text lists of case_state (facts, missing_info,
    search_terms). case_state["act"] and ["articles"] are left as they are on purpose: they are
    validated codes / article numbers, and the scrubber could mask them as a case number or a date."""
    data = body.model_dump()
    data["question"] = _scrub_str(data["question"])
    if data.get("history"):
        data["history"] = [{"role": item["role"], "text": _scrub_str(item["text"])} for item in data["history"]]
    cs = data.get("case_state")
    if isinstance(cs, dict):
        clean_cs = dict(cs)
        for list_key in ("facts", "missing_info", "search_terms"):
            if isinstance(clean_cs.get(list_key), list):
                clean_cs[list_key] = [_scrub_str(x) if isinstance(x, str) else x for x in clean_cs[list_key]]
        data["case_state"] = clean_cs
    return data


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
            clean_payload = _scrub_ask_payload(body)
            r = await _node_call(node, "POST", "/api/ask", ASK_TIMEOUT, clean_payload)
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
