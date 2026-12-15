"""/pilot-agent — «Законодательный SOS»: offline legal assistant over 6 codes of the RK (no LLM, no external API).

GET  /pilot-agent              the page (+ /pilot-agent/app.js, /pilot-agent/app.css; strict CSP, no inline code)
POST /api/pilot/step           {sid?, key?, message, lang} -> history, reply, cards, options, draft
POST /api/pilot/clear          {sid} -> deletes the encrypted row (the only way a row is removed)

Zero-PII: the message goes through pii.scrub_pii BEFORE the engine and before encryption; the
session_key is used in memory only (crypto_state never stores it). Endpoints are sync `def`, so
FastAPI runs them in the thread pool and the event loop (Gemini queue, SSE) is never blocked; a web / essay turn
(engine/agent.py) runs its network part on the event loop through anyio.from_thread with the query PII-scrubbed.
Does not touch gemini.py / moderation.py or the K-Ai APPK endpoints.
"""
import os
import unicodedata

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import crypto_state as cs
import pilot_engine as eng
from engine import agent
from pii import scrub_pii

router = APIRouter()
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pilot_static")
MAX_MESSAGE = 20000
_NOINDEX = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-cache"}


class StepIn(BaseModel):
    sid: str | None = Field(default=None, max_length=64)
    key: str | None = Field(default=None, max_length=64)
    message: str = Field(default="", max_length=MAX_MESSAGE)
    lang: str = Field(default="ru", max_length=2)


class ClearIn(BaseModel):
    sid: str = Field(max_length=64)


def _clean(text: str) -> tuple[str, int]:
    text = unicodedata.normalize("NFC", text or "").replace("\x00", "")
    text = "\n".join(" ".join(line.split()) for line in text.splitlines()).strip()
    if not text:
        return "", 0
    return scrub_pii(text)


def _public(state: dict) -> list:
    return state["history"]


@router.get("/pilot-agent", include_in_schema=False)
def pilot_page():
    return FileResponse(os.path.join(STATIC, "index.html"), media_type="text/html; charset=utf-8", headers=_NOINDEX)


@router.get("/pilot-agent/app.js", include_in_schema=False)
def pilot_js():
    return FileResponse(os.path.join(STATIC, "app.js"), media_type="text/javascript; charset=utf-8", headers=_NOINDEX)


@router.get("/pilot-agent/app.css", include_in_schema=False)
def pilot_css():
    return FileResponse(os.path.join(STATIC, "app.css"), media_type="text/css; charset=utf-8", headers=_NOINDEX)


@router.post("/api/pilot/step")
def pilot_step(body: StepIn):
    lang = body.lang if body.lang in ("ru", "kz") else "ru"
    created = False
    key_out = None
    if body.key:
        try:
            key = cs.parse_key(body.key)
        except cs.StateError:
            raise HTTPException(400, "bad_key")
    else:
        key_out = cs.new_key()                 # fallback: the browser normally generates the key itself
        key = cs.parse_key(key_out)
    state = None
    sid = body.sid if cs.valid_sid(body.sid) else None
    if sid:
        try:
            state = cs.load(sid, key)
        except cs.StateError:
            # wrong key for this sid (other browser / cleared storage): the row stays unreadable
            raise HTTPException(409, "key_mismatch")
    if state is None:
        sid = cs.new_sid()
        state = eng.new_state(lang)
        created = True
    message, hidden = _clean(body.message)
    last = state["history"][-1] if state["history"] else {}
    if not message:                            # page (re)load: show the stored dialogue, change nothing
        out = {"sid": sid, "created": created, "stage": state["stage"], "lang": state["lang"],
               "history": _public(state), "reply": last.get("t", ""), "cards": [], "options": last.get("o", []),
               "draft": None, "pii_hidden": 0}
        if created:
            out["stored_bytes"] = cs.save(sid, key, state)
        if key_out:
            out["key"] = key_out
        return out
    turn = agent.step(state, message, lang)   # legal | web | essay (engine/agent.py)
    if hidden and state["history"]:
        for m in reversed(state["history"]):
            if m["r"] == "u":
                m["pii"] = hidden
                break
    eng.trim(state)
    try:
        size = cs.save(sid, key, state)
    except cs.StateError:
        raise HTTPException(413, "state_too_large")
    out = {"sid": sid, "created": created, "stage": state["stage"], "lang": state["lang"], "history": _public(state),
           "reply": turn["reply"], "cards": turn["cards"], "options": turn["options"], "quick_replies": turn["options"],
           "draft": turn["draft"],
           "pii_hidden": hidden, "stored_bytes": size}
    if key_out:
        out["key"] = key_out
    return out


@router.post("/api/pilot/clear")
def pilot_clear(body: ClearIn):
    if not cs.valid_sid(body.sid):
        raise HTTPException(400, "bad_sid")
    return {"deleted": cs.delete(body.sid)}
