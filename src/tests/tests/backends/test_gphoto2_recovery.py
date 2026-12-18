"""capture retry and reinit logic of the gphoto2 backend, with a mocked camera (no hardware needed)."""

import io
import threading
import time
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PIL import Image

try:
    from photobooth.services.backends import gphoto2 as backend_module
    from photobooth.services.backends.gphoto2 import GpEvents, Gphoto2Backend, gp
except ImportError:
    pytest.skip(reason="gphoto2 not available", allow_module_level=True)

from photobooth.services.config.groups.cameras import GroupCameraGphoto2

BUSY = gp.GPhoto2Error(-110)  # GP_ERROR_CAMERA_BUSY
IO_ERROR = gp.GPhoto2Error(-7)  # GP_ERROR_IO


_buf = io.BytesIO()
Image.new("RGB", (4, 4)).save(_buf, format="JPEG")
JPEG = _buf.getvalue()


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


class FakeCamera:
    """trigger_capture raises the queued errors in order, then succeeds and queues a jpeg as capture result."""

    def __init__(self, trigger_errors: list[Exception | None]):
        self.trigger_errors = list(trigger_errors)
        self.trigger_calls = 0
        self._events: list[tuple[int, object]] = []

    def trigger_capture(self):
        self.trigger_calls += 1
        error = self.trigger_errors.pop(0) if self.trigger_errors else None
        if error:
            raise error
        self._events = [
            (GpEvents.GP_EVENT_FILE_ADDED.value, SimpleNamespace(folder="/", name="IMG_0001.JPG")),
            (GpEvents.GP_EVENT_CAPTURE_COMPLETE.value, None),
        ]

    def wait_for_event(self, timeout):
        return self._events.pop(0) if self._events else (GpEvents.GP_EVENT_TIMEOUT.value, None)

    def file_get(self, folder, name, typ):
        return SimpleNamespace(save=lambda path: Path(path).write_bytes(JPEG))


@pytest.fixture
def make_backend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Generator:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(backend_module, "CAPTURE_RETRY_DELAY", 0.0)
    backends: list[tuple[Gphoto2Backend, threading.Thread]] = []

    def _make(trigger_errors: list[Exception | None]) -> tuple[Gphoto2Backend, FakeCamera]:
        backend = Gphoto2Backend(GroupCameraGphoto2())
        camera = FakeCamera(trigger_errors)
        backend._camera = camera  # pyrefly: ignore [bad-assignment]
        backend._handle_switchmode = lambda parameterset: None  # type: ignore[method-assign]
        backend.setup_resource = MagicMock()  # type: ignore[method-assign]
        backend.teardown_resource = MagicMock()  # type: ignore[method-assign]
        backend._stop_event.clear()
        thread = threading.Thread(target=backend.run_service, daemon=True)
        thread.start()
        backends.append((backend, thread))
        return backend, camera

    yield _make

    for backend, thread in backends:
        backend._stop_event.set()
        thread.join(timeout=5)


def test_busy_then_success_returns_file_without_reinit(make_backend):
    backend, camera = make_backend([BUSY, None])

    assert backend.wait_for_still_file().is_file()

    assert camera.trigger_calls == 2
    backend.setup_resource.assert_not_called()
    assert backend._capture_failures == 0


def test_busy_every_attempt_fails_request_and_reinits_on_third_failure(make_backend):
    backend, camera = make_backend([BUSY] * 9 + [None])

    for _ in range(3):
        with pytest.raises(TimeoutError, match="capture failed"):
            backend.wait_for_still_file()

    assert camera.trigger_calls == 9  # 3 attempts per request
    wait_until(lambda: backend.setup_resource.called)  # reinit runs right after the request was failed
    backend.teardown_resource.assert_called_once()
    backend.setup_resource.assert_called_once()
    assert backend._capture_failures == 0

    # camera is usable again after the reinit
    assert backend.wait_for_still_file().is_file()


def test_no_reinit_before_third_consecutive_failure(make_backend):
    backend, camera = make_backend([BUSY] * 3 + [None] + [BUSY] * 3)

    with pytest.raises(TimeoutError):
        backend.wait_for_still_file()
    assert backend.wait_for_still_file().is_file()  # success resets the counter
    with pytest.raises(TimeoutError):
        backend.wait_for_still_file()

    backend.setup_resource.assert_not_called()
    assert backend._capture_failures == 1


def test_other_error_is_not_retried(make_backend):
    backend, camera = make_backend([IO_ERROR])

    with pytest.raises(TimeoutError, match="capture failed"):
        backend.wait_for_still_file()

    assert camera.trigger_calls == 1
    backend.setup_resource.assert_not_called()
    assert backend._capture_failures == 1


def test_still_timeout_covers_all_retries():
    backend = Gphoto2Backend(GroupCameraGphoto2())
    assert backend._still_wait_timeout() >= 8 + (backend_module.CAPTURE_TRIGGER_ATTEMPTS - 1) * 5
