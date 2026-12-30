"""Run python -m bagel.research --help."""

import argparse
import asyncio
from pathlib import Path

from bagel.config import settings

from .acquire import acquire
from .audit import audit, parquet
from .curate import curate
from .gateway import Failure
from .registry import SERIES
from .report import report
from .store import database, replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=["probe", "sample", "backfill", "report", "panel", "evaluate"]
    )
    parser.add_argument("--keys", choices=SERIES, nargs="+")
    parser.add_argument("--client-id", type=int, default=settings.ib_client_id + 70)
    parser.add_argument(
        "--through", type=int, help="offline replay from the saved request ID"
    )
    parser.add_argument("--root", type=Path, default=settings.catalog_path / "research")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--windows", type=int, help="new pages per physical contract and resolution"
    )
    parser.add_argument(
        "--current",
        action="store_true",
        help="limit futures to the two nearest live expiries",
    )
    parser.add_argument(
        "--expired", type=int, help="backfill the last N expired deliveries only"
    )
    parser.add_argument(
        "--eligible", action="store_true", help="only keys with observed history"
    )
    parser.add_argument(
        "--refresh", action="store_true", help="re-request price pages for revisions"
    )
    args = parser.parse_args()
    if args.client_id <= 0 or (args.windows is not None and args.windows < 1):
        parser.error("Client ID and page budget must be positive")
    if args.mode != "backfill" and (args.windows or args.expired):
        parser.error("--windows and --expired apply only to backfill")
    if args.expired is not None and (
        args.expired < 1 or args.current or args.mode != "backfill"
    ):
        parser.error(
            "--expired requires backfill, a positive count and excludes --current"
        )
    db = database(args.root)
    if args.through is not None:
        if args.mode not in ("report", "panel", "evaluate") or args.through < 1:
            parser.error("--through accepts a positive checkpoint ID in offline modes")
        args.root = args.root / "replay" / str(args.through)
        snapshot = database(args.root)
        if not snapshot.execute("SELECT 1 FROM snapshots LIMIT 1").fetchone():
            replay(db, snapshot, args.through)
        db.close()
        db = snapshot
    out = args.out or args.root / args.mode
    keys = list(dict.fromkeys(args.keys or SERIES))
    if args.expired:
        keys = [k for k in keys if SERIES[k].security == "FUT"]
    if args.eligible:
        keys = [
            k
            for k in keys
            if db.execute("SELECT 1 FROM bars WHERE series=? LIMIT 1", (k,)).fetchone()
        ]

    def publish():
        curate(db)
        report(db, out)
        audit(db, out)
        parquet(db, args.root / "snapshots")

    if args.mode in ("probe", "sample", "backfill"):
        try:
            asyncio.run(
                acquire(
                    db,
                    args.mode,
                    [SERIES[k] for k in keys],
                    args.client_id,
                    args.refresh,
                    args.windows,
                    args.current,
                    args.expired,
                )
            )
        except Failure as error:
            raise SystemExit(str(error)) from None
        finally:
            publish()
    elif args.mode == "report":
        publish()
    else:
        curate(db)
        from .panel import export

        export(db, out, args.mode == "evaluate")


if __name__ == "__main__":
    main()
