"""Pre-specified directional tests. Reserve the final fifth before fitting anything."""

import math

import numpy as np
import pandas as pd


def walk_forward(frame):
    """Retune mean, scale and slope on strictly earlier targets in five blocks."""
    forecasts = []
    n = len(frame)
    for test in np.array_split(np.arange(max(15, n // 2), n), 5):
        if not len(test):
            continue
        split = frame.iloc[test[0]].decision
        train = frame.iloc[: test[0] - 1]
        train = train[train.target_known < split]
        if len(train) < 12:
            continue
        center = train.signal.mean()
        scale = train.signal.std()
        if not scale or not math.isfinite(scale):
            continue
        base = train.outcome.mean()
        x = (train.signal - center) / scale
        slope = x.dot(train.outcome - base) / x.dot(x)
        hold = frame.iloc[test].copy()
        hold["prediction"] = base + slope * (hold.signal - center) / scale
        hold["baseline"] = base
        hold["slope"] = slope
        forecasts.append(hold)
    return pd.concat(forecasts) if forecasts else pd.DataFrame()


def estimate(data):
    """HAC uncertainty on paired improvement in squared prediction error."""
    values = (data.outcome - data.baseline) ** 2 - (data.outcome - data.prediction) ** 2
    n = len(values)
    centered = values.to_numpy() - values.mean()
    variance = centered @ centered
    for lag in range(1, min(6, n)):
        variance += 2 * (1 - lag / 6) * (centered[lag:] @ centered[:-lag])
    se = math.sqrt(max(0, variance)) / n
    p = math.erfc(abs(values.mean()) / (se * math.sqrt(2))) if se else 1
    return dict(
        test_n=n,
        mean_slope_bp=data.slope.mean() * 10000,
        mse_gain_bp2=values.mean() * 1e8,
        lower_bp2=(values.mean() - 1.96 * se) * 1e8,
        upper_bp2=(values.mean() + 1.96 * se) * 1e8,
        p=p,
    )


def study(frame, out):
    results = []
    for target, block in frame.groupby("target"):
        dates = sorted(block.decision.unique())
        boundary = dates[int(len(dates) * 0.8)]
        development = block[
            (block.decision < boundary)
            & (block.target_known < boundary)
            & (block.series != target)
        ]
        dates_in_order = sorted(development.decision.unique())
        for feature, series in development.groupby("feature_id"):
            if series.family.iloc[0] == target:
                continue
            ordered = series.sort_values("decision").set_index("decision")
            ordered = (
                ordered.reindex(dates_in_order)
                .sort_index()
                .rename_axis("decision")
                .reset_index()
            )
            # Lag 1 uses the preceding decision's signal, never a shifted outcome.
            for lag in (0, 1):
                sample = ordered.copy()
                sample["signal"] = sample.signal.shift(lag)
                sample["overlap"] = sample.concurrent.shift(lag)
                for overlap, subset in sample.dropna(
                    subset=["signal", "outcome"]
                ).groupby("overlap"):
                    sample = subset
                    if len(sample) < 30:
                        continue
                    forecast = walk_forward(sample)
                    if len(forecast) < 10:
                        continue
                    results.append(
                        dict(
                            target=target,
                            predictor=feature,
                            lag_decisions=lag,
                            family=sample.family.iloc[0],
                            usd_leg=sample.usd_leg.iloc[0],
                            local_currency=sample.currency.iloc[0],
                            overlap=overlap,
                            development_n=len(sample),
                            holdout_start_utc=pd.Timestamp(
                                boundary, unit="s", tz="UTC"
                            ),
                            **estimate(forecast),
                        )
                    )
    if not results:
        raise ValueError(
            "Insufficient pre-holdout observations for walk-forward evaluation"
        )
    tests = pd.DataFrame(results).sort_values("p")
    tests["bonferroni_p"] = (len(tests) * tests.p).clip(upper=1)
    tests.to_csv(out / "evaluation.csv", index=False)
