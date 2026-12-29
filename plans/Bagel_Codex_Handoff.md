# Bagel | Global market data acquisition

Prepared 2026-12-29 · IBKR Gateway · Research handoff for Codex

## Assignment for Codex

Inspect the existing Bagel repository, its instructions, data model, IBKR adapter, configuration and tests first. Reuse what works. Implement a resumable historical data pipeline to study whether movements in one market precede movements in others. Start with the 49 unique series below. Preserve the broader universe as a discovery catalog. Work in the project's existing language and conventions. If there is no project, start with a small Python package, a declarative registry and a command-line interface.

Keep this work read-only at the broker. No orders, account changes, purchases of data subscriptions or watchlist changes. Prefer data already available to the account. Report missing permissions and actual coverage by instrument. Do not assume a target is available for free. Do not silently replace a missing index with an ETF, an ETF with a future, or implied volatility with realized volatility.

First deliver a contract and coverage report from a small probe. Continue with eligible history, validation and a reproducible research panel. Keep the raw data useful independently of any prediction model.

## 1. Research design

For each economy, capture three separate observations.

1. Domestic equity benchmark in its own trading session. SPY is the US ETF analogy. SPX is the US benchmark selected for the first panel.
2. Forward-looking option-implied volatility for that benchmark, preferably near 30 calendar days. Store the underlying, tenor, methodology and publication frequency. Index points and changes in points are separate fields.
3. Currency strength. Keep the conventional quote, then derive a consistently signed return. DX is a USD basket futures family. A bilateral FX rate and a basket measure different exposures.

Layer in globally traded commodities, cross-currency pairs and additional US volatility series. The research hypothesis is that equity, volatility and FX changes propagate across trading sessions. Test both directions. The approximate sequence Australia → Japan → Hong Kong/mainland China → India → Europe → Americas → next Australian session includes overlapping hours, holidays, breaks and daylight-saving shifts. Determine actual order from timestamps.

US-listed ETFs are optional instruments for US-hour analysis. They often track different baskets, include currency effects and respond to news after the local close. Keep their own timestamps and identifiers. Treat the ETF column throughout as a search aid, with current listing status and benchmark to verify.

## 2. Exact first acquisition set

The following block is valid JSON. Values are research keys. Resolve them by type, exchange and currency before sending any data request. The market table repeats EURUSD intentionally. Fetch it once.

```json
{
  "markets": {
    "US": {"equity":"SPX",    "vol":"VIX",  "fx":"DX"},
    "EU": {"equity":"ESTX50", "vol":"V2TX", "fx":"EURUSD"},
    "DE": {"equity":"DAX",    "vol":"V1X",  "fx":"EURUSD"},
    "CH": {"equity":"SMI",    "vol":"V3X",  "fx":"USDCHF"},
    "JP": {"equity":"N225",   "vol":"NKVI", "fx":"USDJPY"},
    "HK": {"equity":"HSI",    "vol":"VHSI", "fx":"USDHKD"},
    "AU": {"equity":"XJO",    "vol":"XVI",  "fx":"AUDUSD"}
  },
  "commodities": ["CL","B","NG","RB","HO","GC","SI","HG","PL","PA","ZC","ZW","ZS","KC","SB"],
  "additional_volatility": ["GVZ","OVX","VXN","RVX","VXD"],
  "additional_fx": ["USDCNH","USDCAD","GBPUSD","EURJPY","AUDJPY","GBPJPY","EURCHF","AUDCAD","AUDNZD"]
}
```

Inventory check — 7 equity indices + 12 volatility indices + 14 bilateral FX pairs + 1 dollar index family + 15 commodity families = **49**. This gives 1,176 unordered pairs and 2,352 ordered pairs per lag before exclusions. These are logical series. Dated futures, alternate prices and auxiliary ETFs add physical contracts. SPY is an optional control outside the 49.

## 3. Broker discovery evidence

The authenticated IBKR connector returned these matches on 2026-12-29. Revalidate contract details locally. These are discovery results only. No historical depth, streaming access or subscriptions were established. A Java listener was observed on port 4002. The previous session could not open the local socket. The connector and local Gateway are separate connections.

| Market | Equity key | IBKR conId | Volatility key | IBKR conId | Volatility benchmark |
|---|---|---:|---|---:|---|
| US | SPX | 416904 | VIX | 13455763 | Cboe S&P 500 VIX |
| Eurozone | ESTX50 | 4356500 | V2TX | 35913933 | VSTOXX |
| Germany | DAX | 825711 | V1X | 35842460 | VDAX |
| Switzerland | SMI | 1328305 | V3X | 35913404 | VSMI |
| Japan | N225 | 14087999 | NKVI | 103369181 | Nikkei 225 VI |
| Hong Kong | HSI | 1328298 | VHSI | 89373032 | Hang Seng Volatility Index |
| Australia | XJO | 46610746 | XVI | 132520022 | S&P/ASX 200 VIX |

| Key | IBKR conId | Instrument | Type or use |
|---|---:|---|---|
| SPY | 756733 | SPDR S&P 500 ETF Trust | STK, ARCA primary, optional |
| VXN | 13455757 | Nasdaq 100 implied volatility | IND |
| RVX | 41492901 | Russell 2000 implied volatility | IND |
| VXD | 33716359 | Dow Jones Industrial Average implied volatility | IND |
| GVZ | 55779501 | Cboe gold ETF volatility | IND, GLD options |
| OVX | 53485110 | Cboe crude oil ETF volatility | IND, USO options |
| DX | 49315275 | NYBOT US Dollar FX underlying | discovery handle for futures, resolve each expiry |

Exchange hints from discovery include CBOE for SPX/VIX, EUREX for ESTX50/V2TX, DAX/V1X and SMI/V3X, OSE.JPN for N225/NKVI, HKFE for HSI/VHSI and ASX for XVI. Confirm the exchange for each conId individually. Record the price vs total-return convention, particularly the German DAX performance index. The separate DAX price index candidate is DAXKI, conId 73473565.

A symbol match alone can be misleading. DAX is also an ETF. HSI has unrelated stock matches. IBKR still returned a legacy VCAC record even though Euronext discontinued that index. Require a matching description, security type and actual observations. Search by descriptive name when local tickers fail.

## 4. Broader market catalog

A dash means no dependable local series was established in the initial pass. It does not establish absence. Rows outside the first set are candidates. Some currencies have restricted access, capital controls, pegs or limited spot availability. Preserve missingness explicitly.

| Region | Market | Local benchmark | US ETF proxy | Implied volatility candidate | FX reference |
|---|---|---|---|---|---|
| Americas | US | S&P 500 | SPY | VIX | DXY / DX futures |
| Americas | US technology-heavy | Nasdaq 100 | QQQ | VXN | DXY |
| Americas | US small caps | Russell 2000 | IWM | RVX | DXY |
| Americas | US industrial average | DJIA | DIA | VXD | DXY |
| Americas | Canada | S&P/TSX 60 | EWC | VIXI | USD/CAD |
| Americas | Mexico | S&P/BMV IPC | EWW | — | USD/MXN |
| Europe | Eurozone | EURO STOXX 50 | FEZ | VSTOXX | EUR/USD |
| Europe | Germany | DAX 40 | EWG | VDAX | EUR/USD |
| Europe | UK | FTSE 100 | EWU | FTSE 100 IVI, daily | GBP/USD |
| Europe | France | CAC 40 | EWQ | VSTOXX regional proxy | EUR/USD |
| Europe | Switzerland | SMI | EWL | VSMI | USD/CHF |
| Europe | Italy | FTSE MIB | EWI | FTSE MIB IVI, daily | EUR/USD |
| Europe | Spain | IBEX 35 | EWP | VIBEX | EUR/USD |
| Europe | Netherlands | AEX | EWN | VSTOXX regional proxy | EUR/USD |
| Europe | Sweden | OMX Stockholm 30 | EWD | — | USD/SEK |
| Europe | Norway | OBX | ENOR | — | USD/NOK |
| Europe | Denmark | OMX Copenhagen 25 | EDEN | — | USD/DKK |
| Europe | Poland | WIG20 | EPOL | — | USD/PLN |
| Europe | Turkey | BIST 100 | TUR | — | USD/TRY |
| Asia-Pacific | Japan | Nikkei 225 | EWJ | Nikkei VI | USD/JPY |
| Asia-Pacific | Mainland China | CSI 300 | ASHR | — | USD/CNH, offshore proxy |
| Asia-Pacific | Offshore China | HSCEI | FXI | VHSCEI | USD/CNH |
| Asia-Pacific | Hong Kong | Hang Seng | EWH | VHSI | USD/HKD |
| Asia-Pacific | South Korea | KOSPI 200 | EWY | VKOSPI | USD/KRW |
| Asia-Pacific | Taiwan | TAIEX | EWT | Taiwan VIX | USD/TWD |
| Asia-Pacific | India | NIFTY 50 | INDA | India VIX | USD/INR |
| Asia-Pacific | Australia | S&P/ASX 200 | EWA | XVI | AUD/USD |
| Asia-Pacific | New Zealand | NZX 50 | ENZL | — | NZD/USD |
| Asia-Pacific | Singapore | Straits Times | EWS | — | USD/SGD |
| Asia-Pacific | Indonesia | Jakarta Composite | EIDO | — | USD/IDR |
| Asia-Pacific | Thailand | SET | THD | — | USD/THB |
| Asia-Pacific | Malaysia | KLCI | EWM | — | USD/MYR |
| Asia-Pacific | Philippines | PSEi | EPHE | — | USD/PHP |
| Americas | Brazil | Ibovespa | EWZ | S&P/B3 Bovespa VIX | USD/BRL |
| Americas | Argentina | MERVAL | ARGT | — | USD/ARS |
| Americas | Chile | IPSA | ECH | — | USD/CLP |
| Americas | Colombia | MSCI COLCAP | GXG | — | USD/COP |
| Americas | Peru | S&P/BVL Peru General | EPU | — | USD/PEN |
| Africa | South Africa | JSE Top 40 | EZA | SAVI, verify current publication | USD/ZAR |
| Middle East | Israel | TA-35 | EIS | VTA35 | USD/ILS |
| Middle East | Saudi Arabia | TASI | KSA | — | USD/SAR |
| Middle East | UAE | DFM General | UAE | — | USD/AED |
| Middle East | Qatar | QE Index | QAT | — | USD/QAR |

Keep mainland CNY and offshore CNH distinct. HSCEI constituents trade in Hong Kong, so retain HKD as listing currency separately from the CNH macro factor. Store VSTOXX once if shared. Euronext discontinued VCAC and VAEX on 2021-01-01. End-of-day IVI values must be joined only after publication.

## 5. Commodity discovery catalog

These are exchange roots or product search hints, not qualified IBKR contracts. Especially for Brent, grains, soft commodities and lumber, confirm the venue, multiplier, currency, product description and local symbol. A bare B can resolve to an unrelated stock. ETF proxies have their own holdings, expenses and roll behavior.

| Group | Product | Root | Venue | US proxy |
|---|---|---|---|---|
| Energy | WTI crude oil | CL | NYMEX | USO |
| Energy | Brent crude oil | B | ICE Europe | BNO |
| Energy | Henry Hub natural gas | NG | NYMEX | UNG |
| Energy | RBOB gasoline | RB | NYMEX | UGA |
| Energy | Heating oil / ULSD | HO | NYMEX | — |
| Energy | Low sulfur gasoil | G | ICE Europe | — |
| Metals | Gold | GC | COMEX | GLD |
| Metals | Silver | SI | COMEX | SLV |
| Metals | Copper | HG | COMEX | CPER |
| Metals | Platinum | PL | NYMEX | PPLT |
| Metals | Palladium | PA | NYMEX | PALL |
| Metals | Aluminum | ALI | COMEX | — |
| Metals | Iron ore | TIO | COMEX | — |
| Agriculture | Corn | ZC | CBOT | CORN |
| Agriculture | Chicago SRW wheat | ZW | CBOT | WEAT |
| Agriculture | Soybeans | ZS | CBOT | SOYB |
| Agriculture | Soybean oil | ZL | CBOT | — |
| Agriculture | Soybean meal | ZM | CBOT | — |
| Agriculture | Oats | ZO | CBOT | — |
| Agriculture | Rough rice | ZR | CBOT | — |
| Softs | Coffee C | KC | ICE US | — |
| Softs | Sugar No. 11 | SB | ICE US | CANE |
| Softs | Cocoa | CC | ICE US | — |
| Softs | Cotton No. 2 | CT | ICE US | — |
| Softs | Frozen concentrated orange juice | OJ | ICE US | — |
| Forestry | Lumber | LBR | CME | — |
| Livestock | Live cattle | LE | CME | — |
| Livestock | Feeder cattle | GF | CME | — |
| Livestock | Lean hogs | HE | CME | — |

### Futures and volatility

- Resolve dated FUT contracts. Collect nearby and second eligible expiry where possible, then optionally the third. Retain raw unadjusted bars by expiry. Store first notice when applicable, last trade, settlement type, tick size, units, multiplier, roll date and reason. Never infer missing notice dates from a ticker.
- Use a documented point-in-time roll rule. A suggested baseline is a fixed number of exchange sessions before the earlier relevant delivery or trading cutoff. Verify product calendars first. If using liquidity, decide from previously completed sessions. Never use today's final volume to choose this morning's contract.
- Compute returns within the same expiry at each step. On a switch use the incoming contract's prior comparable price. Flag missing overlap. Preserve the raw roll gap separately. Avoid log returns and ratios when either price is nonpositive. Include an explicit test for negative WTI prices.
- Keep near and next prices synchronized. Store spread F2 − F1 and, where defined, relative spread F2/F1 − 1. Positive spread denotes contango between these two maturities. Retain days between expiries. Keep provider continuous history separately labeled if used. It cannot supply a historical term structure by itself.
- GVZ measures GLD option-implied volatility and OVX measures USO option-implied volatility. Explore CME CVOL for gold, silver, copper, WTI, natural gas, corn, wheat and soybeans. Check feed, license, frequency and underlying independently. Do not assume identical methodologies or splice the series.

## 6. Foreign exchange

Additional cross candidates from the original plan, including some already in phase one.

| European and related | Asia-Pacific and related | Commodity currency and related |
|---|---|---|
| EUR/GBP | EUR/JPY | AUD/CAD |
| EUR/CHF | GBP/JPY | AUD/NZD |
| GBP/CHF | AUD/JPY | CAD/NOK |
| EUR/SEK | NZD/JPY | AUD/CHF |
| EUR/NOK | CAD/JPY | NZD/CAD |
| NOK/SEK | CHF/JPY | CAD/CHF |
| EUR/PLN | AUD/CNH | EUR/AUD |
| GBP/AUD | EUR/CNH | EUR/CAD |

For A/B, price is units of B per unit of A. Try CASH with symbol A, currency B and IDEALPRO where available. Probe MIDPOINT. Do not treat FX midpoint as an executable bid or ask. Keep the original direction, base, quote, price source and timestamp.

- Inverse close = 1 / close. Invert OHLC as (1/open, 1/low, 1/high, 1/close). Inverse bid = 1/ask and inverse ask = 1/bid.
- For positive prices, r(A/B) = ln(P[t]/P[t−1]) and r(B/A) = −r(A/B). Example: USD/JPY rising means negative JPY strength against USD. EUR/USD rising means positive EUR strength against USD.
- Do not count deterministic inverses as independent observations. Keep observed crosses distinct from synthetic crosses. For synchronized quotes, EUR/JPY = EUR/USD × USD/JPY. Flag triangular identities and shared denominators before interpreting correlations.
- For an optional daily basket comparison investigate BIS nominal effective exchange rates. Record publication lag and vintage. Avoid treating DXY, DX futures and a BIS trade-weighted series as identical. Flag managed exchange rates such as HKD separately.

## 7. Implementation sequence

### A. Connect and qualify

1. Read existing configuration. Suggested local defaults are 127.0.0.1 and port 4002, with an unused configurable client ID. Confirm the actual session with an API handshake and server time. Do not switch automatically to another account or port. Log no account identifiers or credentials.
2. Build a versioned registry. Separate logical series ID, provider contract ID and derived feature ID. Store asset type, security type, symbol, local symbol, exchange, primary exchange, currency, timezone, calendar, trading hours, underlying, expiry, units, quote direction, source and verification timestamp.
3. Use contract details to validate the known IDs and discover the rest. Require an unambiguous match. For unmatched rows retain the search terms, candidates and failure. Do not resolve ambiguous names by taking the first result.
4. Probe one completed local trading day at one-minute resolution and a short daily window for each eligible instrument. Try TRADES for indices and futures where supported, MIDPOINT for FX. Record the actual field used. Treat absent index volume as null. Validate timestamps and the last completed session. Check head timestamps where supported, then sample older windows to establish accessible depth.

### B. Backfill and persist

Research targets from prior planning are up to two years of one-minute bars and ten years of daily bars, subject to actual availability. Use the last completed session as the default cutoff. Probe both intervals independently. A partial history is still useful. Document the earliest and latest retrieved observations per resolution. Do not synthesize minute bars from daily closes.

- Follow the installed API version's duration/bar-size combinations and pacing guidance. Start conservatively with a bounded queue, per-request timeout, deduplication and backoff with jitter. Cancel abandoned requests and checkpoint completed partitions. Distinguish broker outage, pacing, permission denial, invalid contract, closed market and no history.
- Page backward with a small overlap. Detect a cursor that stops advancing. Make retries idempotent. Keep successful acquisitions when another market fails. Record unavailable expired contracts and history restrictions explicitly.
- Use the project storage layer. A fallback is partitioned Parquet plus a small SQLite manifest. Keep immutable raw responses or versioned normalized snapshots, a curated layer and derived panels separate. Never overwrite distinct sessions or price types.
- Suggested unique key is provider, physical contract, bar size, price type, session policy and bar start UTC. For daily data retain exchange session date as the canonical date. Include data version or revision history for late settlements.
- Store open, high, low, close, nullable volume, optional VWAP and count, session date, start/end UTC, earliest usable time, retrieval time, source timezone and quality flags. Distinguish actual publication times from conservative modeled availability. Keep provider timestamps for audit.

### C. Align without leakage

Convert each venue's actual schedule to UTC with IANA timezones. Handle lunch breaks, half days, daylight-saving mismatches, overnight futures and FX weekends. Preserve local session dates. Daily bars may be labeled only by date. Derive availability from the applicable close or later release, never midnight by default.

At decision time T, use only bars whose end and availability are both at or before T. Perform backward as-of joins with age and market-open flags. Keep stale values separate from fresh returns. Never fill closures with zero returns or backfill from a future opening. Calculate returns in each native series before cross-market alignment.

Example experiment: at 09:25 America/New_York on each US trading day, capture completed Asian session returns, European returns through the last available bar, FX moves and volatility changes. Predict the SPX 09:30–10:00 return using the first valid opening observation and a fixed end convention. Exclude all data released after 09:25 from predictors. Test the reverse direction at the next Asian open using only US observations already available there.

### D. Validate and evaluate

- Check duplicate keys, ordering, OHLC bounds, nonfinite values, unexplained gaps, stale runs, currency orientation, expiration boundaries and mixed price conventions. Compare a sample of minute aggregates with daily figures under the same session policy. Explain settlement differences.
- Initial features may include 1, 5, 15, 30 and 60-minute returns, open-to-close and overnight moves, volatility point changes, past-only rolling z-scores, realized volatility, curve spreads and session overlap. Label each feature's horizon and timestamp. For nonpositive prices retain arithmetic changes.
- Test ordered lead/lag effects against simple baselines. Separate concurrent from sequential sessions. Account for shared USD exposure, repeated regional indices and deterministic FX relationships. Use chronological walk-forward evaluation, train-only scaling, a gap for overlapping targets, multiple-testing controls and an untouched final period. Report sample sizes, out-of-sample effect sizes and uncertainty. Treat patterns as hypotheses.

## 8. Completion checks for Codex

- [ ] Registry parses to 49 unique initial research keys. Expanded catalog and optional controls remain separate.
- [ ] A single documented command can run discovery and a small probe. Another resumes the backfill. An offline mode can run fixture tests without Gateway.
- [ ] Coverage report has one row per initial key and resolution, including failures. Include actual contracts, provider, dates, bar counts, gaps, freshness, permission state and next actionable diagnostic.
- [ ] Repeating an overlapping download creates no duplicate bars. A simulated interruption resumes cleanly.
- [ ] Tests cover inverse OHLC, sign convention, repeated EURUSD, holidays, differing DST transitions, lunch breaks, daily publication lag, contract rolls, negative prices and look-ahead prevention.
- [ ] Deliver the registry, implementation, tests, coverage report, example aligned panel, provenance and exact reproduction commands. Summarize what ran against Gateway versus fixtures. State any remaining data gaps plainly.

## 9. Reference links

Use the current provider documentation when qualifying contracts and planning requests.

- [IBKR TWS API documentation](https://www.interactivebrokers.com/campus/ibkr-api-page/twsapi-doc/) and [IBKR currency markets](https://www.interactivebrokers.com/en/trading/forex.php)
- [Cboe VIX](https://www.cboe.com/tradable-products/vix/) and [Montréal Exchange VIXI](https://www.m-x.ca/)
- [VSTOXX](https://stoxx.com/index/V2TX/) and [FTSE UK and Italian IVI](https://www.lseg.com/en/ftse-russell/indices/implied-vol)
- [Nikkei 225 VI](https://indexes.nikkei.co.jp/en/nkave/index/profile?cid=5&idx=nk225vi), [India VIX](https://www.nseindia.com/static/products-services/indices-indiavix-index), [Taiwan VIX](https://www.taifex.com.tw/indes/index_eng.aspx) and [ASX 200 VIX](https://www.spglobal.com/spdji/en/indices/indicators/sp-asx-200-vix/)
- [HSCEI volatility factsheet](https://www.hsi.com.hk/static/uploads/contents/en/dl_centre/factsheets/vhsceie.pdf) and [VTA35](https://market.tase.co.il/en/market_data/index/598/about)
- [ICE Brent](https://www.ice.com/products/219/Brent-Crude-Future), [CME Group](https://www.cmegroup.com/) and [BIS effective exchange rates](https://data.bis.org/topics/EER)
