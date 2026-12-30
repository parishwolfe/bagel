"""Point-in-time observations, fixed opening targets and chronological tests."""

from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .curate import windows
from .features import asof, curve, fx_links, log_move, native
from .registry import SERIES, UNIVERSE
from .report import latest, write
from .store import unpack

OPENINGS = {"US": ("America/New_York", time(9, 30)), "JP": ("Asia/Tokyo", time(9, 0))}


def load(db, key, res):
    return pd.read_sql_query(
        """SELECT * FROM bars WHERE series=? AND resolution=? ORDER BY contract,start""",
        db,
        params=(key, res),
    )


def cash_windows(key, schedule):
    """Bound the Japanese cash leg inside the wider index publication schedule."""
    if key != UNIVERSE["markets"]["JP"]["equity"]:
        return schedule
    parts = []
    tz = ZoneInfo("Asia/Tokyo")
    for segment in schedule:
        day = datetime.fromisoformat(segment["session"]).date()
        close = time(15, 30) if day.isoformat() >= "2024-11-05" else time(15, 0)
        for a, b in ((time(9), time(11, 30)), (time(12, 30), close)):
            start = max(segment["start"], int(datetime.combine(day, a, tz).timestamp()))
            end = min(segment["end"], int(datetime.combine(day, b, tz).timestamp()))
            if start < end:
                parts.append(dict(session=segment["session"], start=start, end=end))
    return parts


def targets(db, market):
    key = UNIVERSE["markets"][market]["equity"]
    tz, local = OPENINGS[market]
    rows = []
    for day, group in load(db, key, "1min").groupby("session"):
        start = int(
            datetime.combine(
                datetime.fromisoformat(day).date(), local, ZoneInfo(tz)
            ).timestamp()
        )
        early = group[(group.start >= start) & (group.start < start + 300)]
        last = group[group.end == start + 1800]
        if early.empty or last.empty:
            continue
        first = early.iloc[0]
        final = last.iloc[0]
        if first.contract != final.contract or (first.field, first.rth) != (
            final.field,
            final.rth,
        ):
            raise ValueError("Mixed target conventions")
        rows.append(
            dict(
                target=key,
                session=day,
                decision=start - 300,
                target_start=first.start,
                target_end=final.end,
                target_known=final.usable,
                outcome=log_move(first.open, final.close),
            )
        )
    return pd.DataFrame(
        rows,
        columns=[
            "target",
            "session",
            "decision",
            "target_start",
            "target_end",
            "target_known",
            "outcome",
        ],
    )


def daily_curve(db, key, bars):
    frames = []
    for cid, g in bars.groupby("contract"):
        meta = unpack(latest(db, key, "contract", int(cid)))
        expiry = datetime.fromisoformat(meta["expiry"]).date()
        dates = sorted({s["session"] for s in windows(db, int(cid), False)})
        boundary = min(expiry.isoformat(), meta["firstNotice"] or expiry.isoformat())
        # No delivery calendar is assumed. Select on a fixed lead to
        # published cutoff dates, without looking at future observations.
        cutoff = (
            (datetime.fromisoformat(boundary) - timedelta(days=14)).date().isoformat()
        )
        data = g.copy()
        data["expiry"] = expiry.isoformat()
        data["cutoff"] = cutoff
        data["prior"] = data.close.shift()
        data["prior_usable"] = data.usable.shift()
        comparable = dict(zip(dates[1:], dates[:-1], strict=False))
        data.loc[data.session.map(comparable) != data.session.shift(), "prior"] = np.nan
        frames.append(data)
    chain = pd.concat(frames)
    # Explicit missing contracts prevent a quiet day from promoting F2.
    days = chain[["session", "start", "end", "usable"]].drop_duplicates("session")
    grid = days[["session"]].merge(
        chain[["contract", "expiry", "cutoff"]].drop_duplicates(), how="cross"
    )
    chain = grid.merge(
        chain, on=["session", "contract", "expiry", "cutoff"], how="left"
    )
    return curve(chain)


def panel(db, events):
    parts = []
    curves = []
    for key, spec in SERIES.items():
        for res in ("1day", "1min"):
            bars = load(db, key, res)
            if bars.empty:
                continue
            if spec.security == "FUT":
                if res == "1day":
                    term = daily_curve(db, key, bars)
                    if not term.empty:
                        curves.append(term.assign(series=key))
                        cols = [
                            "session",
                            "contract",
                            "spread",
                            "relative_spread",
                            "switched",
                            "roll_gap",
                            "missing_overlap",
                            "log_return",
                            "change",
                        ]
                        bars = bars.merge(
                            term[cols].rename(columns={"change": "curve_change"}),
                            on=["contract", "session"],
                            how="inner",
                        )
                        bars = bars.sort_values(["contract", "start"])
                    else:
                        continue
                # Intraday expiries stay independent. Keep expiry IDs in feature names.
            for cid, g in bars.groupby("contract"):
                calendar = windows(db, int(cid), spec.rth)
                if res == "1min" and key == UNIVERSE["markets"]["JP"]["equity"]:
                    calendar = cash_windows(key, calendar)
                    opening = np.array([part["start"] for part in calendar])
                    closing = np.array([part["end"] for part in calendar])
                    trades = np.searchsorted(
                        opening, g.start, side="right"
                    ) > np.searchsorted(closing, g.start, side="right")
                    g = g[trades]
                    if g.empty:
                        continue
                series = native(g, res)
                if res == "1day" and spec.security == "FUT":
                    series["return"] = series.log_return
                    series["change"] = series.curve_change
                if res == "1day":
                    previous = {
                        b: a
                        for a, b in zip(
                            sorted({s["session"] for s in calendar}),
                            sorted({s["session"] for s in calendar})[1:],
                            strict=False,
                        )
                    }
                    missing = series.session.map(previous) != series.session.shift()
                    series.loc[missing, ["overnight", "z", "realized_20"]] = np.nan
                    if spec.security != "FUT":
                        series.loc[missing, ["return", "change"]] = np.nan
                if res == "1min":
                    opens = {}
                    for session in calendar:
                        opens.setdefault(session["session"], session["start"])
                    first = series.groupby("session").start.transform("min")
                    late = first - series.session.map(opens) > 300
                    series.loc[late, ["open_return", "session_open"]] = np.nan
                joined = asof(events.decision.unique(), series, calendar)
                joined["resolution"] = res
                joined["series"] = key
                joined["feature_id"] = f"{key}.{cid}.{res}." + (
                    "points" if spec.kind == "vol" else "log"
                )
                joined["signal"] = (
                    joined["change"] if spec.kind == "vol" else joined["return"]
                )
                if res == "1min":
                    joined["signal"] = joined["open_return"]
                    if spec.kind == "vol":
                        joined["signal"] = joined.close - joined.session_open
                joined["currency"] = spec.currency
                joined["source"] = spec.field
                joined["underlying"] = spec.underlying
                joined["managed"] = key in ("USDHKD", "USDCNH")
                joined["usd_leg"] = spec.kind == "fx" and "USD" in key
                joined["family"] = spec.underlying if spec.kind == "vol" else key
                if spec.kind == "fx":
                    joined["inverse_return"] = -joined["return"]
                    joined["base"] = spec.symbol
                    joined["quote"] = spec.currency
                if spec.security == "FUT":
                    if res == "1min":
                        # Do not carry a completed expiry across its final session.
                        joined = joined[
                            joined.decision <= max(s["end"] for s in calendar)
                        ]
                    else:
                        joined = joined[
                            joined.decision <= series.usable.max() + 4 * 86400
                        ]
                parts.append(joined.dropna(subset=["end"]))
    frame = pd.concat(parts, ignore_index=True)
    frame["contract"] = frame.contract.astype("int64")
    frame = events.merge(frame, on="decision", suffixes=("_target", ""))
    frame["concurrent"] = frame["market_open"] & (frame.age_seconds <= 120)
    frame["fresh"] = frame.groupby(["target", "feature_id"]).known.diff().ne(0)
    frame["fresh"] &= frame.age_seconds <= frame.resolution.map(
        {"1min": 86400, "1day": 4 * 86400}
    )
    frame["stale"] = ~frame.fresh | frame.stale_run.fillna(False)
    frame["current_session"] = frame.session == frame.session_target
    frame.loc[frame.stale, "signal"] = np.nan
    return frame, curves


def export(db, out: Path, evaluate=False):
    out.mkdir(parents=True, exist_ok=True)
    blocks = [targets(db, market) for market in OPENINGS]
    events = (
        pd.concat([b for b in blocks if len(b)], ignore_index=True)
        if any(len(b) for b in blocks)
        else pd.DataFrame()
    )
    if events.empty:
        raise SystemExit("No usable target sessions")
    features, curves = panel(db, events)
    if (features[["end", "usable"]].max(axis=1) > features.decision).any():
        raise ValueError("Decision precedes observation")
    if features.duplicated(["target", "decision", "feature_id"]).any():
        raise ValueError("Duplicate feature")
    if curves:
        pd.concat(curves).to_csv(out / "curves.csv", index=False)
    write(out / "fx_links.csv", fx_links(SERIES))
    panel_cols = [
        "target",
        "session_target",
        "decision",
        "series",
        "contract",
        "resolution",
        "session",
        "start",
        "end",
        "usable",
        "feature_id",
        "source",
        "market_open",
        "age_seconds",
        "fresh",
        "concurrent",
        "close",
        "signal",
        "open_return",
        "change",
        "return",
        "z",
        "stale_run",
        "currency",
        "managed",
        "underlying",
    ]
    if "return_15m" in features:
        panel_cols.extend(["return_5m", "return_15m", "return_30m", "return_60m"])
    panel_cols.extend(
        [
            "field",
            "rth",
            "snapshot",
            "flags",
            "known",
            "realized_20",
            "session_open",
            "overnight",
        ]
    )
    panel_cols.extend(["usd_leg", "family", "current_session", "stale"])
    for field in (
        "inverse_return",
        "base",
        "quote",
        "spread",
        "relative_spread",
        "switched",
        "missing_overlap",
    ):
        if field in features:
            panel_cols.append(field)
    clean = features[panel_cols].sort_values(
        ["decision", "series", "contract", "resolution"]
    )
    clean.to_parquet(out / "panel.parquet", index=False)
    summary = clean.groupby(["target", "series", "resolution"], as_index=False).agg(
        features=("feature_id", "nunique"),
        observations=("decision", "count"),
        usable_signals=("signal", "count"),
        median_age_seconds=("age_seconds", "median"),
        overlapping=("concurrent", "sum"),
    )
    summary.to_csv(out / "aligned_coverage.csv", index=False)
    events.to_csv(out / "targets.csv", index=False)
    sample = clean[
        (clean.target == "SPX")
        & (clean.series.isin(["N225", "HSI", "DAX", "VIX", "SPX"]))
    ]
    sample = sample[sample.decision == sample.decision.max()].copy()
    sample["contract"] = sample.contract.astype("int64")
    for field in ("decision", "start", "end", "usable", "known"):
        sample[field] = pd.to_datetime(sample[field], unit="s", utc=True)
    sample.to_csv(out / "example.csv", index=False)
    if evaluate:
        from .evaluate import study

        study(features, out)
