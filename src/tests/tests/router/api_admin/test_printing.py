from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from photobooth.appconfig import appconfig

MODULE = "photobooth.routers.api_admin.printing"


def _action(printer_name: str):
    return SimpleNamespace(processing=SimpleNamespace(printer_name=printer_name))


def test_cancel_all_requires_auth(client: TestClient):
    client.headers = {}
    assert client.post("/admin/print/cancel-all").status_code == 401


def test_cancel_all_sums_configured_printers(client_authenticated: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("A"), _action("B"), _action("A"), _action("")])
    calls: list[str] = []
    monkeypatch.setattr(f"{MODULE}.cancel_all_print_jobs", lambda name: calls.append(name) or 2)

    response = client_authenticated.post("/admin/print/cancel-all")

    assert response.status_code == 200
    assert response.json() == {"canceled": 4}
    assert calls == ["A", "B"]


def test_cancel_all_no_printer(client_authenticated: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("")])

    assert client_authenticated.post("/admin/print/cancel-all").json() == {"canceled": 0}


def test_cancel_all_failure(client_authenticated: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig.share, "actions", [_action("A")])

    def _raise(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(f"{MODULE}.cancel_all_print_jobs", _raise)

    assert client_authenticated.post("/admin/print/cancel-all").status_code == 503
