"""EnergyCast web server. Run:  python app.py  then open http://127.0.0.1:5000"""
import io
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from flask import Flask, abort, jsonify, request, send_file

import forecasting
from make_sample_data import make_sample

BASE = Path(__file__).parent
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
STATE_FILE = DATA / "state.json"
RESULT_FILE = DATA / "result.json"

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

lock = threading.Lock()
job = {"status": "idle", "progress": 0, "message": "", "error": None}


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    tmp.replace(path)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def state():
    return read_json(STATE_FILE, {"dataset": None, "uploads": []})


def error(message, code=400):
    return jsonify(error=message), code


@app.before_request
def same_origin_only():
    # A custom header blocks other websites from posting to this local server.
    if request.method == "POST" and request.headers.get("X-EnergyCast") != "1":
        abort(403)


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/state")
def get_state():
    result = read_json(RESULT_FILE, None)
    return jsonify(**state(), job=job, has_result=result is not None,
                   run_id=result and result["run_id"], xgboost=forecasting.xgb is not None)


@app.get("/api/result")
def get_result():
    result = read_json(RESULT_FILE, None)
    return jsonify(result) if result else error("No forecast has been run yet.", 404)


def register(path, name):
    """Validate a workbook and make it the active dataset."""
    size = path.stat().st_size
    try:
        _, info = forecasting.load_workbook(path)
    except forecasting.DataError as exc:
        path.unlink(missing_ok=True)
        s = state()
        s["uploads"].insert(0, {"name": name, "time": now(), "status": "Failed"})
        s["uploads"] = s["uploads"][:10]
        write_json(STATE_FILE, s)
        return error(str(exc))
    s = state()
    path.replace(DATA / "current.xlsx")
    s["dataset"] = {"name": name, "size": size, "uploaded": now(), **info}
    s["uploads"].insert(0, {"name": name, "time": now(), "status": "Passed"})
    s["uploads"] = s["uploads"][:10]
    write_json(STATE_FILE, s)
    RESULT_FILE.unlink(missing_ok=True)  # results belong to the previous dataset
    return jsonify(ok=True)


@app.post("/api/upload")
def upload():
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".xlsx"):
        return error("Please choose an .xlsx file.")
    with lock:
        if job["status"] == "running":
            return error("A forecast is running. Wait for it to finish.", 409)
        path = DATA / f"upload-{uuid.uuid4().hex}.xlsx"
        f.save(path)
        return register(path, Path(f.filename).name)


@app.post("/api/sample")
def sample():
    with lock:
        if job["status"] == "running":
            return error("A forecast is running. Wait for it to finish.", 409)
        path = DATA / f"upload-{uuid.uuid4().hex}.xlsx"
        make_sample(path)
        return register(path, "sample_data (synthetic).xlsx")


@app.post("/api/delete")
def delete_dataset():
    with lock:
        if job["status"] == "running":
            return error("A forecast is running. Wait for it to finish.", 409)
        (DATA / "current.xlsx").unlink(missing_ok=True)
        RESULT_FILE.unlink(missing_ok=True)
        s = state()
        s["dataset"] = None
        write_json(STATE_FILE, s)
    return jsonify(ok=True)


@app.post("/api/history/clear")
def clear_upload_history():
    with lock:
        s = state()
        s["uploads"] = []
        write_json(STATE_FILE, s)
    return jsonify(ok=True)


def worker(config, dataset_name):
    def progress(pct, message):
        job.update(progress=pct, message=message)

    try:
        progress(3, "Reading workbook")
        h, _ = forecasting.load_workbook(DATA / "current.xlsx")
        result = forecasting.run_forecast(h, config, progress)
        result.update(run_id="FC-" + datetime.now().strftime("%Y%m%d-%H%M%S"),
                      completed=now(), dataset=dataset_name,
                      resolution="daily" if config.get("resolution") == "daily" else "hourly")
        write_json(RESULT_FILE, result)
        job.update(status="done", progress=100, message="Forecast complete")
    except forecasting.DataError as exc:
        job.update(status="error", error=str(exc))
    except Exception as exc:
        app.logger.exception("Forecast failed")
        job.update(status="error", error=f"Forecast failed: {exc}")


@app.post("/api/run")
def run():
    config = request.get_json(silent=True) or {}
    with lock:
        dataset = state()["dataset"]
        if not dataset:
            return error("Upload a dataset first.")
        if job["status"] == "running":
            return error("A forecast is already running.", 409)
        job.update(status="running", progress=0, message="Starting", error=None)
        threading.Thread(target=worker, args=(config, dataset["name"]), daemon=True).start()
    return jsonify(ok=True)


def table(block, model, daily, actual):
    df = pd.DataFrame({"date": pd.to_datetime(block["dates"])})
    if actual:
        df["actual_kwh"] = block["actual"]
    df["forecast_kwh"] = block["pred"].get(model, [])
    df["temp" if actual else "temp_forecast"] = block["temp"]
    if daily and len(df):
        how = {c: ("mean" if c.startswith("temp") else "sum") for c in df.columns if c != "date"}
        df = df.groupby(df.date.dt.normalize()).agg(how).reset_index()
    return df


@app.get("/api/export.xlsx")
def export():
    r = read_json(RESULT_FILE, None)
    if not r:
        return error("No forecast has been run yet.", 404)
    model = request.args.get("model", r["selected"])
    if model not in r["metrics"]:
        model = r["selected"]
    daily = request.args.get("resolution", r["resolution"]) == "daily"
    summary = pd.DataFrame([{"model": n, "MAPE %": round(m["mape"], 2), "MAE kWh": round(m["mae"]),
                             "RMSE kWh": round(m["rmse"]),
                             "Total Volume Error %": round(m["volume_error"], 2)}
                            for n, m in r["metrics"].items()])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        summary.to_excel(w, sheet_name="Metrics", index=False)
        table(r["validation"], model, daily, True).to_excel(w, sheet_name="Validation", index=False)
        table(r["forecast"], model, daily, False).to_excel(w, sheet_name="Forecast", index=False)
        for ws in w.sheets.values():
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = 22
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"consumption_forecast_{r['run_id']}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.errorhandler(413)
def too_large(_):
    return error("File is larger than 50 MB.", 413)


if __name__ == "__main__":
    print("EnergyCast is running at http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
