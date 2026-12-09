import pandas as pd

from make_sample_data import make_sample


def test_make_sample_creates_forecast_workbook(tmp_path):
    path = make_sample(tmp_path / "sample.xlsx")

    with pd.ExcelFile(path, engine="openpyxl") as book:
        assert set(book.sheet_names) == {"Hourly", "Customer"}
        hourly = book.parse("Hourly")
        customer = book.parse("Customer")

    assert len(hourly) == 29_184
    assert hourly.date.min() == pd.Timestamp("2023-01-01 00:00")
    assert hourly.date.max() == pd.Timestamp("2026-04-30 23:00")
    assert hourly.loc[hourly.consumption_kwh.notna(), "date"].max() == pd.Timestamp("2026-02-28 23:00")
    assert hourly.loc[hourly.consumption_kwh.isna(), "date"].min() == pd.Timestamp("2026-03-01 00:00")
    assert hourly.loc[hourly.consumption_kwh.isna(), "date"].max() == pd.Timestamp("2026-04-30 23:00")
    assert hourly.temp.notna().all()
    assert customer.cust.gt(0).all()
    assert customer.date.min() == pd.Timestamp("2023-01-01")
    assert customer.date.max() == pd.Timestamp("2026-04-01")
