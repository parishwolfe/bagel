"""Normalize only completed sessions. Keep every original snapshot for replay."""

import json
import math
from bisect import bisect_right
from datetime import datetime

from .acquire import sessions
from .registry import SERIES
from .store import unpack


def windows(db, cid, rth):
    return db.execute(
        "SELECT * FROM sessions WHERE contract=? AND rth=? ORDER BY start", (cid, rth)
    ).fetchall()


def save_schedule(db, row):
    data = unpack(row)
    rth = json.loads(row["request"])[3][-1]
    grouped = {}
    for day, start, end in sessions(data):
        grouped.setdefault(day.isoformat(), set()).add(
            (int(start.timestamp()), int(end.timestamp()))
        )
    for day, parts in grouped.items():
        db.execute(
            "DELETE FROM sessions WHERE contract=? AND rth=? AND session=?",
            (row["contract"], rth, day),
        )
        db.executemany(
            "INSERT INTO sessions VALUES(?,?,?,?,?,?)",
            [(row["contract"], rth, day, a, b, data["timeZone"]) for a, b in parts],
        )


def number(value):
    if value is None:
        return None
    n = float(value)
    return n if math.isfinite(n) and n >= 0 else None


def normalize(row, calendar, expiry):
    spec = SERIES[row["series"]]
    res = row["kind"]
    _, _, field, rth = json.loads(row["request"])[3]
    if field != spec.field or rth != spec.rth:
        raise ValueError("mixed_policy")
    daily = {}
    starts = []
    previous_end = None
    for item in calendar:
        day = item["session"]
        if starts and item["start"] < previous_end:
            raise ValueError("Overlapping schedule segments")
        previous_end = item["end"]
        daily[day] = (daily.get(day, (item["start"],))[0], item["end"])
        starts.append(item["start"])
    retrieved = datetime.fromisoformat(row["retrieved"]).timestamp()
    previous = None
    errors = set()
    rows = []
    for bar in unpack(row):
        flags = []
        if res == "1day":
            day = bar["date"]
            if day not in daily:
                errors.add("no_session")
                continue
            start, end = daily[day]
            lag = 86400 if spec.security == "FUT" else 3600
        else:
            stamp = datetime.fromisoformat(bar["date"])
            if stamp.tzinfo is None or stamp.second or stamp.microsecond:
                errors.add("timestamp")
                continue
            start = int(stamp.timestamp())
            end = start + 60
            pos = bisect_right(starts, start) - 1
            if pos < 0 or end > calendar[pos]["end"]:
                errors.add("outside_session")
                continue
            day = calendar[pos]["session"]
            lag = 60
        if end > retrieved or (expiry and day > expiry):
            errors.add("incomplete_or_expired")
            continue
        if previous is not None and start <= previous:
            errors.add("duplicate" if start == previous else "unordered")
            continue
        previous = start
        try:
            o, h, low, c = (float(bar[f]) for f in ("open", "high", "low", "close"))
        except TypeError, ValueError, KeyError:
            errors.add("bad_ohlc")
            continue
        if (
            not all(map(math.isfinite, (o, h, low, c)))
            or not low <= min(o, c) <= max(o, c) <= h
        ):
            errors.add("bad_ohlc")
            continue
        if spec.kind == "fx" and low <= 0:
            errors.add("fx_orientation")
            continue
        if low <= 0:
            flags.append("nonpositive")
        volume = vwap = count = None
        if spec.security == "FUT":
            volume = number(bar.get("volume"))
            count = number(bar.get("barCount"))
            if volume:
                vwap = float(bar["average"]) if bar.get("average") is not None else None
                if vwap is not None and not math.isfinite(vwap):
                    vwap = None
        rows.append(
            (
                spec.key,
                row["contract"],
                res,
                field,
                rth,
                day,
                start,
                end,
                end + lag,
                row["id"],
                o,
                h,
                low,
                c,
                volume,
                vwap,
                count,
                ",".join(["modeled", *flags]),
            )
        )
    return rows, errors


def curate(db):
    pending = """SELECT s.* FROM snapshots s LEFT JOIN processed p ON s.id=p.id
               WHERE p.id IS NULL AND s.status='ok' AND s.kind=? ORDER BY s.id"""
    for row in db.execute(pending, ("schedule",)).fetchall():
        with db:
            save_schedule(db, row)
            db.execute("INSERT INTO processed VALUES(?,?)", (row["id"], "ok"))
    expiries = {}
    for row in db.execute("SELECT * FROM snapshots WHERE kind='contract'"):
        expiry = unpack(row)["expiry"]
        expiries[row["contract"]] = (
            datetime.fromisoformat(expiry).date().isoformat() if expiry else None
        )
    for res in ("1day", "1min"):
        ids = [r["id"] for r in db.execute(pending.replace("s.*", "s.id"), (res,))]
        for sid in ids:
            row = db.execute("SELECT * FROM snapshots WHERE id=?", (sid,)).fetchone()
            cid = row["contract"]
            cal = windows(db, cid, SERIES[row["series"]].rth)
            data, errors = normalize(row, cal, expiries[cid])
            with db:
                db.executemany(
                    """INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT DO UPDATE SET session=excluded.session,end=excluded.end,
                       usable=excluded.usable,snapshot=excluded.snapshot,open=excluded.open,
                       high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,
                       vwap=excluded.vwap,count=excluded.count,flags=excluded.flags
                       WHERE excluded.snapshot>bars.snapshot""",
                    data,
                )
                db.execute(
                    "INSERT INTO processed VALUES(?,?)",
                    (sid, ",".join(sorted(errors)) or "ok"),
                )
