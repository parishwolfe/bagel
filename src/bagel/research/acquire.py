"""Probe first, then work backwards over fixed, overlapping request windows."""

from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from .gateway import Failure, Gateway
from .registry import VERSION, qualify
from .store import cached, save, unpack

SIZES = {"1min": "1 min", "1day": "1 day"}
DAY = timedelta(days=1)


def zone(name):
    return ZoneInfo(
        {
            "Japan": "Asia/Tokyo",
            "Hongkong": "Asia/Hong_Kong",
            "MET": "Europe/Berlin",
            "EST": "America/New_York",
            "CST": "America/Chicago",
            "GB-Eire": "Europe/London",
            "Australia/NSW": "Australia/Sydney",
        }.get(name, name)
    )


def sessions(schedule):
    tz = zone(schedule["timeZone"])
    for item in schedule["sessions"]:

        def utc(field):
            return (
                datetime.strptime(item[field], "%Y%m%d-%H:%M:%S")
                .replace(tzinfo=tz)
                .astimezone(UTC)
            )

        start, end = utc("startDateTime"), utc("endDateTime")
        if start >= end:
            raise ValueError("invalid schedule")
        yield date.fromisoformat(item["refDate"]), start, end


def describe(d):
    c = d.contract
    return dict(
        conId=c.conId,
        symbol=c.symbol,
        local=c.localSymbol,
        exchange=c.exchange,
        primary=c.primaryExchange,
        currency=c.currency,
        security=c.secType,
        name=d.longName,
        timezone=d.timeZoneId,
        hours=d.tradingHours,
        liquid=d.liquidHours,
        tradingClass=c.tradingClass,
        multiplier=c.multiplier,
        tick=d.minTick,
        expiry=c.lastTradeDateOrContractMonth,
        lastTrade=d.lastTradeTime,
        firstNotice=None,
        settlement="EFP delivery with cash option"
        if c.symbol == "COIL" and c.secType == "FUT"
        else None,
        underlying=d.underSymbol,
    )


async def search_names(db, api, spec):
    """Keep descriptive hits for manual inspection. Only qualification enables history."""
    for term in dict.fromkeys((spec.key, spec.underlying)):
        try:
            hits = await api.search(term)
            rows = [
                dict(
                    id=h.contract.conId,
                    name=h.contract.description,
                    symbol=h.contract.symbol,
                    currency=h.contract.currency,
                    venue=h.contract.primaryExchange,
                    type=h.contract.secType,
                    derivatives=h.derivativeSecTypes,
                )
                for h in hits or []
            ]
            save(db, spec.key, 0, "search", [term], rows, "ok" if rows else "unmatched")
        except Failure as error:
            save(db, spec.key, 0, "search", [term], [], str(error))


async def discover(db, api, spec, today, history):
    query = spec.query()
    params = [VERSION, today.isoformat(), history, str(query)]
    try:
        details = await api.details(query)
    except Failure as error:
        save(db, spec.key, 0, "discovery", params, [], str(error))
        if str(error) == "invalid_contract":
            await search_names(db, api, spec)
        raise
    candidates = [describe(d) for d in details]
    try:
        chosen = qualify(spec, details, today, history)
        if not chosen:
            raise ValueError("mismatch" if details else "unmatched")
    except ValueError as error:
        save(db, spec.key, 0, "discovery", params, candidates, str(error))
        await search_names(db, api, spec)
        raise Failure(str(error)) from error
    save(db, spec.key, 0, "discovery", params, candidates)
    return chosen


async def fetch(db, spec, cid, kind, params, request, refresh=False):
    if not refresh and (row := cached(db, spec.key, cid, kind, params)):
        return unpack(row)
    try:
        result = await request()
        if kind == "schedule":
            if not result.sessions:
                raise Failure("empty_schedule")
            data = asdict(result)
        elif kind == "head":
            if not isinstance(result, datetime) or result.tzinfo is None:
                raise Failure("no_head")
            data = result.isoformat()
        else:
            if not result:
                raise Failure("no_history")
            data = [asdict(b) for b in result]
    except Failure as error:
        save(db, spec.key, cid, kind, params, None, str(error))
        raise
    save(db, spec.key, cid, kind, params, data)
    return data


async def calendar(db, api, spec, c, end, duration):
    return await fetch(
        db,
        spec,
        c.conId,
        "schedule",
        [end.isoformat(), duration, spec.rth],
        lambda: api.schedule(c, end, duration, spec.rth),
    )


async def page(db, api, spec, c, res, end, duration, refresh=False):
    return await fetch(
        db,
        spec,
        c.conId,
        res,
        [end.isoformat(), duration, spec.field, spec.rth],
        lambda: api.bars(c, end, duration, SIZES[res], spec),
        refresh,
    )


async def probe(db, api, spec, c, clock, refresh):
    # Same session policy for calendar and prices. Include a lookahead solely
    # to establish whether the venue is open at the panel decision time.
    anchor = clock.replace(hour=0, minute=0, second=0, microsecond=0) + 2 * DAY
    try:
        schedule = await calendar(db, api, spec, c, anchor, "16 D")
        closes = {}
        for day, _, end in sessions(schedule):
            closes[day] = max(end, closes.get(day, end))
        cutoff = max((t for t in closes.values() if t <= clock), default=None)
        if not cutoff:
            raise Failure("closed")
    except (Failure, ValueError, KeyError) as error:
        status = str(error) if isinstance(error, Failure) else "invalid_schedule"
        for res in SIZES:
            save(db, spec.key, c.conId, res, ["session"], None, status)
        return [status]
    states = []
    for res, duration in [("1min", "1 D"), ("1day", "10 D")]:
        try:
            bars = await page(
                db, api, spec, c, res, cutoff + timedelta(seconds=1), duration, refresh
            )
            states.append(f"{res}={len(bars)}")
        except Failure as error:
            states.append(f"{res}={error}")
    return states


async def acquire(
    db, mode, specs, client_id, refresh=False, windows=None, current=False, expired=None
):
    api = Gateway(client_id)
    try:
        clock = await api.connect()
        print(f"Gateway UTC {clock.isoformat()}", flush=True)
        save(db, "*", 0, "clock", [VERSION, mode], clock.isoformat())
        for spec in specs:
            try:
                chain = await discover(
                    db, api, spec, clock.date(), mode == "backfill" and not current
                )
                if expired is not None and spec.security == "FUT":
                    past = [
                        d
                        for d in chain
                        if date.fromisoformat(d.contract.lastTradeDateOrContractMonth)
                        < clock.date()
                    ]
                    chain = past[-expired:]
                    if not chain:
                        save(
                            db,
                            spec.key,
                            0,
                            "expired_chain",
                            [clock.date().isoformat()],
                            [],
                            "expired",
                        )
                for d in reversed(chain):
                    c = d.contract
                    save(
                        db,
                        spec.key,
                        c.conId,
                        "contract",
                        [VERSION, clock.date().isoformat(), mode],
                        describe(d),
                    )
                    c.includeExpired = c.secType == "FUT"
                    if mode == "sample":
                        await sample_depth(db, api, spec, c, clock)
                    elif mode == "probe":
                        states = await probe(db, api, spec, c, clock, refresh)
                        print(spec.key, c.conId, *states, flush=True)
                    else:
                        try:
                            await backfill(db, api, spec, c, clock, windows, refresh)
                        except Failure as error:
                            save(
                                db,
                                spec.key,
                                c.conId,
                                "backfill",
                                [clock.isoformat()],
                                None,
                                str(error),
                            )
                            print(spec.key, c.conId, str(error), flush=True)
            except Failure as error:
                print(spec.key, str(error), flush=True)
            except (ValueError, KeyError, OverflowError) as error:
                save(db, spec.key, 0, "error", [mode], None, type(error).__name__)
                print(spec.key, type(error).__name__, flush=True)
    except Failure as error:
        save(db, "*", 0, "clock", [VERSION, mode], None, str(error))
        raise
    finally:
        api.close()


def years_before(t, years):
    try:
        return t.replace(year=t.year - years)
    except ValueError:
        return t.replace(year=t.year - years, day=28)


def windows_for(end, start, res):
    """Independent of the last bar returned. Illiquid and empty windows still advance."""
    while end > start:
        if res == "1day":
            days = (end - start).days
            yield end, ("1 Y" if days >= 362 else f"{max(1, days + 1)} D")
            previous = years_before(end, 1) + 3 * DAY
        else:
            days = (end - start).days
            yield end, ("1 W" if days >= 6 else f"{days + 1} D")
            previous = end - 6 * DAY
        if previous >= end:
            raise Failure("cursor_stalled")
        end = previous


def plan_windows(db, spec, cid, res, cutoff, floor):
    """Freeze the original anchor across restarts. Fill newer windows independently."""
    plan = [VERSION, spec.field, spec.rth]
    row = cached(db, spec.key, cid, "anchor_" + res, plan)
    if row:
        original = min(cutoff, datetime.fromisoformat(unpack(row)))
    else:
        original = cutoff
        save(db, spec.key, cid, "anchor_" + res, plan, cutoff.isoformat())
    yield from windows_for(cutoff, max(floor, original), res)
    yield from windows_for(original, floor, res)


async def sample_depth(db, api, spec, c, clock):
    """Sample near the requested floor, independently of the recent history cursor."""
    cid = c.conId
    head = cached(db, spec.key, cid, "head", [spec.field, spec.rth])
    if not head or not unpack(head):
        return
    earliest = datetime.fromisoformat(unpack(head)).astimezone(UTC)
    for res, years in (("1day", 10), ("1min", 2)):
        floor = max(years_before(clock, years), earliest)
        end = min(floor + 14 * DAY, clock - DAY).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if end <= floor:
            continue
        params = [res, end.isoformat(), spec.field, spec.rth]
        try:
            schedule = await calendar(db, api, spec, c, end, "16 D")
            close = max((t for _, _, t in sessions(schedule)), default=None)
            if not close:
                raise Failure("closed")
            bars = await page(
                db,
                api,
                spec,
                c,
                res,
                close + timedelta(seconds=1),
                "10 D" if res == "1day" else "1 D",
            )
            save(
                db,
                spec.key,
                cid,
                "sample",
                params,
                dict(first=min(b["date"] for b in bars), bars=len(bars)),
            )
            print(spec.key, cid, res, "sample", len(bars), flush=True)
        except Failure as error:
            save(db, spec.key, cid, "sample", params, None, str(error))


async def backfill(db, api, spec, c, clock, windows, refresh):
    cid = c.conId
    # Pin a run to the last completed session. For old
    # deliveries stop at the last trading date, never at today's date.
    anchor = clock.replace(hour=0, minute=0, second=0, microsecond=0) + 2 * DAY
    if c.secType == "FUT":
        expiry = datetime.fromisoformat(c.lastTradeDateOrContractMonth).replace(
            tzinfo=UTC
        )
        if expiry.date() < years_before(clock, 2).date():
            for res in SIZES:
                save(db, spec.key, cid, res, ["retention"], None, "expired")
            return
        anchor = min(anchor, expiry + 2 * DAY)
    try:
        schedule = await calendar(db, api, spec, c, anchor, "16 D")
        closes = {}
        for day, _, end in sessions(schedule):
            closes[day] = max(end, closes.get(day, end))
        cutoff = max((t for t in closes.values() if t <= clock), default=None)
        if not cutoff:
            raise Failure("closed")
        cutoff += timedelta(seconds=1)
    except Failure as error:
        for res in SIZES:
            save(db, spec.key, cid, res, ["cutoff"], None, str(error))
        raise
    head = None
    try:
        stamp = await fetch(
            db, spec, cid, "head", [spec.field, spec.rth], lambda: api.head(c, spec)
        )
        head = datetime.fromisoformat(stamp).astimezone(UTC)
    except (Failure, ValueError) as error:
        print(
            spec.key,
            cid,
            "head",
            str(error) if isinstance(error, Failure) else "invalid_timestamp",
            flush=True,
        )
    for res, years in [("1day", 10), ("1min", 2)]:
        floor = years_before(clock, years)
        if head:
            floor = max(floor, head - DAY)
        if c.secType == "FUT":
            # Enforce the provider's expired-futures boundary even if
            # head timestamp is unavailable.
            floor = max(floor, years_before(clock, 2))
        count = 0
        previous = None
        if floor >= cutoff:
            continue
        for end, duration in plan_windows(db, spec, cid, res, cutoff, floor):
            params = [end.isoformat(), duration, spec.field, spec.rth]
            done = cached(db, spec.key, cid, res, params)
            if not refresh and cached(db, spec.key, cid, "empty_" + res, params):
                continue
            if not refresh and done:
                continue
            if windows is not None and count >= windows:
                break
            try:
                await calendar(
                    db, api, spec, c, end, "1 Y" if res == "1day" else "10 D"
                )
                bars = await page(db, api, spec, c, res, end, duration, refresh)
                oldest = min(b["date"] for b in bars)
                if previous and oldest >= previous:
                    raise Failure("cursor_stalled")
                previous = oldest
            except Failure as error:
                print(spec.key, cid, res, str(error), flush=True)
                if str(error) == "no_history":
                    save(db, spec.key, cid, "empty_" + res, params, True)
                if str(error) == "cursor_stalled":
                    save(db, spec.key, cid, "cursor", params, None, str(error))
                if str(error) not in ("no_history", "closed"):
                    break
            count += 1
        print(spec.key, cid, res, "windows", count, flush=True)
