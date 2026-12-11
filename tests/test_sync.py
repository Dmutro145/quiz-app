"""Тести черги синхронізації з Google Sheets (Transactional Outbox)."""
import json
import time

import pytest
import requests
from fastapi.testclient import TestClient

import main
from tests.test_app import raw_db, run_test

URL = "https://script.example.test/exec"


class FakeResponse:
    def __init__(self, status_code=200, json_body=None):
        self.status_code = status_code
        self._json_body = json_body or {"status": "ok"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._json_body


def queue_rows():
    conn = raw_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM sync_queue ORDER BY id")]
    finally:
        conn.close()


def make_due():
    """Робить так, щоб повторна спроба настала негайно (замість очікування паузи)."""
    conn = raw_db()
    conn.execute("UPDATE sync_queue SET next_retry_at = 0")
    conn.commit()
    conn.close()


@pytest.fixture()
def sheets(monkeypatch):
    """Вмикає синхронізацію й підміняє мережу: calls - усі запити, behavior - що відповідати."""
    monkeypatch.setenv("APPS_SCRIPT_URL", URL)
    state = {"calls": [], "behavior": lambda: FakeResponse(200)}

    def fake_post(url, json=None, timeout=None):
        state["calls"].append((url, json))
        return state["behavior"]()

    monkeypatch.setattr(main.requests, "post", fake_post)
    return state


def test_nothing_is_queued_when_sheets_not_configured(client):
    run_test(client)
    assert queue_rows() == []


def test_result_is_queued_in_same_transaction_with_result_id(client, sheets):
    run_test(client)
    rows = queue_rows()
    assert len(rows) == 1
    payload = json.loads(rows[0]["payload"])
    result = raw_db().execute("SELECT id FROM results").fetchone()
    assert payload[-1] == result["id"] == rows[0]["result_id"]
    assert rows[0]["sync_status"] == "pending" and rows[0]["attempts"] == 0
    assert sheets["calls"] == []  # тест-клієнт без воркера: відправка лише викликом process_sync_queue_once


def test_successful_send_marks_synced_and_is_not_repeated(client, sheets):
    run_test(client)
    assert main.process_sync_queue_once() == 1
    row = queue_rows()[0]
    assert row["sync_status"] == "synced" and row["attempts"] == 1 and row["synced_at"]
    assert sheets["calls"][0][0] == URL
    assert main.process_sync_queue_once() == 0
    assert len(sheets["calls"]) == 1


def test_failed_send_is_retried_later_and_result_is_not_lost(client, sheets):
    run_test(client)

    def down():
        raise requests.ConnectionError("Google недоступний")

    sheets["behavior"] = down
    assert main.process_sync_queue_once() == 0
    row = queue_rows()[0]
    assert row["sync_status"] == "pending" and row["attempts"] == 1
    assert "недоступний" in row["error_message"]
    assert row["next_retry_at"] > time.time()

    # Поки пауза не минула, повторної спроби немає.
    assert main.process_sync_queue_once() == 0
    assert len(sheets["calls"]) == 1

    # Google відновився, пауза минула - запис доставлено, а результат у базі один.
    sheets["behavior"] = lambda: FakeResponse(200)
    make_due()
    assert main.process_sync_queue_once() == 1
    row = queue_rows()[0]
    assert row["sync_status"] == "synced" and row["attempts"] == 2 and row["error_message"] is None
    assert raw_db().execute("SELECT COUNT(*) AS n FROM results").fetchone()["n"] == 1


def test_http_error_is_retried(client, sheets):
    run_test(client)
    sheets["behavior"] = lambda: FakeResponse(500)
    assert main.process_sync_queue_once() == 0
    row = queue_rows()[0]
    assert row["sync_status"] == "pending" and row["error_message"] == "HTTP 500"


def test_backoff_grows_and_is_capped(client, sheets):
    run_test(client)
    sheets["behavior"] = lambda: FakeResponse(503)
    delays = []
    for _ in range(12):
        make_due()
        before = time.time()
        main.process_sync_queue_once()
        delays.append(round(queue_rows()[0]["next_retry_at"] - before))
    assert delays[0] == main.SYNC_BACKOFF_BASE_SEC
    assert delays[1] == 2 * main.SYNC_BACKOFF_BASE_SEC
    assert max(delays) == main.SYNC_BACKOFF_MAX_SEC


def test_sync_status_endpoint(client, sheets):
    run_test(client)
    assert client.get("/api/teacher/sync-status").json() == {"pending": 1, "synced": 0, "last_error": None}
    main.process_sync_queue_once()
    assert client.get("/api/teacher/sync-status").json()["synced"] == 1


def test_background_worker_delivers_result(tmp_path, monkeypatch):
    """Повний шлях: запущений разом із застосунком працівник сам відправляє результат."""
    monkeypatch.setenv("QUIZ_DB_PATH", str(tmp_path / "worker.db"))
    monkeypatch.setenv("QUIZ_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.delenv("TEACHER_PASSWORD", raising=False)
    monkeypatch.setenv("APPS_SCRIPT_URL", URL)
    calls = []
    monkeypatch.setattr(main.requests, "post", lambda url, json=None, timeout=None: calls.append(json) or FakeResponse(200))

    with TestClient(main.app) as client:
        run_test(client)
        for _ in range(50):
            if calls:
                break
            time.sleep(0.1)
        assert len(calls) == 1
        for _ in range(50):
            if queue_rows()[0]["sync_status"] == "synced":
                break
            time.sleep(0.1)
        assert queue_rows()[0]["sync_status"] == "synced"

def test_apps_script_error_in_body_is_treated_as_failure(client, sheets):
    run_test(client)

    def appscript_error():
        return FakeResponse(
            200,
            {"status": "error", "message": "No permission to edit sheet"},
        )

    sheets["behavior"] = appscript_error
    assert main.process_sync_queue_once() == 0
    
    row = queue_rows()[0]
    assert row["sync_status"] == "pending"
    assert row["attempts"] == 1
    assert "Apps Script error" in row["error_message"]