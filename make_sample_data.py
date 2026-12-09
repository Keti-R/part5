"""Create a SYNTHETIC workbook in the format the app expects (for demo and testing only)."""
import sys

import numpy as np
import pandas as pd


def make_sample(path="sample_data.xlsx"):
    rng = np.random.default_rng(42)
    dates = pd.date_range("2023-01-01", "2026-04-30 23:00", freq="h")
    n = len(dates)
    doy, hour = dates.dayofyear.to_numpy(), dates.hour.to_numpy()
    daily_noise = np.repeat(rng.normal(0, 2.2, n // 24), 24)
    temp = (13 - 11 * np.cos(2 * np.pi * (doy - 20) / 365)
            + 4 * np.sin(2 * np.pi * (hour - 9) / 24) + daily_noise + rng.normal(0, .6, n))

    months = pd.date_range("2023-01-01", "2026-04-01", freq="MS")
    customers = pd.DataFrame({"date": months,
                              "cust": (50000 + 220 * np.arange(len(months))).astype(int)})
    cust = np.interp(dates.asi8, pd.DatetimeIndex(months).as_unit(dates.unit).asi8, customers.cust)

    shape = (0.62 + 0.28 * np.exp(-((hour - 9) / 2.8) ** 2)
             + 0.52 * np.exp(-((hour - 20) / 3.0) ** 2) + 0.18 * np.exp(-((hour - 14) / 4) ** 2))
    weather = 1 + 0.022 * np.maximum(16 - temp, 0) + 0.025 * np.maximum(temp - 23, 0)
    weekend = np.where(dates.dayofweek >= 5, 0.94, 1.0)
    kwh = cust * 0.32 * shape * weather * weekend * rng.normal(1, .025, n)
    kwh = np.round(kwh, 1)
    kwh[dates >= "2026-03-01"] = np.nan  # March 2026 is the period to forecast

    hourly = pd.DataFrame({"date": dates, "temp": np.round(temp, 1), "consumption_kwh": kwh})
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        hourly.to_excel(w, sheet_name="Hourly", index=False)
        customers.to_excel(w, sheet_name="Customer", index=False)
    return path


if __name__ == "__main__":
    out = make_sample(sys.argv[1] if len(sys.argv) > 1 else "sample_data.xlsx")
    print("Saved synthetic data to", out)
