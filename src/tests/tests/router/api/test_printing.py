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
    assert data["printer_status"]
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
