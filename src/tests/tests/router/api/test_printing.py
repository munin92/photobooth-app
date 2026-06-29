from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from photobooth.appconfig import appconfig
from photobooth.utils.printer import PrinterStatus


def _action(printer_name: str):
    return SimpleNamespace(processing=SimpleNamespace(printer_name=printer_name))


def test_queue_status_with_printer(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("PDF")])
    monkeypatch.setattr(
        "photobooth.routers.api.printing.get_printer_status",
        lambda name: (PrinterStatus.OK, "printer pdf is idle."),
    )
    monkeypatch.setattr(
        "photobooth.routers.api.printing.get_print_queue",
        lambda name: (2, [{"id": "P-1", "owner": "x"}, {"id": "P-2", "owner": "y"}]),
    )

    response = client.get("/print/queue-status")
    assert response.status_code == 200

    data = response.json()
    assert data["printer_name"] == "PDF"
    assert data["queue_depth"] == 2
    assert data["printer_status"] == "ok"
    assert len(data["jobs"]) == 2


def test_queue_status_no_printer_configured(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("")])

    response = client.get("/print/queue-status")
    assert response.status_code == 200

    data = response.json()
    assert data["printer_name"] == ""
    assert data["queue_depth"] == 0
    assert data["printer_status"] == "unknown"
    assert data["jobs"] == []


def test_queue_status_printer_status_raises(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """get_printer_status raising must not 500: status degrades to 'unknown', queue still reported."""
    monkeypatch.setattr(appconfig.share, "actions", [_action("PDF")])

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr("photobooth.routers.api.printing.get_printer_status", _raise)
    monkeypatch.setattr(
        "photobooth.routers.api.printing.get_print_queue",
        lambda name: (1, [{"id": "PDF-1", "owner": "x"}]),
    )

    response = client.get("/print/queue-status")
    assert response.status_code == 200

    data = response.json()
    assert data["printer_status"] == "unknown"
    assert data["queue_depth"] == 1
    assert len(data["jobs"]) == 1


def test_queue_status_print_queue_raises(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """get_print_queue raising must not 500: jobs empty, depth 0, printer status still reported."""
    monkeypatch.setattr(appconfig.share, "actions", [_action("PDF")])
    monkeypatch.setattr(
        "photobooth.routers.api.printing.get_printer_status",
        lambda name: (PrinterStatus.OK, "printer pdf is idle."),
    )

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr("photobooth.routers.api.printing.get_print_queue", _raise)

    response = client.get("/print/queue-status")
    assert response.status_code == 200

    data = response.json()
    assert data["printer_status"] == "ok"
    assert data["queue_depth"] == 0
    assert data["jobs"] == []


def test_queue_status_printer_name_override(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """The ?printer_name=Foo query override is passed through to the utils."""
    captured: dict[str, str] = {}

    def _status(name):
        captured["status"] = name
        return PrinterStatus.OK, "printer foo is idle."

    def _queue(name):
        captured["queue"] = name
        return 0, []

    monkeypatch.setattr("photobooth.routers.api.printing.get_printer_status", _status)
    monkeypatch.setattr("photobooth.routers.api.printing.get_print_queue", _queue)

    response = client.get("/print/queue-status", params={"printer_name": "Foo"})
    assert response.status_code == 200

    data = response.json()
    assert data["printer_name"] == "Foo"
    assert captured["status"] == "Foo"
    assert captured["queue"] == "Foo"
