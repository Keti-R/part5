import io
import json
from unittest.mock import patch

import pandas as pd
import pytest

import app
import forecasting


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DATA", tmp_path)
    monkeypatch.setattr(app, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(app, "RESULT_FILE", tmp_path / "result.json")
    previous_job = app.job.copy()
    app.job.update(status="idle", progress=0, message="", error=None)
    try:
        yield tmp_path, app.app.test_client()
    finally:
        app.job.clear()
        app.job.update(previous_job)


def write_state(directory, dataset=None, uploads=None):
    state = {"dataset": dataset, "uploads": uploads or []}
    (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return state


def workbook_bytes():
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({
            "date": pd.date_range("2024-01-01", periods=2, freq="h"),
            "temp": [10, 11],
            "consumption_kwh": [100, 110],
        }).to_excel(writer, sheet_name="Hourly", index=False)
        pd.DataFrame({
            "date": pd.date_range("2024-01-01", periods=2, freq="h"),
            "cust": [1000, 1100],
        }).to_excel(writer, sheet_name="Customer", index=False)
    return buffer.getvalue()


def result_payload():
    return {
        "run_id": "FC-test",
        "selected": "HistGradientBoosting",
        "best": "HistGradientBoosting",
        "resolution": "hourly",
        "metrics": {
            "HistGradientBoosting": {
                "mape": 1.5, "mae": 2.0, "rmse": 2.5, "volume_error": -0.5,
            },
        },
        "validation": {
            "dates": ["2024-01-01 00:00", "2024-01-01 01:00"],
            "actual": [10, 20],
            "pred": {"HistGradientBoosting": [11, 19]},
            "temp": [2, 4],
        },
        "forecast": {
            "dates": ["2024-01-02 00:00"],
            "pred": {"HistGradientBoosting": [12]},
            "temp": [5],
        },
    }


def test_state_and_result_endpoints(api_client):
    directory, client = api_client
    dataset = {"name": "current.xlsx"}
    write_state(directory, dataset=dataset, uploads=[{"name": "current.xlsx"}])
    payload = result_payload()
    payload["dataset"] = dataset["name"]
    (directory / "result.json").write_text(json.dumps(payload), encoding="utf-8")

    state_response = client.get("/api/state")
    result_response = client.get("/api/result")

    assert state_response.status_code == 200
    assert state_response.json["dataset"] == dataset
    assert state_response.json["has_result"] is True
    assert state_response.json["run_id"] == "FC-test"
    assert result_response.status_code == 200
    assert result_response.json["run_id"] == "FC-test"


def test_homepage_and_frontend_assets_are_served(api_client):
    _, client = api_client

    homepage = client.get("/")
    app_script = client.get("/static/app.js")
    charts_script = client.get("/static/charts.js")

    assert homepage.status_code == 200
    assert b'/static/app.js' in homepage.data
    assert app_script.status_code == 200
    assert b'/api/history/clear' in app_script.data
    assert charts_script.status_code == 200
    assert b'function scatter' in charts_script.data


def test_result_endpoint_returns_not_found_without_a_forecast(api_client):
    _, client = api_client

    response = client.get("/api/result")

    assert response.status_code == 404
    assert response.json["error"] == "No forecast has been run yet."


def test_upload_requires_xlsx_extension(api_client):
    _, client = api_client

    response = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"not excel"), "data.csv")},
        content_type="multipart/form-data",
        headers={"X-EnergyCast": "1"},
    )

    assert response.status_code == 400
    assert response.json["error"] == "Please choose an .xlsx file."


def test_upload_rejects_posts_without_same_origin_header(api_client):
    _, client = api_client

    response = client.post("/api/history/clear")

    assert response.status_code == 403


def test_upload_rejects_oversized_request(api_client, monkeypatch):
    _, client = api_client
    monkeypatch.setitem(app.app.config, "MAX_CONTENT_LENGTH", 10)

    response = client.post(
        "/api/upload",
        data=b"x" * 20,
        content_type="application/octet-stream",
        headers={"X-EnergyCast": "1"},
    )

    assert response.status_code == 413
    assert response.json["error"] == "File is larger than 50 MB."


def test_valid_upload_registers_dataset_and_invalidates_old_result(api_client):
    directory, client = api_client
    write_state(directory, dataset={"name": "old.xlsx"}, uploads=[])
    (directory / "current.xlsx").write_bytes(b"old workbook")
    (directory / "result.json").write_text('{"run_id":"old"}', encoding="utf-8")

    response = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(workbook_bytes()), "new.xlsx")},
        content_type="multipart/form-data",
        headers={"X-EnergyCast": "1"},
    )

    assert response.status_code == 200
    assert response.json["ok"] is True
    state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    assert state["dataset"]["name"] == "new.xlsx"
    assert state["dataset"]["rows"] == 2
    assert state["uploads"][0]["status"] == "Passed"
    assert (directory / "current.xlsx").exists()
    assert not (directory / "result.json").exists()


def test_invalid_upload_is_recorded_without_replacing_current_data(api_client):
    directory, client = api_client
    old_dataset = {"name": "old.xlsx"}
    write_state(directory, dataset=old_dataset)
    (directory / "current.xlsx").write_bytes(b"keep old workbook")
    (directory / "result.json").write_text('{"run_id":"old"}', encoding="utf-8")

    response = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"invalid workbook"), "bad.xlsx")},
        content_type="multipart/form-data",
        headers={"X-EnergyCast": "1"},
    )

    assert response.status_code == 400
    state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    assert state["dataset"] == old_dataset
    assert state["uploads"][0]["status"] == "Failed"
    assert (directory / "current.xlsx").read_bytes() == b"keep old workbook"
    assert (directory / "result.json").exists()


def test_sample_endpoint_registers_generated_workbook(api_client, monkeypatch):
    directory, client = api_client

    def create_workbook(path):
        path.write_bytes(workbook_bytes())
        return path

    monkeypatch.setattr(app, "make_sample", create_workbook)
    response = client.post("/api/sample", headers={"X-EnergyCast": "1"})

    assert response.status_code == 200
    state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    assert state["dataset"]["name"] == "sample_data (synthetic).xlsx"
    assert state["uploads"][0]["status"] == "Passed"
    assert (directory / "current.xlsx").exists()


def test_run_rejects_missing_dataset_and_running_job(api_client):
    directory, client = api_client
    write_state(directory, dataset=None)

    missing_response = client.post(
        "/api/run", json={}, headers={"X-EnergyCast": "1"},
    )
    assert missing_response.status_code == 400
    assert missing_response.json["error"] == "Upload a dataset first."

    write_state(directory, dataset={"name": "current.xlsx"})
    app.job.update(status="running")
    running_response = client.post(
        "/api/run", json={}, headers={"X-EnergyCast": "1"},
    )
    assert running_response.status_code == 409
    assert running_response.json["error"] == "A forecast is already running."


def test_sample_upload_is_rejected_while_forecast_is_running(api_client):
    _, client = api_client
    app.job.update(status="running")

    response = client.post("/api/sample", headers={"X-EnergyCast": "1"})

    assert response.status_code == 409
    assert response.json["error"] == "A forecast is running. Wait for it to finish."


def test_run_starts_background_worker(api_client):
    directory, client = api_client
    write_state(directory, dataset={"name": "current.xlsx"})

    with patch.object(app.threading, "Thread") as thread:
        response = client.post(
            "/api/run",
            json={"model": "auto"},
            headers={"X-EnergyCast": "1"},
        )

    assert response.status_code == 200
    assert response.json["ok"] is True
    thread.assert_called_once()
    thread.return_value.start.assert_called_once()
    assert app.job["status"] == "running"


def test_worker_persists_result_and_reports_progress(api_client, monkeypatch):
    directory, _ = api_client
    monkeypatch.setattr(forecasting, "load_workbook", lambda path: ("hourly", {}))
    payload = result_payload()

    def run_forecast(hourly, config, progress):
        progress(50, "Working")
        return payload.copy()

    monkeypatch.setattr(forecasting, "run_forecast", run_forecast)

    app.worker({"resolution": "daily"}, "current.xlsx")

    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    assert result["run_id"].startswith("FC-")
    assert result["dataset"] == "current.xlsx"
    assert result["resolution"] == "daily"
    assert app.job["status"] == "done"
    assert app.job["progress"] == 100


def test_worker_reports_data_errors(api_client, monkeypatch):
    monkeypatch.setattr(
        forecasting, "load_workbook",
        lambda path: (_ for _ in ()).throw(forecasting.DataError("invalid workbook")),
    )

    app.worker({}, "current.xlsx")

    assert app.job["status"] == "error"
    assert app.job["error"] == "invalid workbook"


def test_table_daily_aggregation_sums_consumption_and_averages_temperature():
    block = {
        "dates": ["2024-01-01 00:00", "2024-01-01 01:00"],
        "actual": [10, 20],
        "pred": {"model": [11, 19]},
        "temp": [2, 4],
    }

    daily = app.table(block, "model", daily=True, actual=True)

    assert len(daily) == 1
    assert daily.loc[0, "actual_kwh"] == 30
    assert daily.loc[0, "forecast_kwh"] == 30
    assert daily.loc[0, "temp"] == 3


def test_export_writes_metrics_and_daily_workbooks(api_client):
    directory, client = api_client
    payload = result_payload()
    (directory / "result.json").write_text(json.dumps(payload), encoding="utf-8")

    response = client.get("/api/export.xlsx?model=unknown&resolution=daily")

    assert response.status_code == 200
    with pd.ExcelFile(io.BytesIO(response.data), engine="openpyxl") as book:
        assert book.sheet_names == ["Metrics", "Validation", "Forecast"]
        metrics = book.parse("Metrics")
        validation = book.parse("Validation")
        forecast = book.parse("Forecast")
    assert metrics.loc[0, "model"] == "HistGradientBoosting"
    assert len(validation) == 1
    assert validation.loc[0, "actual_kwh"] == 30
    assert validation.loc[0, "forecast_kwh"] == 30
    assert validation.loc[0, "temp"] == 3
    assert forecast.loc[0, "forecast_kwh"] == 12


def test_export_returns_not_found_without_a_forecast(api_client):
    _, client = api_client

    response = client.get("/api/export.xlsx")

    assert response.status_code == 404
    assert response.json["error"] == "No forecast has been run yet."
