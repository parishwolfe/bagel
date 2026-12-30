# Global history and opening returns

The [handoff](Bagel_Codex_Handoff.md) defines the economic series. The [registry](../src/bagel/research/universe.json) identifies the first 49 logical keys. Each key has independent permission and history outcomes at two resolutions. A successful lookup establishes identity only.

## Run from the repository root

Use the existing Gateway settings. The default client ID is the configured base plus 70. Pick another positive unused ID with `--client-id` when needed. The process connects to the configured socket, requires a server clock, and requests only instrument and historical information. It omits the order and account startup synchronization.

```bash
uv sync --locked
uv run --locked bagel-research probe
uv run --locked bagel-research backfill --eligible
```

The probe asks for the last completed session at one-minute granularity and a 10-day daily window. The backfill checks head timestamps, requests overlapping years and weeks, and resumes each contract and interval independently. Targets are ten years daily and two years intraday. A request near the boundary may include earlier observations. Expired futures are subject to a separate provider retention limit. Available contracts, publication starts, pacing and permissions constrain actual coverage. Use one writer per catalog. Allow enough disk for compressed raw responses, current rows, immutable Parquet batches and derived data.

For a bounded pass and independent depth samples use these commands.

```bash
uv run --locked bagel-research backfill --eligible --current --windows 1
uv run --locked bagel-research sample --eligible --current
uv run --locked bagel-research backfill --keys CL --expired 1 --windows 1
```

* `--windows` budgets new pages per resolution per contract. `--current` selects the first two unambiguous live deliveries. Without that limit, backfill also requests dated expired contracts returned by discovery. `--eligible` requires at least one curated observation at the key level. Omit it to retry an unmatched or previously denied key after diagnosing access.
* `sample` uses cached head hints to test one session near the minute target and a short daily sample near the daily target. The head describes the price field and policy. It cannot prove availability of a particular bar size.
* Retries have deadlines, spacing and jitter. A single queue issues requests. Head queries are spaced by at least 10.2 seconds. Identical queries wait 15.1 seconds. Stop with Ctrl-C. Completed pages are committed independently. A new cutoff fills forward from the original anchor and older cursors continue backward. `--refresh` refetches observations for settlement or other revisions. Repeating an unchanged successful page uses the cache.
* `--keys SPX N225` limits a command to the two benchmarks. Repeating a key does not duplicate requests. `--root` selects another research catalog and `--out` selects the export folder.

Run validation, feature construction and evaluation without a Gateway.

```bash
uv run --locked bagel-research report
uv run --locked bagel-research panel
uv run --locked bagel-research evaluate
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check src/bagel/research tests
uv run --locked ruff format --check src/bagel/research tests
```

## Reading coverage

The [initial report](../reports/probe/coverage.csv) was captured before deeper history. The [history report](../reports/history/coverage.csv) counts unique physical bars. Parallel deliveries are separate observations. Their slot counts add across expiries. Coverage contains dates, elapsed hours since last bar end, request policy, diagnostic state and next action. Permission observed means the provider returned observations for that request.

A separate within-session column counts missing minutes for days with minute observations, excluding the unfilled interval between samples. Check `depth.csv` for the head, physical dates, distinct sessions and independent depth samples. **The first and last date can bracket a large unrequested interval.** A distant sample does not imply continuous coverage. Missing slots count schedule minutes or session dates between the observed extremes on stored schedules. Sparse quotes and settlement-only sessions can contribute. Gaps without schedules are unmeasured. Inspect `issues.csv` for failed requests and discarded observations, including retried pages. `validation.csv` compares up to five recent sessions per physical contract. Differences are minute aggregate minus provider daily. Compare start/end coverage, auction filters, sparse prints, official closes and settlement timing separately. Daily futures may settle differently from the last print. No bar is corrected from this comparison.

The registry stores query constraints in [instruments.csv](../src/bagel/research/instruments.csv) and constructs CASH queries from the two three-letter currencies. Match security, venue, currency, description and supplied conId. Dated futures additionally require a local symbol, date, class, positive minimum tick and the standard multiplier. Descriptive hits on a failed lookup require manual examination. The contract report retains verified names, venue hours, timestamps and units. The broader [markets](../src/bagel/research/markets.csv), [commodities](../src/bagel/research/commodities.csv), [crosses](../src/bagel/research/crosses.csv) and [controls](../src/bagel/research/controls.csv) are discovery leads. Blank cells are unknown. Treat mainland and offshore renminbi separately, keep Hong Kong listing currency distinct from the offshore factor, and deduplicate regional volatility exposures. Join end-of-day-only index releases after publication.

## Storage and timing

Bagel's catalog root contains a separate `research/` subtree. The installed Nautilus historical facade lacks server-clock, dated schedule and head requests. Its strategy bars lack revision, release and missing-volume fields. The read-only adapter uses ib_async 3.1. SQLite stores compressed normalized API responses, including provider dates, contract candidates, request arguments, acquisition clock, failures and schedules. The `bars` table shows the latest validated observation per IBKR ID, resolution, field, RTH policy and UTC start. Retrieve the exact price payload with the snapshot ID and `store.unpack`. Parquet partitions under `snapshots/key/conId/resolution` preserve published batches. Query the current table for deduplicated values. Overlap files can contain older revisions. The research command writes under the configured catalog path without converting nullable volumes to execution volume.

`provenance.json` records versions, input hashes, server clock and replay checkpoint. To reconstruct a frozen version, use the same catalog with `--through N` in an offline command. The first run copies the immutable requests through that ID to a new replay directory. It then rebuilds the normalized data. The checkpoint requires the local catalog. Retain the original database, its WAL while open, and this code revision. Use SQLite backup for a live copy.

* Gateway supplies HISTORICAL SCHEDULE session dates, breaks and instants. Convert using the returned timezone with IANA rules. Policies are regular hours for cash indices and all hours for FX and futures. Provider index dissemination can span a cash break. Exclude the wider Japanese pre-open and lunch quotes from minute signals using [JPX cash hours](https://www.jpx.co.jp/english/corporate/news/news-releases/1030/20230920-01.html). Preserve the original observations in storage.
* Modeled usable times are one minute after each minute closes, one hour after index and FX daily closes and 24 hours after futures closes. These are assumptions for historical replay. Actual first publication and vintage history are unknown. IBKR revisions may arrive later. Avoid interpreting these panels as evidence of real-time delivery speed. Raw snapshots retain retrieval times.
* At each decision use the newest eligible completed observation by physical series. Carry its age, publication estimate, contract, native session, stale-run flag and local market state. Repeated values at successive decisions retain a level with a missing prediction signal. Age caps are 24 hours for minutes and four days for daily data. Returns use the incoming contract's own observations. Missing minutes break multi-minute horizons. Stale runs flag five repeated closes.
* The daily research curve excludes an expiry 14 calendar days before the earliest verified first notice or last trade. This fixed lead uses no same-day volume. The broker did not supply verified notice dates or settlement types in this run. The model uses the last-trade field alone when notice is unknown. A spread requires matching bar boundaries. Preserve outright prices, outgoing/incoming overlap, raw gap and expiry distance. Negative and zero prices retain arithmetic changes. Ratios and log changes require both positive prices. This calendar convention is for research only. A missing incoming quote does not promote another delivery.

## Opening study

At 09:25 New York time and 08:55 Tokyo time, construct a panel of information already usable at that instant. The target is log return from the first minute open within five minutes of 09:30 or 09:00 respectively to the last close ending exactly 30 minutes after the scheduled open. Drop sessions lacking either endpoint. Each location uses its own calendar. Store outcomes separately. Concurrent means the source is trading and its observation ended within two minutes of the decision.

The panel includes native log moves, point changes, session moves, rolling z-scores and realized variation. Volatility predictors use point changes. Other daily predictors use local close-to-close log changes. Intraday predictors use observed session-open moves. No inverse FX observations are added. FX metadata flags managed currencies, USD legs, shared quotes and triangles. The same underlying and repeated currencies are exposure labels, never independent votes.

Evaluation tests each eligible physical feature against each opening target at zero and one prior decision. It excludes the target's own family and splits coincident and sequential observations. Tests require 30 development observations and at least 10 predictions. The final fifth of each target calendar is excluded before estimation. Five increasing training windows fit feature means, scales and a univariate slope, skipping one decision at each boundary and requiring known training outcomes. The baseline forecasts the training mean. Reported gains are reductions in out-of-sample squared error in squared basis points. Intervals use five-lag Bartlett HAC estimates. Bonferroni adjusts across the reported tests. Treat estimates as exploratory with correlated exposures, incomplete sessions, modeled availability and small samples.

## Reference and candidate checks

* [IBKR historical bars](https://www.interactivebrokers.com/docs/tws-api/doc/md/historical-bars), [head requests](https://www.interactivebrokers.com/docs/tws-api/doc/md/earliest-data-point) and [retention and pacing](https://www.interactivebrokers.com/docs/tws-api/doc/md/market-data-limitations) guide duration, session, cancellation and expiry choices. The [Brent symbol at IBKR](https://www.interactivebrokers.com/support/faq/content/ticker-brent-crude-oil-futures-37135020) is COIL. The [ICE specification](https://www.ice.com/products/219) describes the EFP delivery and cash settlement option.
* [Volatility definitions](../src/bagel/research/volatility.csv) record option markets, tenor, methodology and publication hints. Verify any pending cadence before event timing work. The requested IB bars sample published indices. Provider labels and timestamps are retained independently.
* [CME CVOL](https://www.cmegroup.com/market-data/cme-group-benchmark-administration/cme-group-volatility-indexes-faq.html) includes futures-option benchmarks for GC, SI, HG, CL, NG, ZC, ZW and ZS. Record each underlying separately. Check DataMine end-of-day access and streaming licensing separately. The [CME market data policies](https://www.cmegroup.com/market-data/license-data/information-policies.html) distinguish licensing by use. Check the [candidate list](../src/bagel/research/candidates.csv) before extending the registry. Entitlement and publication lag are open for each product.
* [BIS effective exchange rates](https://data.bis.org/topics/EER) include broad and narrow daily nominal series. Record release timestamp, reference date and archived vintage separately using the release calendar. Require a known publication lag before use. These optional series have no authenticated observations in this run.
