"""Quality evidence and partitioned, immutable normalized request snapshots."""

import os
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .registry import SERIES
from .report import write


def parquet(db, root: Path):
    """Publish each normalized batch atomically. The DB holds the current version."""
    query = """SELECT DISTINCT b.snapshot,b.series,b.contract,b.resolution,s.retrieved
             FROM bars b JOIN snapshots s ON s.id=b.snapshot"""
    for sid, key, cid, res, fetched in db.execute(query):
        path = root / key / str(cid) / res / f"{sid}.parquet"
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        batch = pd.read_sql_query(
            """SELECT b.*,s.zone FROM bars b JOIN sessions s
             ON b.contract=s.contract AND b.rth=s.rth AND b.session=s.session AND b.start=s.start
             WHERE b.contract=? AND b.resolution=? AND b.snapshot=? AND b.resolution='1day'
             UNION ALL SELECT b.*,s.zone FROM bars b JOIN sessions s
             ON b.contract=s.contract AND b.rth=s.rth AND b.session=s.session AND b.start>=s.start AND b.end<=s.end
             WHERE b.contract=? AND b.resolution=? AND b.snapshot=? AND b.resolution='1min'
             ORDER BY start""",
            db,
            params=(cid, res, sid, cid, res, sid),
        )
        batch["retrieved"] = fetched
        batch["provider"] = "IBKR"
        for col in ("start", "end", "usable"):
            batch[col] = pd.to_datetime(batch[col], unit="s", utc=True)
        table = pa.Table.from_pandas(batch, preserve_index=False)
        stage = path.with_suffix(f".{os.getpid()}.tmp")
        pq.write_table(table, stage, compression="zstd")
        stage.replace(path)


def audit(db, out):
    results = []
    for key, cid in db.execute(
        "SELECT DISTINCT series,contract FROM bars ORDER BY series,contract"
    ):
        spec = SERIES[key]
        # Compare a sample using exactly the same physical ID and hours policy.
        sessions = db.execute(
            """SELECT session,count(*),min(field),max(field),min(rth),max(rth)
            FROM bars WHERE series=? AND contract=? AND resolution='1min' GROUP BY session
            ORDER BY session DESC LIMIT 5""",
            (key, cid),
        ).fetchall()
        for day, count, first, last, rth, other in sessions:
            if first != last or first != spec.field or rth != other or rth != spec.rth:
                raise ValueError(f"Mixed session or price conventions for {key}")
            minute = pd.read_sql_query(
                """SELECT * FROM bars WHERE series=? AND contract=?
                         AND resolution='1min' AND session=? ORDER BY start""",
                db,
                params=(key, cid, day),
            )
            daily = db.execute(
                """SELECT * FROM bars WHERE series=? AND contract=? AND resolution='1day'
                         AND session=? AND field=? AND rth=?""",
                (key, cid, day, first, rth),
            ).fetchone()
            difference = {}
            if daily:
                for col, value in dict(
                    open=minute.open.iloc[0],
                    high=minute.high.max(),
                    low=minute.low.min(),
                    close=minute.close.iloc[-1],
                ).items():
                    difference[col] = round(value - daily[col], 8)
            expected = db.execute(
                "SELECT sum((end-start)/60) FROM sessions WHERE contract=? AND session=? AND rth=?",
                (cid, day, rth),
            ).fetchone()[0]
            unchanged = (minute.close.diff() == 0) & (minute.start.diff() == 60)
            longest = int(unchanged.groupby((~unchanged).cumsum()).sum().max())
            if not daily:
                review = "missing daily"
            elif count != expected:
                review = "sparse minutes or incomplete session"
            elif any(difference.values()):
                review = (
                    "check settlement vs last trade"
                    if spec.security == "FUT"
                    else "check close and filters"
                )
            else:
                review = "match"
            results.append(
                dict(
                    key=key,
                    contract=cid,
                    session=day,
                    minutes=count,
                    expected=expected,
                    longest_unchanged=longest,
                    review=review,
                    **{
                        col: difference.get(col)
                        for col in ("open", "high", "low", "close")
                    },
                )
            )
    if results:
        write(out / "validation.csv", results)
