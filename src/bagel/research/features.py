"""Transformations applied before any cross-market join."""

import math
from itertools import combinations

import numpy as np
import pandas as pd

from .registry import SERIES


def invert_ohlc(o, h, low, c):
    if not 0 < low <= min(o, c) <= max(o, c) <= h or not math.isfinite(h):
        raise ValueError("Invalid FX quote")
    return 1 / o, 1 / low, 1 / h, 1 / c


def invert_quote(bid, ask):
    if not 0 < bid <= ask or not math.isfinite(ask):
        raise ValueError("Invalid bid/ask")
    return 1 / ask, 1 / bid


def log_move(start, end):
    if start > 0 and end > 0:
        return math.log(end) - math.log(start)
    return math.nan


def strength(pair, currency, move):
    if currency == pair[:3]:
        return move
    if currency == pair[3:]:
        return -move
    raise ValueError("Currency outside observed pair")


def fx_links(keys):
    pairs = {frozenset((k[:3], k[3:])): k for k in keys if SERIES[k].kind == "fx"}
    links = []
    for a, b in combinations(pairs, 2):
        if a & b:
            links.append(
                dict(
                    left=pairs[a],
                    right=pairs[b],
                    shared=next(iter(a & b)),
                    triangle=pairs.get(a ^ b),
                    shared_quote=pairs[a][3:] == pairs[b][3:],
                )
            )
    return links


def returns(frame, base):
    return np.log(frame.where(frame > 0)) - np.log(base.where(base > 0))


def native(bars, res):
    """One physical contract, in observation order. Never bridge a minute gap."""
    bars = bars.sort_values("start").copy()
    prior = bars.close.shift()
    if res == "1min":
        prior = prior.where(bars.start == bars.end.shift())
        for minutes in (5, 15, 30, 60):
            origin = bars.close.shift(minutes)
            continuous = bars.end - bars.end.shift(minutes) == 60 * minutes
            bars[f"return_{minutes}m"] = returns(bars.close, origin.where(continuous))
    else:
        bars["overnight"] = returns(bars.open, prior)
    bars["change"] = bars.close - prior
    bars["return"] = returns(bars.close, prior)
    bars["stale_run"] = bars.close.eq(prior).rolling(5).sum().eq(5)
    bars["session_open"] = bars.groupby("session").open.transform("first")
    bars["open_return"] = returns(bars.close, bars.session_open)
    past = bars["return"].shift().rolling(20, min_periods=20)
    bars["z"] = (bars["return"] - past.mean()) / past.std().replace(0, np.nan)
    bars["realized_20"] = np.sqrt(bars["return"].pow(2).rolling(20).sum())
    return bars


def curve(chain):
    """Session by session, using only dates and prices known on this session.

    Input has one row per expiry/session with prior price from that SAME expiry.
    No promotion for missing quotes. Keep expiry-specific data separately.
    """
    output = []
    previous = None
    for day, group in chain.groupby("session", sort=True):
        ordered = group.sort_values("expiry")
        eligible = ordered[ordered.cutoff > day]
        if eligible.empty:
            continue
        near = eligible.iloc[0]
        if not math.isfinite(near.close):
            continue
        switch = previous is not None and previous != near.contract
        overlap = math.isfinite(near.prior)
        gap = spread = ratio = days = math.nan
        second = None
        usable = near.usable
        if switch:
            outgoing = ordered[ordered.contract == previous]
            if not outgoing.empty and overlap:
                gap = near.prior - outgoing.iloc[0].prior
        if len(eligible) > 1:
            far = eligible.iloc[1]
            if (
                near.start == far.start
                and near.end == far.end
                and math.isfinite(far.close)
            ):
                second = far.contract
                usable = max(usable, far.usable)
                spread = far.close - near.close
                days = (pd.Timestamp(far.expiry) - pd.Timestamp(near.expiry)).days
                if min(near.close, far.close) > 0:
                    ratio = spread / near.close
        output.append(
            dict(
                session=day,
                contract=near.contract,
                second=second,
                cutoff=near.cutoff,
                near_expiry=near.expiry,
                far_expiry=far.expiry if second is not None else None,
                close=near.close,
                change=near.close - near.prior,
                log_return=log_move(near.prior, near.close),
                switched=switch,
                roll_gap=gap,
                missing_overlap=switch and not math.isfinite(gap),
                spread=spread,
                relative_spread=ratio,
                days_between=days,
                reason="calendar_cutoff" if switch else "",
                usable=usable,
                start=near.start,
                end=near.end,
            )
        )
        previous = near.contract
    return pd.DataFrame(output)


def asof(decisions, observations, calendar):
    """Decisions are sorted UTC seconds. Never expose unfinished or unpublished bars."""
    ordered = observations.copy()
    ordered["known"] = ordered[["end", "usable"]].max(axis=1)
    ordered = ordered.sort_values("known")
    # A late revision of an older bar cannot displace a newer eligible one.
    ordered = ordered[ordered.end >= ordered.end.cummax()]
    panel = pd.merge_asof(
        pd.DataFrame({"decision": sorted(decisions)}),
        ordered,
        left_on="decision",
        right_on="known",
        direction="backward",
    )
    panel["age_seconds"] = panel.decision - panel.end
    starts = np.array([s["start"] for s in calendar], dtype="int64")
    ends = np.array([s["end"] for s in calendar], dtype="int64")
    opened = np.searchsorted(starts, panel.decision, side="right")
    closed = np.searchsorted(ends, panel.decision, side="right")
    panel["market_open"] = opened > closed
    panel["fresh"] = panel.known.gt(panel.decision.shift(fill_value=0))
    return panel
