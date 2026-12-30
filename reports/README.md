# Global history | Gateway run on 2026-12-29

**33 of 49 keys returned daily and minute bars.** Gateway qualified 65 physical contracts, including two dated deliveries per futures family. A later WTI retention check added a 66th contract. The [latest coverage](resumed/coverage.csv) lists all 98 key and interval combinations with physical IDs, price fields, observed dates, counts, gap measures, age and next steps.

| Acquisition | Checkpoint | Minute bars | Daily bars | Total |
|---|---:|---:|---:|---:|
| [probe](probe/coverage.csv) | 311 | 40,580 | 480 | 41,060 |
| [history](history/coverage.csv) | 1501 | 489,278 | 29,572 | 518,850 |
| [resumed](resumed/coverage.csv) | 1637 | 533,478 | 34,535 | 568,013 |

## Where data stops

* Gateway denied historical requests at both intervals for all 14 bilateral FX pairs and VXD. FX coverage is zero. The study cannot estimate currency transmission or control for observed dollar moves.
* Both SB contracts returned empty minute and daily responses, including the wider history check. The head request returned API code 162. Historical support remains unresolved.
* [Physical depth](resumed/depth.csv) distinguishes head hints from observed history. The older daily samples returned bars on 48 eligible contracts. The corresponding minute checks returned observations on 24 and empty responses on 24 dated futures. Head requests were omitted on the 15 denied IDs.
* All seven equity benchmarks received the deeper history pass. After the checkpoint restart the US and Japanese benchmarks and 11 accessible volatility indices received more pages. Other markets include shorter recent histories and distant samples. Full two-year minute coverage, complete expired chains and continuous ten-year daily histories across the universe remain incomplete. **Dates are endpoints.** Check session counts and missing slots before modeling.
* The [validation sample](resumed/validation.csv) compares 207 recent contract sessions. There were 24 exact matches, 91 incomplete or thin sessions and five missing daily comparators. Another 80 futures comparisons merit a settlement review and 11 index comparisons merit a close or filter review. Curation excluded an incomplete or post-expiry crude daily observation. See [issues](resumed/issues.csv). Product notice and settlement calendars remain incomplete.

## Opening study at checkpoint 1501

**None of the 138 predictors and lag combinations improved on the training-mean forecast with family-wise significance at 5%.** The [walk-forward results](study/evaluation.csv) have a minimum adjusted p-value of 0.315. Only 37 comparisons had positive gains. Samples range from 16 to 37 forecasts per test. More observations are needed before interpreting the slopes.

| Source | Opening target | Source bars | Test forecasts | MSE gain (bp²) | 95% interval (bp²) | Adjusted p |
|---|---|---|---:|---:|---:|---:|
| SPX | N225 | 1day | 35 | 9,030.45 | -137.65 to 18,198.56 | 1.00 |
| SPX | N225 | 1min | 29 | 8,163.98 | -3,509.83 to 19,837.79 | 1.00 |
| N225 | SPX | 1day | 37 | 16.62 | -20.09 to 53.33 | 1.00 |
| N225 | SPX | 1min | 34 | -26.77 | -48.53 to -5.02 | 1.00 |

Positive gain means lower prediction error than the moving training mean. These four rows use observations available at the current decision. Intervals are pointwise. Adjusted p-values cover the full set of comparisons, including related benchmarks.

The [example](study/example.csv) shows a US decision with source-session dates and UTC availability. The full local panel contains 10,521 feature rows, spanning 93 US and 90 Japanese openings. Every feature passed both timing guards. One early sample per market is separated from the recent block by a large gap. Most targets come from August through December 2026. The last fifth of each target calendar stayed out of forecasting. Availability times are modeled and the historical observations may contain revisions.

## Replay

Follow the [runbook](../plans/global-history.md) for a new acquisition. These commands reproduce the saved checkpoints without Gateway from the original local catalog.

```bash
uv run --locked bagel-research report --through 311 --out reports/probe
uv run --locked bagel-research report --through 1501 --out reports/history
uv run --locked bagel-research report --through 1637 --out reports/resumed
uv run --locked bagel-research evaluate --through 1501
```

The last command writes the panel, opening outcomes, curve diagnostics and study to `research/replay/1501/evaluate/` under the configured catalog. The [alignment summary](study/aligned_coverage.csv), [contracts](resumed/contracts.csv) and [provenance](resumed/provenance.json) document this run. The separate restart check is excluded from the frozen study.
