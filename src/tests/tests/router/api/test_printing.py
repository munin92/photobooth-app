import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from photobooth.appconfig import appconfig
from photobooth.routers.api import printing
from photobooth.utils.printer import PrinterDetails, PrinterStatus, PrintJobInfo, PrintJobState
from photobooth.utils.printjob_tracker import PrintJobTracker

MODULE = "photobooth.routers.api.printing"
ITEM_A = str(uuid.uuid4())
ITEM_B = str(uuid.uuid4())


def _action(printer_name: str):
    return SimpleNamespace(processing=SimpleNamespace(printer_name=printer_name))


@pytest.fixture(autouse=True)
def _fresh_cache():
    printing.reset_queue_status_cache()
    yield
    printing.reset_queue_status_cache()


@pytest.fixture
def tracker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PrintJobTracker:
    tracker = PrintJobTracker(tmp_path / "jobs.json")
    monkeypatch.setattr(f"{MODULE}.print_job_tracker", tracker)
    return tracker


def _jobs(*states: tuple[str, PrintJobState]):
    return lambda name: [PrintJobInfo(id=job_id, owner="x", state=state) for job_id, state in states]


def test_queue_status_full(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    monkeypatch.setattr(
        f"{MODULE}.get_printer_details",
        lambda name: PrinterDetails(PrinterStatus.BUSY, ["media-empty-error"], "The printer is not responding."),
    )
    monkeypatch.setattr(
        f"{MODULE}.get_print_jobs",
        _jobs(
            ("P-1", PrintJobState.COMPLETED),
            ("P-2", PrintJobState.PROCESSING),
            ("P-3", PrintJobState.PENDING),
            ("P-4", PrintJobState.ABORTED),
            ("P-5", PrintJobState.CANCELED),
            ("Q-9", PrintJobState.PENDING),
        ),
    )
    for job_id, item in [("P-1", ITEM_A), ("P-2", ITEM_A), ("P-3", ITEM_B), ("P-4", ITEM_B), ("P-5", ITEM_B), ("P-6", ITEM_A)]:
        tracker.record(job_id, item, "P")
    tracker.record("Q-9", ITEM_B, "Q")  # other printer, ignored for media stats

    response = client.get("/print/queue-status")
    assert response.status_code == 200
    data = response.json()

    assert data["printer"] == {
        "name": "P",
        "status": "busy",
        "reasons": ["media-empty-error"],
        "message": "The printer is not responding.",
    }
    assert data["queue_depth"] == 3
    assert {j["id"]: j["state"] for j in data["jobs"]} == {
        "P-1": "completed",
        "P-2": "processing",
        "P-3": "pending",
        "P-4": "aborted",
        "P-5": "canceled",
        "Q-9": "pending",
    }
    assert next(j for j in data["jobs"] if j["id"] == "P-3")["mediaitem_id"] == ITEM_B
    # P-6 is tracked but CUPS forgot it: counted as completed
    assert data["media"][ITEM_A] == {"queued": 0, "printing": True, "completed": 2, "failed": 0, "canceled": 0}
    assert data["media"][ITEM_B] == {"queued": 1, "printing": False, "completed": 0, "failed": 1, "canceled": 1}
    assert isinstance(data["timestamp"], float)


def test_queue_status_no_printer_configured(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("")])

    data = client.get("/print/queue-status").json()

    assert data["printer"] == {"name": "", "status": "unknown", "reasons": [], "message": None}
    assert data["queue_depth"] == 0
    assert data["jobs"] == []
    assert data["media"] == {}


def test_queue_status_lpstat_fails_degrades(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    tracker.record("P-1", ITEM_A, "P")

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(f"{MODULE}.get_printer_details", _raise)
    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _raise)

    response = client.get("/print/queue-status")
    assert response.status_code == 200
    data = response.json()

    assert data["printer"]["status"] == "unknown"
    assert data["printer"]["name"] == "P"
    assert data["queue_depth"] == 0
    assert data["jobs"] == []
    assert data["media"] == {}  # unknown state must not be reported as "completed"


def test_queue_status_jobs_fail_printer_still_reported(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    monkeypatch.setattr(f"{MODULE}.get_printer_details", lambda name: PrinterDetails(PrinterStatus.OK))

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _raise)

    data = client.get("/print/queue-status").json()
    assert data["printer"]["status"] == "ok"
    assert data["jobs"] == []


def test_queue_status_ignores_printer_name_from_client(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    captured: dict[str, str] = {}

    def _details(name):
        captured["details"] = name
        return PrinterDetails(PrinterStatus.OK)

    def _get_jobs(name):
        captured["jobs"] = name
        return []

    monkeypatch.setattr(f"{MODULE}.get_printer_details", _details)
    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _get_jobs)

    data = client.get("/print/queue-status", params={"printer_name": "-hevil.example"}).json()

    assert data["printer"]["name"] == "P"
    assert captured == {"details": "P", "jobs": "P"}


def test_queue_status_finished_jobs_capped(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    monkeypatch.setattr(f"{MODULE}.get_printer_details", lambda name: PrinterDetails(PrinterStatus.OK))
    monkeypatch.setattr(
        f"{MODULE}.get_print_jobs", _jobs(*[(f"P-{i}", PrintJobState.COMPLETED) for i in range(100)], ("P-100", PrintJobState.PENDING))
    )

    data = client.get("/print/queue-status").json()

    assert len(data["jobs"]) == 31
    assert data["queue_depth"] == 1


def test_cancel_media_cancels_only_unfinished_jobs_of_item(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    tracker.record("P-1", ITEM_A, "P")
    tracker.record("P-2", ITEM_A, "P")
    tracker.record("P-3", ITEM_A, "P")
    tracker.record("P-4", ITEM_B, "P")
    monkeypatch.setattr(
        f"{MODULE}.get_print_jobs",
        _jobs(("P-1", PrintJobState.COMPLETED), ("P-2", PrintJobState.PENDING), ("P-3", PrintJobState.PROCESSING), ("P-4", PrintJobState.PENDING)),
    )
    canceled_ids: list[str] = []
    monkeypatch.setattr(f"{MODULE}.cancel_print_jobs", lambda ids: canceled_ids.extend(ids) or len(ids))

    response = client.post(f"/print/media/{ITEM_A}/cancel")

    assert response.status_code == 200
    assert response.json() == {"canceled": 2}
    assert canceled_ids == ["P-2", "P-3"]


def test_cancel_media_untracked_item(client: TestClient, tracker: PrintJobTracker):
    response = client.post(f"/print/media/{uuid.uuid4()}/cancel")
    assert response.status_code == 200
    assert response.json() == {"canceled": 0}


def test_cancel_media_invalid_id(client: TestClient):
    assert client.post("/print/media/not-a-uuid/cancel").status_code == 422


def test_cancel_media_print_system_down(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    tracker.record("P-1", ITEM_A, "P")

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _raise)

    assert client.post(f"/print/media/{ITEM_A}/cancel").status_code == 503


def test_queue_status_is_cached_between_polls(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    calls = []
    monkeypatch.setattr(f"{MODULE}.get_printer_details", lambda name: calls.append(name) or PrinterDetails(PrinterStatus.OK))
    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _jobs())

    assert client.get("/print/queue-status").json()["reachable"] is True
    client.get("/print/queue-status")

    assert calls == ["P"]


def test_queue_status_unreachable_when_cups_fails(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])

    def _down(name):
        raise RuntimeError("cups down")

    monkeypatch.setattr(f"{MODULE}.get_printer_details", _down)
    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _down)

    data = client.get("/print/queue-status").json()

    assert data["reachable"] is False
    assert data["printer"]["status"] == "unknown"


def test_cancel_media_drops_cached_status(client: TestClient, monkeypatch: pytest.MonkeyPatch, tracker: PrintJobTracker):
    monkeypatch.setattr(appconfig.share, "actions", [_action("P")])
    calls = []
    monkeypatch.setattr(f"{MODULE}.get_printer_details", lambda name: calls.append(name) or PrinterDetails(PrinterStatus.OK))
    monkeypatch.setattr(f"{MODULE}.get_print_jobs", _jobs())

    client.get("/print/queue-status")
    client.post(f"/print/media/{ITEM_A}/cancel")
    client.get("/print/queue-status")

    assert calls == ["P", "P"]
