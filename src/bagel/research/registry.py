"""Phase-one logical keys and conservative physical contract selection."""

import csv
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ib_async import Contract, ContractDetails

HERE = Path(__file__).parent
UNIVERSE = json.loads((HERE / "universe.json").read_text())
VERSION = UNIVERSE["version"]


with (HERE / "volatility.csv").open() as source:
    VOLATILITY = {row.pop("key"): row for row in csv.DictReader(source)}


@dataclass(frozen=True)
class Series:
    key: str
    kind: str
    symbol: str
    exchange: str
    currency: str
    conId: str
    description_pattern: str
    multiplier: str
    underlying: str
    convention: str

    @property
    def security(self):
        return {"fx": "CASH", "commodity": "FUT", "basket": "FUT"}.get(self.kind, "IND")

    @property
    def field(self):
        return "MIDPOINT" if self.kind == "fx" else "TRADES"

    @property
    def rth(self):
        return self.security == "IND"

    def query(self):
        if self.conId:
            return Contract(conId=int(self.conId))
        return Contract(
            symbol=self.symbol,
            exchange=self.exchange,
            currency=self.currency,
            secType=self.security,
            includeExpired=self.security == "FUT",
        )

    def matches(self, d: ContractDetails):
        c = d.contract
        if not (
            c.conId
            and c.symbol == self.symbol
            and c.secType == self.security
            and c.exchange == self.exchange
            and c.currency == self.currency
        ):
            return False
        if self.conId and c.conId != int(self.conId):
            return False
        if self.kind == "fx":
            return c.localSymbol.replace(".", "") == self.key and bool(d.longName)
        if not re.search(self.description_pattern, d.longName, re.I):
            return False
        if self.security == "FUT":
            return (
                c.multiplier == self.multiplier
                and c.tradingClass == self.symbol
                and c.localSymbol.strip().startswith(self.symbol)
                and c.localSymbol.strip() != self.symbol
                and d.minTick
                and d.minTick > 0
                and re.fullmatch(r"\d{8}", c.lastTradeDateOrContractMonth)
            )
        return True


def registry():
    markets = UNIVERSE["markets"].values()
    with (HERE / "instruments.csv").open() as f:
        specs = {row["key"]: Series(**row) for row in csv.DictReader(f)}
    for key in [m["fx"] for m in markets] + UNIVERSE["additional_fx"]:
        if key != "DX":
            specs[key] = Series(
                key,
                "fx",
                key[:3],
                "IDEALPRO",
                key[3:],
                "",
                "",
                "",
                key[:3],
                key[3:] + "/" + key[:3],
            )
    keys = {k for m in markets for k in m.values()}
    keys.update(
        UNIVERSE["additional_volatility"],
        UNIVERSE["additional_fx"],
        UNIVERSE["commodities"],
    )
    if keys != specs.keys() or len(keys) != 49:
        raise ValueError("Registry must match all 49 unique phase-one keys")
    if VOLATILITY.keys() != {k for k, v in specs.items() if v.kind == "vol"}:
        raise ValueError("Missing volatility convention")
    return specs


def qualify(spec, details, today: date, history=False):
    matches = {d.contract.conId: d for d in details if spec.matches(d)}
    if spec.security != "FUT":
        if len(matches) > 1:
            raise ValueError("ambiguous")
        return list(matches.values())
    expiries = {}
    for d in matches.values():
        expiry = date.fromisoformat(d.contract.lastTradeDateOrContractMonth)
        expiries.setdefault(expiry, []).append(d)
    # Never skip an ambiguous delivery to promote a farther month.
    dates = sorted(expiries)
    current = [day for day in dates if day >= today][:2]
    selected = ([day for day in dates if day < today] if history else []) + current
    if any(len(expiries[day]) != 1 for day in selected):
        raise ValueError("ambiguous")
    return [expiries[day][0] for day in selected]


SERIES = registry()
