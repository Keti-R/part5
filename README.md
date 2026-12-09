# EnergyCast

Electricity consumption forecasting web app, built from the Colab notebook and the Figma design.

## Run it

You need Python 3.10 or newer. In this folder:

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000

On macOS, XGBoost also needs `brew install libomp`.

## Tests

Install the development/testing dependencies with `pip install -r requirements-dev.txt`.

Run the test suite with `pytest`. To generate an HTML test report and coverage reports, run:

```bash
pytest --html=test-report.html --self-contained-html --cov=app --cov=forecasting --cov=make_sample_data --cov-report=term-missing --cov-report=html
```

The test report is written to `test-report.html`; the HTML coverage report is written to `htmlcov/index.html`.
Run the frontend chart tests with Node.js using `node --test tests/charts.test.js`.

## Use it

1. **Data Management**: upload your `.xlsx` (or click *Try sample data*, which is synthetic). Use *Delete uploaded file* to remove the active workbook and its latest forecast before uploading a replacement, or *Clear history* to remove only upload-history entries.
2. **Forecast Configuration**: press *Run Forecast*.
3. View results in Overview, Forecast Analysis and Model Performance. Download Excel or chart images from Forecast Analysis.

## Excel format

| Sheet | Columns |
|---|---|
| `Hourly` | `date`, `temp`, `consumption_kwh` |
| `Customer` | `date`, `cust` |

Rows to be forecast come after the last actual value: leave `consumption_kwh` empty and fill `temp` with the weather forecast.

## Files

| File | Purpose |
|---|---|
| `app.py` | Web server and API |
| `forecasting.py` | Features, HistGradientBoosting, XGBoost, metrics |
| `make_sample_data.py` | Synthetic demo data |
| `static/` | Page, styles, charts and UI logic |
| `data/` | Created on first run: your uploaded file and latest result |

## Differences from the notebook

- The XGBoost future forecast is trained on **all** actual data (the notebook left out the validation month), matching HistGradientBoosting. Its totals will differ slightly from Colab.
- Validation month and forecast period are read from your data instead of being fixed to March and April 2026.
- Orthodox Easter is calculated, so any year works.
- Zero or negative consumption values are ignored.

This app is meant to run on your own computer. It has no login, so do not expose it to the internet as it is.
