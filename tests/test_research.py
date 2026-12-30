"""Offline regression suite. A network connection is never constructed."""

import csv
import json
import math
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pandas as pd
from ib_async import BarData, Contract, ContractDetails, RequestError

from bagel.research.acquire import page, sessions, windows_for
from bagel.research.curate import curate
from bagel.research.evaluate import walk_forward
from bagel.research.features import (
    asof,
    curve,
    fx_links,
    invert_ohlc,
    invert_quote,
    log_move,
    strength,
)
from bagel.research.gateway import Failure, classify
from bagel.research.registry import SERIES, UNIVERSE, qualify
from bagel.research.report import report
from bagel.research.store import database, save

DAY = datetime(2024, 3, 11, 20, tzinfo=UTC)


class RegistryTest(unittest.TestCase):
    def test_exact_handoff(self):
        text = Path("plans/Bagel_Codex_Handoff.md").read_text()
        inputs = json.loads(text.split("```json")[1].split("```")[0])
        self.assertEqual(
            inputs, {key: v for key, v in UNIVERSE.items() if key != "version"}
        )
        self.assertEqual(len(SERIES), 49)
        self.assertEqual(sum(s.kind == "fx" for s in SERIES.values()), 14)
        self.assertEqual([s.key for s in SERIES.values()].count("EURUSD"), 1)
        self.assertEqual(SERIES["USDJPY"].query().currency, "JPY")
        self.assertEqual(SERIES["USDJPY"].field, "MIDPOINT")
        self.assertNotIn("SPY", SERIES)

    def test_contract_qualification(self):
        spec = SERIES["SI"]

        def candidate(cid, size):
            c = Contract(
                conId=cid,
                secType="FUT",
                exchange=spec.exchange,
                currency="USD",
                tradingClass="SI",
                symbol="SI",
                localSymbol="SIH4",
                multiplier=size,
                lastTradeDateOrContractMonth="20240320",
            )
            return ContractDetails(contract=c, longName="Silver", minTick=0.005)

        valid = candidate(1, "5000")
        self.assertEqual(
            qualify(spec, [candidate(2, "1000"), valid], DAY.date()), [valid]
        )
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            qualify(spec, [valid, candidate(3, "5000")], DAY.date())
        self.assertFalse(
            SERIES["B"].matches(
                ContractDetails(contract=Contract(secType="STK", symbol="B"))
            )
        )

    def test_error_classes(self):
        self.assertEqual(
            classify(RequestError(1, 162, "no market data permissions")), "permission"
        )
        self.assertEqual(classify(RequestError(1, 162, "pacing violation")), "pacing")
        self.assertEqual(
            classify(RequestError(1, 162, "query returned no data")), "no_history"
        )
        self.assertEqual(classify(RequestError(1, 200, "invalid")), "invalid_contract")


class TimeTest(unittest.TestCase):
    def test_dst_holiday_half_day_and_break(self):
        def segment(day, a, b):
            return dict(
                refDate=day, startDateTime=day + "-" + a, endDateTime=day + "-" + b
            )

        def schedule(name, items):
            return list(sessions(dict(timeZone=name, sessions=items)))

        ny = schedule(
            "America/New_York",
            [segment(d, "09:30:00", "16:00:00") for d in ("20240308", "20240311")],
        )
        de = schedule(
            "Europe/Berlin",
            [segment(d, "09:00:00", "17:30:00") for d in ("20240308", "20240311")],
        )
        self.assertEqual([t.hour for _, t, _ in ny], [14, 13])
        self.assertEqual([t.hour for _, t, _ in de], [8, 8])
        hk = schedule(
            "Asia/Hong_Kong",
            [
                segment("20241224", "09:30:00", "12:00:00"),
                segment("20241227", "09:30:00", "12:00:00"),
                segment("20241227", "13:00:00", "16:00:00"),
            ],
        )
        intervals = [
            dict(start=int(a.timestamp()), end=int(b.timestamp())) for _, a, b in hk
        ]
        times = [
            int(datetime(2024, 12, d, h, tzinfo=UTC).timestamp())
            for d, h in [(24, 5), (25, 2), (27, 2), (27, 4), (27, 5)]
        ]
        obs = pd.DataFrame(dict(end=[times[0]], usable=[times[0]]))
        self.assertEqual(
            asof(times, obs, intervals).market_open.tolist(),
            [False, False, True, False, True],
        )

    def test_daily_lag_and_late_revisions(self):
        bars = pd.DataFrame(
            dict(end=[100, 180, 200], usable=[210, 190, 250], close=[1, 2, 3])
        )
        result = asof([170, 185, 190, 210, 249, 250], bars, [])
        self.assertTrue(result.close.iloc[:2].isna().all())
        self.assertEqual(result.close.iloc[2:].tolist(), [2, 2, 2, 3])
        self.assertTrue((result.dropna().known <= result.dropna().decision).all())

    def test_train_only(self):
        data = pd.DataFrame(
            dict(
                decision=range(80),
                target_known=range(1, 81),
                outcome=range(80),
                signal=range(80),
            )
        )
        first = walk_forward(data)
        data.loc[60:, "outcome"] = 1e9
        second = walk_forward(data)
        pd.testing.assert_series_equal(
            first.prediction.loc[:60], second.prediction.loc[:60]
        )


class PriceTest(unittest.TestCase):
    def test_inverse_and_orientation(self):
        self.assertEqual(invert_ohlc(2, 4, 1, 3), (0.5, 1, 0.25, 1 / 3))
        self.assertEqual(invert_quote(2, 4), (0.25, 0.5))
        self.assertAlmostEqual(log_move(0.5, 1 / 3), -log_move(2, 3))
        self.assertLess(strength("USDJPY", "JPY", log_move(100, 101)), 0)
        self.assertGreater(strength("EURUSD", "EUR", log_move(1, 1.1)), 0)
        self.assertTrue(
            any(
                link["triangle"] == "EURJPY"
                for link in fx_links(["EURUSD", "USDJPY", "EURJPY"])
            )
        )
        with self.assertRaises(ValueError):
            invert_ohlc(0, 1, 0, 1)

    def test_roll_and_negative_wti(self):
        def leg(day, cid, prior, price):
            return dict(
                session=day,
                contract=cid,
                prior=prior,
                close=price,
                usable=30,
                start=10,
                end=20,
                expiry="2020-04-21" if cid == 1 else "2020-05-19",
                cutoff="2020-04-21" if cid == 1 else "2020-05-19",
            )

        chain = pd.DataFrame(
            [
                leg("2020-04-20", 1, 18, -37.63),
                leg("2020-04-20", 2, 21, 20),
                leg("2020-04-21", 1, -37.63, 10),
                leg("2020-04-21", 2, 20, 22),
            ]
        )
        result = curve(chain)
        self.assertTrue(math.isnan(result.log_return.iloc[0]))
        self.assertTrue(math.isnan(result.relative_spread.iloc[0]))
        self.assertAlmostEqual(result.spread.iloc[0], 57.63)
        self.assertAlmostEqual(result.change.iloc[0], -55.63)
        self.assertAlmostEqual(result.log_return.iloc[1], math.log(22 / 20))
        self.assertAlmostEqual(result.roll_gap.iloc[1], 57.63)
        chain.loc[3, "prior"] = math.nan
        self.assertTrue(curve(chain).missing_overlap.iloc[1])
        chain.loc[1, "end"] = 22
        self.assertTrue(math.isnan(curve(chain).spread.iloc[0]))


class ReplayTest(unittest.IsolatedAsyncioTestCase):
    async def test_restart_revision_and_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = database(root)
            spec = SERIES["SPX"]
            c = spec.query()
            cid = c.conId
            save(db, "SPX", cid, "contract", [], {"expiry": "", "local": "SPX"})
            schedule = dict(
                timeZone="America/New_York",
                sessions=[
                    dict(
                        refDate="20240311",
                        startDateTime="20240311-09:30:00",
                        endDateTime="20240311-16:00:00",
                    )
                ],
            )
            save(db, "SPX", cid, "schedule", ["end", "1 W", True], schedule)
            bar = BarData(
                date=DAY - timedelta(minutes=1),
                open=2,
                high=4,
                low=1,
                close=3,
                volume=-1,
            )
            api = AsyncMock()
            api.bars.side_effect = [[bar], Failure("outage")]
            await page(db, api, spec, c, "1min", DAY, "1 D")
            with self.assertRaises(Failure):
                await page(db, api, spec, c, "1min", DAY, "1 W")
            db.close()
            db = database(root)
            bar.close = 4
            api.bars.side_effect = [[bar, bar]]
            await page(db, api, spec, c, "1min", DAY, "1 D")
            await page(db, api, spec, c, "1min", DAY, "1 W")
            self.assertEqual(api.bars.await_count, 3)
            curate(db)
            curate(db)
            row = db.execute("SELECT count(*),close,volume FROM bars").fetchone()
            self.assertEqual(tuple(row), (1, 4, None))
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM snapshots WHERE kind='1min' AND status='ok'"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM processed WHERE status='duplicate'"
                ).fetchone()[0],
                1,
            )
            report(db, root)
            with (root / "coverage.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 98)
            db.close()

    def test_cursor(self):
        pages = list(windows_for(DAY, DAY - timedelta(days=30), "1min"))
        self.assertEqual(len(pages), 5)
        self.assertTrue(
            all(a[0] > b[0] for a, b in zip(pages, pages[1:], strict=False))
        )


class AdditionalChecks(unittest.TestCase):
    def test_scheduled_break_and_overnight_date(self):
        from bagel.research.curate import normalize, save_schedule, windows
        from bagel.research.store import cached

        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp))
            spec = SERIES["CL"]
            schedule = dict(
                timeZone="US/Eastern",
                sessions=[
                    dict(
                        refDate="20240311",
                        startDateTime="20240310-18:00:00",
                        endDateTime="20240311-12:00:00",
                    ),
                    dict(
                        refDate="20240311",
                        startDateTime="20240311-13:00:00",
                        endDateTime="20240311-17:00:00",
                    ),
                ],
            )
            save(db, "CL", 1, "schedule", [False], schedule)
            save_schedule(db, cached(db, "CL", 1, "schedule", [False]))

            def tick(ts):
                return dict(open=0, low=-42, high=1, close=-37, date=ts)

            params = ["end", "1 D", spec.field, spec.rth]
            save(
                db,
                "CL",
                1,
                "1min",
                params,
                [tick("2024-03-10 22:01:00+00:00"), tick("2024-03-11 16:01:00+00:00")],
            )
            data, flags = normalize(
                cached(db, "CL", 1, "1min", params), windows(db, 1, False), "2024-03-11"
            )
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0][5], "2024-03-11")
            self.assertIn("outside_session", flags)
            self.assertIn("nonpositive", data[0][-1])
            dparams = ["end", "1 Y", spec.field, spec.rth]
            save(db, "CL", 1, "1day", dparams, [tick("2024-03-11")])
            data, flags = normalize(
                cached(db, "CL", 1, "1day", dparams),
                windows(db, 1, False),
                "2024-03-11",
            )
            self.assertEqual(data[0][8] - data[0][7], 86400)
            self.assertEqual(datetime.fromtimestamp(data[0][7], UTC).hour, 21)
            self.assertFalse(flags)
            db.close()

    def test_moving_anchor_resumes_same_old_pages(self):
        from bagel.research.acquire import plan_windows

        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp))
            s = SERIES["SPX"]
            past = DAY - timedelta(days=40)
            original = list(plan_windows(db, s, 10, "1min", DAY, past))
            advanced = list(
                plan_windows(db, s, 10, "1min", DAY + timedelta(days=1), past)
            )
            self.assertEqual(advanced[1:], original)
            db.close()

    def test_signal_native_gaps_and_training(self):
        from bagel.research.features import native

        source = pd.DataFrame(
            dict(
                start=[0, 60, 600],
                end=[60, 120, 660],
                session=["2024-03-11"] * 3,
                close=[1, 2, 4],
                open=[1, 1, 2],
            )
        )
        values = native(source, "1min")
        self.assertAlmostEqual(values["return"].iloc[1], math.log(2))
        self.assertTrue(math.isnan(values["return"].iloc[2]))

    def test_intraday_us_asia_and_decision_bar(self):
        from bagel.research.panel import targets

        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp))
            save(db, "SPX", 416904, "contract", [], {"expiry": "", "local": "SPX"})
            schedule = dict(
                timeZone="America/New_York",
                sessions=[
                    dict(
                        refDate="20240311",
                        startDateTime="20240311-09:30:00",
                        endDateTime="20240311-16:00:00",
                    )
                ],
            )
            save(db, "SPX", 416904, "schedule", [True], schedule)
            bars = [
                dict(open=10, high=15, low=9, close=v, date=ts)
                for v, ts in [
                    (10, "2024-03-11 13:30:00+00:00"),
                    (11, "2024-03-11 13:59:00+00:00"),
                    (15, "2024-03-11 14:00:00+00:00"),
                ]
            ]
            save(db, "SPX", 416904, "1min", ["end", "1 D", "TRADES", True], bars)
            curate(db)
            event = targets(db, "US").iloc[0]
            self.assertEqual(
                event.decision,
                int(datetime(2024, 3, 11, 13, 25, tzinfo=UTC).timestamp()),
            )
            self.assertAlmostEqual(event.outcome, math.log(1.1))
            db.close()

    def test_provider_index_schedule_and_cash_break(self):
        from bagel.research.panel import cash_windows
        from bagel.research.registry import UNIVERSE

        ref = int(datetime(2026, 12, 28, tzinfo=UTC).timestamp())
        spans = cash_windows(
            UNIVERSE["markets"]["JP"]["equity"],
            [dict(session="2026-12-28", start=ref - 900, end=ref + 23460)],
        )
        self.assertEqual(len(spans), 2)
        self.assertEqual(spans[1]["start"] - spans[0]["end"], 3600)
        self.assertEqual(spans[0]["start"], ref)
        self.assertEqual(spans[1]["end"], ref + 23400)

    def test_immutable_checkpoint(self):
        from bagel.research.store import replay

        with tempfile.TemporaryDirectory() as tmp:
            db = database(Path(tmp))
            save(db, "SPX", 123, "1day", [], [1])
            save(db, "SPX", 123, "1day", [], [2])
            dest = database(Path(tmp) / "v1")
            replay(db, dest, 1)
            self.assertEqual(
                dest.execute("SELECT count(*) FROM snapshots").fetchone()[0], 1
            )
            with self.assertRaises(ValueError):
                replay(db, dest, 2)
            db.close()
            dest.close()
