"""EnergyCast forecasting pipeline (adapted from the original Colab notebook)."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor as HGB
from sklearn.model_selection import GridSearchCV, TimeSeriesSplit

try:
    import xgboost as xgb
except Exception:  # not installed, or missing OpenMP runtime (macOS)
    xgb = None

FEATURES = ["hour", "dow", "month", "doy", "hol", "wkend", "t", "tday",
            "tmax", "tmin", "t3", "hdd", "cdd"]
FIXED_HOLIDAYS = ["01-01", "01-02", "01-07", "01-19", "03-03", "03-08", "04-09",
                  "05-09", "05-12", "05-26", "08-28", "10-14", "11-23"]
PARAM_GRID = {"n_estimators": [100, 300, 600],
              "learning_rate": [0.01, 0.05, 0.1],
              "max_depth": [3, 5, 7]}
MIN_TRAIN_ROWS = 24 * 60


class DataError(ValueError):
    """A problem with the uploaded workbook that the user can fix."""


def orthodox_easter(year):
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return pd.Timestamp(year, month, day + 1) + pd.Timedelta(days=13)


def holidays(years):
    out = set()
    for y in years:
        out.update(pd.Timestamp(f"{y}-{md}") for md in FIXED_HOLIDAYS)
        e = orthodox_easter(y)
        out.update(e + pd.Timedelta(days=k) for k in (-2, -1, 0, 1))
    return out


def _sheet(book, name, columns):
    match = [s for s in book.sheet_names if s.strip().lower() == name.lower()]
    if not match:
        raise DataError(f"Sheet '{name}' not found. The workbook needs 'Hourly' and 'Customer' sheets.")
    df = book.parse(match[0])
    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise DataError(f"Sheet '{name}' is missing column(s): {', '.join(missing)}")
    if df.empty:
        raise DataError(f"Sheet '{name}' is empty.")
    return df


def load_workbook(path):
    """Read and validate the workbook. Returns (hourly features frame, info dict)."""
    try:
        book = pd.ExcelFile(path, engine="openpyxl")
    except Exception:
        raise DataError("Could not open the file. Please upload a valid .xlsx workbook.")
    with book:
        h = _sheet(book, "Hourly", ["date", "temp", "consumption_kwh"])
        c = _sheet(book, "Customer", ["date", "cust"])

    warnings = []
    try:
        h["date"] = pd.to_datetime(h["date"])
        c["date"] = pd.to_datetime(c["date"])
        for col in ("temp", "consumption_kwh"):
            h[col] = pd.to_numeric(h[col])
        c["cust"] = pd.to_numeric(c["cust"])
    except (ValueError, TypeError) as exc:
        raise DataError(f"A column contains values that are not dates or numbers: {exc}")

    # Rows without a date are the forecast horizon: continue the hourly sequence.
    blank = h.date.isna()
    if blank.any():
        if blank.all():
            raise DataError("The 'date' column in 'Hourly' is completely empty.")
        start = h.date.max() + pd.Timedelta(hours=1)
        h.loc[blank, "date"] = pd.date_range(start, periods=int(blank.sum()), freq="h")
        warnings.append(f"{int(blank.sum())} rows had no date; filled hourly from {start:%Y-%m-%d %H:%M}.")
    h["date"] = h.date.dt.round("s")

    dup = int(h.date.duplicated().sum())
    if dup:
        warnings.append(f"{dup} duplicate timestamps removed (first kept).")
        h = h.drop_duplicates("date")
    h = h.sort_values("date").reset_index(drop=True)

    gaps = int(len(pd.date_range(h.date.iloc[0], h.date.iloc[-1], freq="h").difference(h.date)))
    if gaps:
        warnings.append(f"{gaps} hours are missing from the timeline.")

    bad = h.consumption_kwh <= 0
    if bad.any():
        warnings.append(f"{int(bad.sum())} zero or negative consumption values ignored.")
        h.loc[bad, "consumption_kwh"] = np.nan
    if h.consumption_kwh.notna().sum() == 0:
        raise DataError("No consumption values found in 'consumption_kwh'.")

    cs = c.dropna(subset=["date", "cust"]).drop_duplicates("date").set_index("date").cust.astype(float).sort_index()
    if cs.empty or (cs <= 0).any():
        raise DataError("The 'Customer' sheet needs positive customer counts with dates.")
    idx = pd.DatetimeIndex(h.date)
    ci = cs.reindex(idx.union(cs.index)).interpolate("time").bfill().reindex(idx)
    h["cust"] = ci.to_numpy()

    last_known = h.loc[h.consumption_kwh.notna(), "date"].max()
    holes = int((h.consumption_kwh.isna() & (h.date <= last_known)).sum())
    if holes:
        warnings.append(f"{holes} historical hours have no consumption; excluded from training.")
    no_temp = int(h.temp.isna().sum())
    if no_temp:
        warnings.append(f"{no_temp} hours have no temperature.")
    future = int((h.date > last_known).sum())
    if not future:
        warnings.append("No future rows (empty consumption_kwh), so only validation will run.")

    d = h.date
    h["hour"], h["dow"], h["month"], h["doy"] = d.dt.hour, d.dt.dayofweek, d.dt.month, d.dt.dayofyear
    h["hol"] = d.dt.normalize().isin(holidays(range(d.dt.year.min(), d.dt.year.max() + 1))).astype(int)
    h["wkend"] = (h.dow >= 5).astype(int)
    h["t"] = h.temp
    g = h.groupby(d.dt.normalize()).temp
    h["tday"], h["tmax"], h["tmin"] = g.transform("mean"), g.transform("max"), g.transform("min")
    h["t3"] = h.temp.rolling(72, min_periods=1).mean()
    h["hdd"] = np.maximum(18 - h.tday, 0)
    h["cdd"] = np.maximum(h.tday - 22, 0)
    h["y"] = h.consumption_kwh / h.cust
    h["future"] = h.date > last_known

    known = h[h.consumption_kwh.notna()]
    info = {
        "rows": int(len(h)),
        "known_rows": int(len(known)),
        "future_rows": future,
        "missing_hours": gaps,
        "start": _ts(h.date.iloc[0]),
        "last_known": _ts(last_known),
        "end": _ts(h.date.iloc[-1]),
        "default_validation_start": f"{default_validation_start(known):%Y-%m-%d}",
        "warnings": warnings,
        "preview_hourly": [
            {"date": _ts(r.date), "temp": _num(r.temp), "consumption_kwh": _num(r.consumption_kwh)}
            for r in h.head(5).itertuples()
        ],
        "preview_customer": [{"date": _ts(d_), "cust": _num(v)} for d_, v in cs.head(5).items()],
    }
    return h, info


def default_validation_start(known):
    """First day of the last month that holds at least a week of actuals."""
    last = known.date.max()
    start = last.normalize().replace(day=1)
    if (known.date >= start).sum() < 168:
        start -= pd.DateOffset(months=1)
    return start


def metrics(a, p):
    a, p = np.asarray(a, float), np.asarray(p, float)
    e = p - a
    return {"mape": float(np.mean(np.abs(e) / a) * 100),
            "mae": float(np.mean(np.abs(e))),
            "rmse": float(np.sqrt(np.mean(e ** 2))),
            "volume_error": float((p.sum() - a.sum()) / a.sum() * 100)}


def _hgb():
    return HGB(max_iter=600, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=40,
               l2_regularization=1.0, random_state=0)


def run_forecast(h, config, progress=lambda pct, msg: None):
    """Validate both models, refit on all actuals, and forecast the future rows."""
    known = h[h.consumption_kwh.notna()]
    try:
        val_start = pd.Timestamp(config.get("validation_start") or default_validation_start(known))
    except ValueError:
        raise DataError("Validation start is not a valid date.")
    tr = known[known.date < val_start]
    va = known[known.date >= val_start]
    fut = h[h.future]
    if len(tr) < MIN_TRAIN_ROWS:
        raise DataError(f"Not enough training data before {val_start:%Y-%m-%d} (need at least 60 days).")
    if len(va) < 24:
        raise DataError(f"Not enough actual data from {val_start:%Y-%m-%d} to validate (need at least 1 day).")

    factories = {"HistGradientBoosting": _hgb}
    params, notes = None, []
    if xgb is None:
        notes.append("XGBoost is not available on this machine; only HistGradientBoosting was run.")
    else:
        if config.get("auto_tune", True):
            progress(10, "Tuning XGBoost (27 combinations, 3 folds)")
            search = GridSearchCV(xgb.XGBRegressor(random_state=0, n_jobs=-1), PARAM_GRID,
                                  scoring="neg_mean_absolute_error", cv=TimeSeriesSplit(n_splits=3))
            search.fit(tr[FEATURES], tr.y)
            params = dict(search.best_params_)
        else:
            try:
                params = {"n_estimators": int(config.get("n_estimators", 600)),
                          "learning_rate": float(config.get("learning_rate", 0.05)),
                          "max_depth": int(config.get("max_depth", 5))}
            except (TypeError, ValueError):
                raise DataError("XGBoost parameters must be numbers.")
            if not (10 <= params["n_estimators"] <= 3000 and 0 < params["learning_rate"] <= 1
                    and 1 <= params["max_depth"] <= 15):
                raise DataError("Parameter limits: estimators 10-3000, learning rate 0-1, depth 1-15.")
        factories["XGBoost"] = lambda: xgb.XGBRegressor(**params, random_state=0, n_jobs=-1)

    scores, val_pred, fut_pred = {}, {}, {}
    for i, (name, make) in enumerate(factories.items()):
        progress(55 + i * 20, f"Validating and forecasting with {name}")
        val_pred[name] = make().fit(tr[FEATURES], tr.y).predict(va[FEATURES]) * va.cust.to_numpy()
        scores[name] = metrics(va.consumption_kwh, val_pred[name])
        if len(fut):
            fut_pred[name] = make().fit(known[FEATURES], known.y).predict(fut[FEATURES]) * fut.cust.to_numpy()

    best = min(scores, key=lambda n: scores[n]["mape"])
    choice = config.get("model", "auto")
    selected = choice if choice in scores else best

    progress(95, "Preparing charts")
    daily = known.groupby(known.date.dt.normalize()).agg(
        temp=("temp", "mean"), peak=("consumption_kwh", "max"))
    monthly = known.groupby(known.date.dt.strftime("%Y-%m")).consumption_kwh.sum()

    return {
        "selected": selected,
        "best": best,
        "params": params,
        "notes": notes,
        "metrics": scores,
        "training": {"start": _ts(tr.date.iloc[0]), "end": _ts(tr.date.iloc[-1])},
        "validation": {
            "dates": [_ts(d) for d in va.date],
            "actual": _list(va.consumption_kwh),
            "temp": _list(va.temp),
            "pred": {n: _list(v) for n, v in val_pred.items()},
        },
        "forecast": {
            "dates": [_ts(d) for d in fut.date],
            "temp": _list(fut.temp),
            "pred": {n: _list(v) for n, v in fut_pred.items()},
        },
        "history": {
            "months": list(monthly.index),
            "monthly_actual": _list(monthly),
            "scatter": [[_num(t), _num(p)] for t, p in zip(daily.temp, daily.peak) if pd.notna(t)],
        },
    }


def _ts(v):
    return pd.Timestamp(v).strftime("%Y-%m-%d %H:%M")


def _num(v):
    return None if pd.isna(v) else round(float(v), 2)


def _list(values):
    return [_num(v) for v in values]
