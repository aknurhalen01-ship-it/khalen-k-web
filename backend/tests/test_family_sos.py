"""«Семейный SOS» (v57): signals are kept PERMANENTLY (the 30-day auto-delete is gone) and the receivers read the
whole history grouped by month -> ISO week or by week only: GET /api/family-sos/history?group=month|week&tz=300.
Real ASGI app on a throw-away DB, no network, no real tokens: python test_family_sos.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import os
import tempfile

TMP = tempfile.mkdtemp()
SENDER, RECEIVER = "s" * 40, "r" * 40                       # throw-away keys (≥ 32 characters, like .env)
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "FAMILY_SOS_TOKEN": SENDER, "FAMILY_RECEIVER_TOKEN": RECEIVER,
                   "ADMIN_TELEGRAM_CHAT_ID": "", "TELEGRAM_BOT_TOKEN": ""})

import httpx  # noqa: E402

import app  # noqa: E402

app._init_db()
fails = []
RX = {"X-Receiver-Token": RECEIVER}
TX = {"X-Family-Token": SENDER}


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def call(method, path, headers=None, json=None):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://test") as c:
            return await c.request(method, path, headers=headers or {}, json=json)
    r = asyncio.run(go())
    try:
        return r.status_code, r.json(), r.headers
    except ValueError:
        return r.status_code, r.text, r.headers


def history(group="month", tz=300):
    s, d, h = call("GET", f"/api/family-sos/history?group={group}&tz={tz}", RX)
    assert s == 200, (s, d)
    return d, h


def count_rows():
    with app.db() as c:
        return c.execute("SELECT COUNT(*) FROM family_sos_alerts").fetchone()[0]


# ---------------------------------------------------------------- fixtures: old signals, inserted chronologically (UTC)
FIX = [("A", "2025-06-15T08:00:00+00:00", 1),   # a year and a half old — read
       ("B", "2026-10-01T06:00:00+00:00", 1),   # ISO 2026-W40
       ("F", "2026-10-28T07:00:00+00:00", 0),   # W44, still October
       ("C", "2026-10-31T19:30:00+00:00", 0),   # UTC+5: 2026-11-01 00:30 (November, W44); UTC: 31 October
       ("D", "2026-11-30T03:00:00+00:00", 1),   # Monday, W49 (Nov 30 .. Dec 6)
       ("E", "2026-12-02T10:00:00+00:00", 0)]   # Wednesday, W49, December
ID = {}
with app.db() as c:
    for name, ts, read in FIX:
        ID[name] = c.execute("INSERT INTO family_sos_alerts (note, is_read, created_at, reply) VALUES (?, ?, ?, ?)",
                             (f"signal {name}", read, ts, "Принято!" if read else None)).lastrowid

# ---------------------------------------------------------------- 1. access
for label, hdr in (("no token", {}), ("the SENDER's token", TX), ("a wrong receiver token", {"X-Receiver-Token": "r" * 39 + "x"})):
    s, d, _ = call("GET", "/api/family-sos/history", hdr)
    check(f"history with {label} -> 403", s == 403, (s, d))
s, d, _ = call("GET", "/api/family-sos/history?group=year", RX)
check("group must be month | week -> 422 otherwise", s == 422, s)
for tz in (-721, 841):
    s, d, _ = call("GET", f"/api/family-sos/history?tz={tz}", RX)
    check(f"tz out of range ({tz}) -> 422", s == 422, s)

# ---------------------------------------------------------------- 2. permanent storage: nothing old is deleted
check("the 30-day auto-delete is gone from the code (no FAMILY_KEEP / family_sos_prune)",
      not hasattr(app, "FAMILY_KEEP") and not hasattr(app, "family_sos_prune"))
src = open(os.path.join(_paths.BACKEND, "app.py"), encoding="utf-8").read()
check("…and no DELETE on family_sos_alerts anywhere in app.py", "DELETE FROM family_sos_alerts" not in src)
before = count_rows()
s, sent, _ = call("POST", "/api/family-sos", TX, {"note": "Тест, ИИН 900101300123"})
check("sending a new signal -> 201", s == 201 and sent["is_read"] is False, (s, sent))
check("…the IIN in the note is scrubbed", "900101300123" not in sent.get("note", ""), sent)
check("…sending did NOT delete the old signals (a year-old one included)", count_rows() == before + 1, (before, count_rows()))
app.sos_cleanup()                                  # the hourly housekeeping (it used to prune > 30 days)
check("the hourly cleanup does NOT delete family signals", count_rows() == before + 1, count_rows())
with app.db() as c:
    oldest = c.execute("SELECT created_at FROM family_sos_alerts ORDER BY id LIMIT 1").fetchone()[0]
check("…the oldest signal (2025-06-15) is still there", oldest == FIX[0][1], oldest)

# ---------------------------------------------------------------- 3. group=month, tz=300 (Kazakhstan, UTC+5)
m, hdr = history("month", 300)
check("response: no-store, group / tz / total / unread / truncated",
      hdr.get("cache-control") == "no-store" and m["group"] == "month" and m["tz"] == 300
      and m["total"] == len(FIX) + 1 and m["unread"] == 4 and m["truncated"] is False, {k: m[k] for k in m if k != "months"})
months = {x["key"]: x for x in m["months"]}
keys = [x["key"] for x in m["months"]]
check("months newest first, the year-old month still listed", keys == sorted(keys, reverse=True) and keys[-1] == "2025-06", keys)
check("Russian month labels", months["2025-06"]["label"] == "Июнь 2025" and months["2026-11"]["label"] == "Ноябрь 2026",
      [x["label"] for x in m["months"]])


def week_ids(month, wk):
    w = next((x for x in months[month]["weeks"] if x["key"] == wk), None)
    return [a["id"] for a in w["alerts"]] if w else None


check("December: week 2026-W49 holds only the December signal (E)", week_ids("2026-12", "2026-W49") == [ID["E"]],
      months["2026-12"]["weeks"])
check("November: W49 (D) then W44 (C — 00:30 on Nov 1 local time), newest first",
      [x["key"] for x in months["2026-11"]["weeks"]] == ["2026-W49", "2026-W44"]
      and week_ids("2026-11", "2026-W49") == [ID["D"]] and week_ids("2026-11", "2026-W44") == [ID["C"]], months["2026-11"])
check("a week crossing a month boundary appears under BOTH months (W44: Oct 26 .. Nov 1)",
      week_ids("2026-10", "2026-W44") == [ID["F"]] and week_ids("2026-11", "2026-W44") == [ID["C"]])
w49 = next(x for x in months["2026-11"]["weeks"] if x["key"] == "2026-W49")
check("ISO week bounds Monday..Sunday", w49["start"] == "2026-11-30" and w49["end"] == "2026-12-06"
      and w49["year"] == 2026 and w49["week"] == 49, w49)
check("per-month counts and unread", months["2026-10"]["count"] == 2 and months["2026-10"]["unread"] == 1
      and months["2026-11"]["count"] == 2 and months["2026-11"]["unread"] == 1 and months["2025-06"]["unread"] == 0,
      {k: (v["count"], v["unread"]) for k, v in months.items()})
c_item = months["2026-11"]["weeks"][1]["alerts"][0]
check("each alert carries local_time in the requested offset (+05:00) and the stored UTC created_at",
      c_item["local_time"] == "2026-11-01T00:30:00+05:00" and c_item["created_at"] == FIX[3][1], c_item)
check("read signals keep their reply", months["2025-06"]["weeks"][0]["alerts"][0]["reply"] == "Принято!",
      months["2025-06"]["weeks"][0]["alerts"][0])
check("the total equals the sum of the months", sum(x["count"] for x in m["months"]) == m["total"])

# the same data in UTC: C moves to October 31
m0, _ = history("month", 0)
mo0 = {x["key"]: x for x in m0["months"]}
check("tz=0: C belongs to October (31 Oct UTC), November keeps only D",
      [a["id"] for w in mo0["2026-10"]["weeks"] for a in w["alerts"]] == [ID["C"], ID["F"], ID["B"]]
      and [a["id"] for w in mo0["2026-11"]["weeks"] for a in w["alerts"]] == [ID["D"]], mo0.get("2026-10"))

# ---------------------------------------------------------------- 4. group=week
w, _ = history("week", 300)
weeks = {x["key"]: x for x in w["weeks"]}
check("group=week: flat weeks[], no months", "months" not in w and w["group"] == "week" and w["total"] == len(FIX) + 1, list(w))
check("W49 holds D and E together (no month split), newest first",
      [a["id"] for a in weeks["2026-W49"]["alerts"]] == [ID["E"], ID["D"]] and weeks["2026-W49"]["count"] == 2, weeks.get("2026-W49"))
check("W44 holds C and F", [a["id"] for a in weeks["2026-W44"]["alerts"]] == [ID["C"], ID["F"]])
check("the year-old week 2025-W24 is still there", [a["id"] for a in weeks["2025-W24"]["alerts"]] == [ID["A"]], list(weeks))
check("weeks newest first, counts add up",
      [x["start"] for x in w["weeks"]] == sorted((x["start"] for x in w["weeks"]), reverse=True)
      and sum(x["count"] for x in w["weeks"]) == w["total"])

# ---------------------------------------------------------------- 5. ack is reflected; history is read-only
s, d, _ = call("POST", f"/api/family-sos/ack/{ID['E']}", RX, {"reply": "Еду"})
check("ack E -> 200 with the reply", s == 200 and d["reply"] == "Еду", (s, d))
m2, _ = history("month", 300)
check("history after ack: one unread less, E is read with its reply",
      m2["unread"] == m["unread"] - 1
      and next(a for x in m2["months"] if x["key"] == "2026-12" for wk in x["weeks"] for a in wk["alerts"] if a["id"] == ID["E"])
      == {**next(a for x in m["months"] if x["key"] == "2026-12" for wk in x["weeks"] for a in wk["alerts"] if a["id"] == ID["E"]),
          "is_read": True, "reply": "Еду"})
n = count_rows()
for _ in range(3):
    history("month", 300)
    history("week", -300)
check("reading the history changes nothing", count_rows() == n)

# ---------------------------------------------------------------- 6. the size cap
app.FAMILY_HISTORY_MAX = 3
t, _ = history("week", 300)
check("more than FAMILY_HISTORY_MAX signals -> the newest ones only, truncated = true (nothing deleted)",
      t["truncated"] is True and t["total"] == 3 and count_rows() == n, (t["total"], t["truncated"]))
app.FAMILY_HISTORY_MAX = 10_000

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all family SOS history / retention checks passed'}")
raise SystemExit(1 if fails else 0)
