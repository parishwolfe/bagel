"""Export aggregate coverage without redistributing market history."""

import csv
import hashlib
import json
import platform
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from .acquire import SIZES
from .registry import HERE, SERIES, VERSION, VOLATILITY
from .store import encode, unpack

ACTIONS = {
    "permission": "Review historical entitlement with owner",
    "unprobed": "Request bars for this delivery",
    "cursor_stalled": "Verify the server honored endDateTime",
    "incomplete_or_expired": "Inspect expiry or settlement timestamp",
    "no_history": "Check head and an older completed session",
    "unmatched": "Search by description and confirm venue",
    "ambiguous": "Review candidate IDs, month and multiplier",
    "mismatch": "Verify candidate description and contract fields",
    "outage": "Restore Gateway and resume",
    "timeout": "Retry timed out request",
    "pacing": "Wait for pacing reset and resume",
    "closed": "Check last completed session",
    "expired": "Verify expired contract retention",
    "empty_schedule": "Verify historical session support",
    "invalid_contract": "Recheck provider ID and venue",
    "handshake_failed": "Check configured Gateway socket and client ID",
}


def utc(t):
    return datetime.fromtimestamp(t, UTC).isoformat() if t is not None else ""


def write(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def latest(db, series, kind, cid=0):
    return db.execute(
        "SELECT * FROM snapshots WHERE series=? AND kind=? AND contract=? ORDER BY id DESC LIMIT 1",
        (series, kind, cid),
    ).fetchone()


def stats(db, key, cid, res, clock):
    row = latest(db, key, res, cid)
    count, first, last, start, end = db.execute(
        """SELECT count(*),min(session),max(session),min(start),max(end)
            FROM bars WHERE series=? AND contract=? AND resolution=?""",
        (key, cid, res),
    ).fetchone()
    expected = 0
    within = 0
    if count:
        if res == "1min":
            # Expose empty calendar slots between sampled dates separately
            # from sparse trading within sessions with actual observations.
            within = db.execute(
                """SELECT sum((s.end-s.start)/60) FROM sessions s
                JOIN (SELECT DISTINCT session FROM bars WHERE series=? AND resolution=? AND contract=?) observed
                ON observed.session=s.session WHERE s.contract=? AND s.rth=?""",
                (key, res, cid, cid, SERIES[key].rth),
            ).fetchone()[0]
            expected = db.execute(
                """SELECT sum((end-start)/60) FROM sessions
            WHERE contract=? AND rth=? AND session BETWEEN ? AND ?""",
                (cid, SERIES[key].rth, first, last),
            ).fetchone()[0]
        else:
            expected = db.execute(
                """SELECT count(DISTINCT session) FROM sessions
            WHERE contract=? AND rth=? AND session BETWEEN ? AND ?""",
                (cid, SERIES[key].rth, first, last),
            ).fetchone()[0]
    if row and row["status"] == "no_history" and count:
        sample = db.execute(
            """SELECT * FROM snapshots WHERE contract=? AND kind='sample' AND id>?
                   AND status='no_history' AND json_extract(request,'$[3][0]')=?""",
            (cid, row["id"], res),
        ).fetchone()
        if sample:
            row = db.execute(
                """SELECT * FROM snapshots WHERE contract=? AND kind=?
                 AND id<? AND status='ok' ORDER BY id DESC LIMIT 1""",
                (cid, res, row["id"]),
            ).fetchone()
    status = row["status"] if row else "unprobed"
    if row:
        failure = db.execute(
            """SELECT status FROM snapshots WHERE contract=? AND kind IN ('cursor','schedule','backfill')
              AND status!='ok' AND id>? ORDER BY id DESC LIMIT 1""",
            (cid, row["id"]),
        ).fetchone()
        if failure:
            status = failure["status"]
        check = db.execute(
            "SELECT status FROM processed WHERE id=?", (row["id"],)
        ).fetchone()
        if check and check["status"] != "ok":
            status = check["status"]
    if status == "ok" and not count:
        status = "check_schedule"
    return dict(
        status=status,
        bars=count,
        first=first,
        last=last,
        start=utc(start),
        end=utc(end),
        missing=max(0, expected - count) if count else None,
        within=max(0, within - count) if count and res == "1min" else None,
        age_hours=round((clock.timestamp() - end) / 3600, 2) if end else None,
    )


def report(db, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    last_attempt = latest(db, "*", "clock")
    clock = db.execute(
        "SELECT * FROM snapshots WHERE kind='clock' AND status='ok' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    stamp = unpack(clock) if clock and clock["status"] == "ok" else None
    asof = datetime.fromisoformat(stamp) if stamp else datetime.now(UTC)
    contracts = []
    rejected = []
    coverage = []
    depth = []
    validation = []
    for key, spec in SERIES.items():
        search = latest(db, key, "discovery")
        if search and search["status"] != "ok":
            for hit in db.execute(
                "SELECT * FROM snapshots WHERE series=? AND kind IN ('discovery','search')",
                (key,),
            ):
                rejected.append(
                    dict(
                        series=key,
                        query=hit["request"],
                        status=hit["status"],
                        candidates=encode(unpack(hit)),
                    )
                )
        ids = db.execute(
            "SELECT DISTINCT contract FROM snapshots WHERE series=? AND kind='contract' ORDER BY contract",
            (key,),
        ).fetchall()
        items = {}
        for (cid,) in ids:
            row = latest(db, key, "contract", cid)
            # Qualification may have recorded the whole chain before a
            # bounded job selected its actual delivery months.
            if not db.execute(
                "SELECT 1 FROM snapshots WHERE contract=? AND kind IN ('1day','1min','schedule','backfill') LIMIT 1",
                (cid,),
            ).fetchone():
                continue
            items[cid] = unpack(row)
            if key == "B" and spec.security == "FUT":
                items[cid]["settlement"] = "EFP delivery with cash option (ICE 219)"
            head = latest(db, key, "head", cid)
            contracts.append(
                dict(
                    key=key,
                    version=VERSION,
                    provider="IBKR",
                    verified=row["retrieved"],
                    **items[cid],
                    units=spec.convention,
                    underlier=spec.underlying,
                    managed=key in {"USDHKD", "USDCNH"},
                    history_policy="RTH" if spec.rth else "ALL",
                    quote_direction=spec.convention if spec.kind == "fx" else None,
                    tenor_days=VOLATILITY.get(key, {}).get("tenor_days"),
                    methodology=VOLATILITY.get(key, {}).get("methodology"),
                    publication=VOLATILITY.get(key, {}).get("publication"),
                    base=spec.symbol if spec.kind == "fx" else None,
                    quote=spec.currency if spec.kind == "fx" else None,
                    head=unpack(head) if head else None,
                    head_state=head["status"] if head else "pending",
                )
            )
            for size in SIZES:
                observations = db.execute(
                    """SELECT count(*),min(session),max(session),max(b.end),
                     max(s.retrieved),count(distinct b.session) FROM bars b JOIN snapshots s ON s.id=b.snapshot
                     WHERE b.contract=? AND b.resolution=?""",
                    (cid, size),
                ).fetchone()
                samples = [
                    s
                    for s in db.execute(
                        "SELECT * FROM snapshots WHERE contract=? AND kind='sample' ORDER BY id DESC",
                        (cid,),
                    )
                    if json.loads(s["request"])[3][0] == size
                ]
                sample = samples[0] if samples else None
                depth.append(
                    dict(
                        key=key,
                        contract=cid,
                        local=items[cid]["local"],
                        resolution=size,
                        head=unpack(head) if head else None,
                        head_status=head["status"] if head else "pending",
                        sample_status=sample["status"] if sample else "pending",
                        sample_first=unpack(sample)["first"]
                        if sample and sample["status"] == "ok"
                        else None,
                        first=observations[1],
                        last=observations[2],
                        sessions=observations[5],
                        bars=observations[0],
                        retrieved=observations[4],
                        last_end=utc(observations[3]),
                    )
                )
        for res in SIZES:
            outcomes = {cid: stats(db, key, cid, res, asof) for cid in items}
            statuses = {d["status"] for d in outcomes.values()}
            if search and search["status"] != "ok":
                statuses.add(search["status"])
            if last_attempt and last_attempt["status"] != "ok":
                statuses.add(last_attempt["status"])
            if not statuses:
                statuses.add("unprobed")
            good = [d for d in outcomes.values() if d["bars"]]
            gaps = sum(d["missing"] for d in good) if good else None
            action = [
                ACTIONS.get(s, "Review request log") for s in sorted(statuses - {"ok"})
            ]
            if (
                key == "SB"
                and statuses == {"no_history"}
                and all(latest(db, key, "head", cid) for cid in items)
            ):
                action = [
                    "Check historical support on venue and earlier dated contracts"
                ]
            if spec.security == "FUT" and len(items) < 2 and "ok" in statuses:
                action.append("Verify second expiry")
            if gaps:
                action.append("Inspect session gaps and sparse trading")
            coverage.append(
                dict(
                    key=key,
                    resolution=res,
                    provider="IBKR",
                    asof=stamp,
                    price=spec.field,
                    session_policy="RTH" if spec.rth else "ALL",
                    contracts="|".join(
                        f"{cid} {items[cid]['local']} {v['status']} {v['bars']}"
                        for cid, v in outcomes.items()
                    ),
                    first=min((v["first"] for v in good), default=None),
                    last=max((v["last"] for v in good), default=None),
                    first_utc=min((v["start"] for v in good), default=None),
                    last_end_utc=max((v["end"] for v in good), default=None),
                    bars=sum(v["bars"] for v in good),
                    missing_slots=gaps,
                    missing_in_observed_sessions=sum(v["within"] for v in good)
                    if res == "1min" and good
                    else None,
                    older_sample=any(
                        d["sample_status"] == "ok"
                        for d in depth
                        if d["key"] == key and d["resolution"] == res
                    ),
                    age_hours=min((v["age_hours"] for v in good), default=None),
                    permission="denied"
                    if "permission" in statuses
                    else "observed"
                    if good
                    else "unknown",
                    status="|".join(sorted(statuses)),
                    next_action=" | ".join(action) or "Resume older windows",
                )
            )
    for row in db.execute("""SELECT s.id,s.series,s.contract,s.kind,s.retrieved,s.status,p.status AS validation
          FROM snapshots s LEFT JOIN processed p ON p.id=s.id
          WHERE s.series!='*' AND (s.status!='ok' OR p.status!='ok') ORDER BY s.id"""):
        validation.append(dict(row))
    if validation:
        write(folder / "issues.csv", validation)
    if depth:
        write(folder / "depth.csv", depth)
    if rejected:
        write(folder / "rejected.csv", rejected)
    if contracts:
        write(folder / "contracts.csv", contracts)
    write(folder / "coverage.csv", coverage)
    versions = {
        package: version(package)
        for package in ("bagel", "ib-async", "pandas", "pyarrow")
    }
    versions["python"] = platform.python_version()
    manifest = dict(
        provider="IBKR Gateway",
        registry=VERSION,
        versions=versions,
        inputs={
            name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
            for name in ("instruments.csv", "volatility.csv", "universe.json")
        },
        server_time=stamp,
        last_connection=last_attempt["status"] if last_attempt else None,
        last_retrieved=db.execute("SELECT max(retrieved) FROM snapshots").fetchone()[0],
        schedules="IBKR HISTORICAL SCHEDULE, same RTH policy as history",
        availability="modeled minutes +60s, daily futures +24h, other daily +1h",
        requests=db.execute(
            "SELECT count(*) FROM snapshots WHERE series!='*'"
        ).fetchone()[0],
        checkpoint=db.execute("SELECT max(id) FROM snapshots").fetchone()[0],
        latest_curated_batch=db.execute("SELECT max(snapshot) FROM bars").fetchone()[0],
        total_rows=db.execute("SELECT count(*) FROM bars").fetchone()[0],
    )
    (folder / "provenance.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )
