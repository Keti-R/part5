import re
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import forecasting


def write_workbook(path, sheets):
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return path


def valid_workbook_sheets():
    return {
        "Hourly": pd.DataFrame({
            "date": ["2024-01-01 00:00", "2024-01-01 01:00", None],
            "temp": [0, 1, 2],
            "consumption_kwh": [100, 110, None],
        }),
        "Customer": pd.DataFrame({
            "date": ["2024-01-01 00:00", "2024-01-01 02:00"],
            "cust": [1000, 1200],
        }),
    }


def test_load_workbook_fills_future_dates_and_builds_features(tmp_path):
    path = write_workbook(tmp_path / "valid.xlsx", valid_workbook_sheets())

    frame, info = forecasting.load_workbook(path)

    assert frame.date.tolist() == list(pd.date_range("2024-01-01", periods=3, freq="h"))
    assert frame.cust.tolist() == pytest.approx([1000, 1100, 1200])
    assert frame.hol.tolist() == [1, 1, 1]
    assert frame.future.tolist() == [False, False, True]
    assert info["known_rows"] == 2
    assert info["future_rows"] == 1
    assert info["default_validation_start"] == "2023-12-01"
    assert any("1 rows had no date" in warning for warning in info["warnings"])
    assert all(feature in frame for feature in forecasting.FEATURES)


def test_load_workbook_keeps_first_duplicate_and_ignores_nonpositive_consumption(tmp_path):
    sheets = valid_workbook_sheets()
    sheets["Hourly"] = pd.DataFrame({
        "date": ["2024-01-01 00:00", "2024-01-01 01:00",
                 "2024-01-01 01:00", "2024-01-01 02:00"],
        "temp": [0, 1, 9, 2],
        "consumption_kwh": [100, 110, 999, 0],
    })
    path = write_workbook(tmp_path / "duplicates.xlsx", sheets)

    frame, info = forecasting.load_workbook(path)

    assert len(frame) == 3
    assert frame.loc[1, "consumption_kwh"] == 110
    assert pd.isna(frame.loc[2, "consumption_kwh"])
    assert any("1 duplicate timestamps removed" in warning for warning in info["warnings"])
    assert any("1 zero or negative" in warning for warning in info["warnings"])


@pytest.mark.parametrize(
    ("sheets", "message"),
    [
        ({"Hourly": valid_workbook_sheets()["Hourly"]}, "Sheet 'Customer' not found"),
        (
            {
                "Hourly": pd.DataFrame({"date": ["2024-01-01"], "temp": [1]}),
                "Customer": valid_workbook_sheets()["Customer"],
            },
            "missing column(s): consumption_kwh",
        ),
        (
            {
                "Hourly": pd.DataFrame(columns=["date", "temp", "consumption_kwh"]),
                "Customer": valid_workbook_sheets()["Customer"],
            },
            "Sheet 'Hourly' is empty",
        ),
        (
            {
                "Hourly": pd.DataFrame({
                    "date": [None], "temp": [1], "consumption_kwh": [100],
                }),
                "Customer": valid_workbook_sheets()["Customer"],
            },
            "completely empty",
        ),
        (
            {
                "Hourly": pd.DataFrame({
                    "date": ["2024-01-01"], "temp": [1], "consumption_kwh": [0],
                }),
                "Customer": valid_workbook_sheets()["Customer"],
            },
            "No consumption values",
        ),
        (
            {
                "Hourly": pd.DataFrame({
                    "date": ["2024-01-01"], "temp": ["cold"], "consumption_kwh": [100],
                }),
                "Customer": valid_workbook_sheets()["Customer"],
            },
            "not dates or numbers",
        ),
        (
            {
                "Hourly": valid_workbook_sheets()["Hourly"],
                "Customer": pd.DataFrame({
                    "date": ["2024-01-01"], "cust": [0],
                }),
            },
            "positive customer counts",
        ),
    ],
)
def test_load_workbook_reports_invalid_workbooks(tmp_path, sheets, message):
    path = write_workbook(tmp_path / "invalid.xlsx", sheets)

    with pytest.raises(forecasting.DataError, match=re.escape(message)):
        forecasting.load_workbook(path)


def test_load_workbook_reports_unreadable_file(tmp_path):
    path = tmp_path / "not-an-excel-file.xlsx"
    path.write_text("not an xlsx file", encoding="utf-8")

    with pytest.raises(forecasting.DataError, match="Could not open the file"):
        forecasting.load_workbook(path)


def test_orthodox_easter_and_holiday_set():
    assert forecasting.orthodox_easter(2024) == pd.Timestamp("2024-05-05")
    assert forecasting.orthodox_easter(2025) == pd.Timestamp("2025-04-20")
    days = forecasting.holidays([2024])
    assert pd.Timestamp("2024-01-01") in days
    assert pd.Timestamp("2024-05-03") in days
    assert pd.Timestamp("2024-05-06") in days


def test_default_validation_start_requires_a_week_of_actuals():
    known = pd.DataFrame({"date": pd.date_range("2024-02-01", periods=167, freq="h")})
    assert forecasting.default_validation_start(known) == pd.Timestamp("2024-01-01")

    known = pd.DataFrame({"date": pd.date_range("2024-02-01", periods=168, freq="h")})
    assert forecasting.default_validation_start(known) == pd.Timestamp("2024-02-01")


def test_metrics_computes_forecast_error_measures():
    result = forecasting.metrics([100, 200], [110, 180])

    assert result["mape"] == pytest.approx(10)
    assert result["mae"] == pytest.approx(15)
    assert result["rmse"] == pytest.approx(np.sqrt(250))
    assert result["volume_error"] == pytest.approx(-10 / 300 * 100)


def forecast_frame(actual_rows=forecasting.MIN_TRAIN_ROWS + 24, future_rows=2):
    dates = pd.date_range("2024-01-01", periods=actual_rows + future_rows, freq="h")
    consumption = np.full(len(dates), np.nan)
    consumption[:actual_rows] = 100 + dates[:actual_rows].hour
    frame = pd.DataFrame({
        "date": dates,
        "consumption_kwh": consumption,
        "cust": 100.0,
        "temp": dates.hour.astype(float),
        "y": consumption / 100,
        "future": np.arange(len(dates)) >= actual_rows,
    })
    for feature in forecasting.FEATURES:
        frame[feature] = dates.hour
    return frame


class ConstantRegressor:
    def fit(self, features, target):
        return self

    def predict(self, features):
        return np.full(len(features), 1.25)


def test_run_forecast_validates_and_forecasts_without_optional_xgboost(monkeypatch):
    monkeypatch.setattr(forecasting, "xgb", None)
    monkeypatch.setattr(forecasting, "_hgb", ConstantRegressor)
    progress = []
    frame = forecast_frame()

    result = forecasting.run_forecast(
        frame,
        {"validation_start": "2024-03-01", "model": "HistGradientBoosting"},
        lambda percent, message: progress.append((percent, message)),
    )

    assert result["selected"] == "HistGradientBoosting"
    assert result["best"] == "HistGradientBoosting"
    assert result["params"] is None
    assert len(result["validation"]["dates"]) == 24
    assert len(result["forecast"]["dates"]) == 2
    assert result["forecast"]["pred"]["HistGradientBoosting"] == [125.0, 125.0]
    assert result["notes"] == [
        "XGBoost is not available on this machine; only HistGradientBoosting was run."
    ]
    assert [item[0] for item in progress] == [55, 95]


@pytest.mark.parametrize(
    ("frame", "config", "message"),
    [
        (
            forecast_frame(actual_rows=100, future_rows=0),
            {"validation_start": "2024-01-03"},
            "need at least 60 days",
        ),
        (
            forecast_frame(future_rows=0),
            {"validation_start": "not-a-date"},
            "not a valid date",
        ),
        (
            forecast_frame(future_rows=0),
            {"validation_start": "2024-03-03"},
            "need at least 1 day",
        ),
    ],
)
def test_run_forecast_rejects_invalid_validation_windows(monkeypatch, frame, config, message):
    monkeypatch.setattr(forecasting, "xgb", None)

    with pytest.raises(forecasting.DataError, match=message):
        forecasting.run_forecast(frame, config)


def test_run_forecast_validates_xgboost_parameter_bounds(monkeypatch):
    monkeypatch.setattr(forecasting, "xgb", object())

    with pytest.raises(forecasting.DataError, match="Parameter limits"):
        forecasting.run_forecast(
            forecast_frame(),
            {"validation_start": "2024-03-01", "auto_tune": False, "n_estimators": 9},
        )


def test_run_forecast_uses_configured_xgboost_parameters(monkeypatch):
    class FakeXGB:
        def __init__(self, **params):
            self.params = params

        def fit(self, features, target):
            return self

        def predict(self, features):
            return np.full(len(features), 1.25)

    monkeypatch.setattr(forecasting, "xgb", SimpleNamespace(XGBRegressor=FakeXGB))

    result = forecasting.run_forecast(
        forecast_frame(),
        {
            "validation_start": "2024-03-01",
            "model": "XGBoost",
            "auto_tune": False,
            "n_estimators": 20,
            "learning_rate": 0.1,
            "max_depth": 4,
        },
    )

    assert result["selected"] == "XGBoost"
    assert result["params"] == {"n_estimators": 20, "learning_rate": 0.1, "max_depth": 4}
    assert set(result["metrics"]) == {"HistGradientBoosting", "XGBoost"}
    assert result["forecast"]["pred"]["XGBoost"] == [125.0, 125.0]


def test_run_forecast_autotunes_xgboost(monkeypatch):
    class FakeXGB:
        def __init__(self, **params):
            self.params = params

        def fit(self, features, target):
            return self

        def predict(self, features):
            return np.full(len(features), 1.25)

    class FakeSearch:
        def __init__(self, estimator, param_grid, scoring, cv):
            self.best_params_ = {"n_estimators": 30, "learning_rate": 0.05, "max_depth": 3}

        def fit(self, features, target):
            assert len(features) == forecasting.MIN_TRAIN_ROWS
            return self

    monkeypatch.setattr(forecasting, "xgb", SimpleNamespace(XGBRegressor=FakeXGB))
    monkeypatch.setattr(forecasting, "GridSearchCV", FakeSearch)
    progress = []

    result = forecasting.run_forecast(
        forecast_frame(),
        {"validation_start": "2024-03-01", "model": "XGBoost"},
        lambda percent, message: progress.append((percent, message)),
    )

    assert result["selected"] == "XGBoost"
    assert result["params"] == {"n_estimators": 30, "learning_rate": 0.05, "max_depth": 3}
    assert progress[0] == (10, "Tuning XGBoost (27 combinations, 3 folds)")
