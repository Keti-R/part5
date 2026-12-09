import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class DatasetManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.data_dir = Path(self.temp_dir.name)

        self.original_job = app.job.copy()
        self.addCleanup(self._restore_job)
        app.job.update(status="idle", progress=0, message="", error=None)

        for name, value in (
            ("DATA", self.data_dir),
            ("STATE_FILE", self.data_dir / "state.json"),
            ("RESULT_FILE", self.data_dir / "result.json"),
        ):
            patcher = patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.current_file = self.data_dir / "current.xlsx"
        self.current_file.write_bytes(b"test workbook")
        app.STATE_FILE.write_text(
            json.dumps({
                "dataset": {"name": "current.xlsx"},
                "uploads": [{"name": "current.xlsx", "status": "Passed"}],
            }),
            encoding="utf-8",
        )
        app.RESULT_FILE.write_text('{"run_id":"test-run"}', encoding="utf-8")
        self.client = app.app.test_client()

    def _restore_job(self):
        app.job.clear()
        app.job.update(self.original_job)

    def test_delete_removes_workbook_and_result_but_keeps_upload_history(self):
        response = self.client.post("/api/delete", headers={"X-EnergyCast": "1"})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        self.assertFalse(self.current_file.exists())
        self.assertFalse(app.RESULT_FILE.exists())
        state = json.loads(app.STATE_FILE.read_text(encoding="utf-8"))
        self.assertIsNone(state["dataset"])
        self.assertEqual(state["uploads"], [{"name": "current.xlsx", "status": "Passed"}])

    def test_delete_is_rejected_while_forecast_is_running(self):
        app.job.update(status="running")

        response = self.client.post("/api/delete", headers={"X-EnergyCast": "1"})

        self.assertEqual(response.status_code, 409)
        self.assertTrue(self.current_file.exists())
        self.assertTrue(app.RESULT_FILE.exists())
        state = json.loads(app.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(state["dataset"], {"name": "current.xlsx"})

    def test_clear_history_keeps_active_dataset_and_forecast(self):
        response = self.client.post("/api/history/clear", headers={"X-EnergyCast": "1"})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        self.assertTrue(self.current_file.exists())
        self.assertTrue(app.RESULT_FILE.exists())
        state = json.loads(app.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(state["dataset"], {"name": "current.xlsx"})
        self.assertEqual(state["uploads"], [])

    def test_clear_history_button_is_wired_to_clear_history_endpoint(self):
        frontend = (Path(app.app.static_folder) / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="clearUploadHistory"', frontend)
        self.assertIn("clearHistoryButton.onclick", frontend)
        self.assertIn("api('/api/history/clear', { method: 'POST' })", frontend)


if __name__ == "__main__":
    unittest.main()
