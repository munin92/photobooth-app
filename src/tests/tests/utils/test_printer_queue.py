import logging
import subprocess

from photobooth.utils.printer import get_print_queue_linux

logger = logging.getLogger(name=None)


def test_get_print_queue_linux_multiple_jobs(monkeypatch):
    sample = (
        "SELPHY_CP1500-8         remroot         462848   Fri Jun 26 12:05:58 2026\n"
        "SELPHY_CP1500-9         remroot         462848   Fri Jun 26 12:06:12 2026\n"
    )
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: sample)

    queue_depth, jobs = get_print_queue_linux("SELPHY_CP1500")

    assert queue_depth == 2
    assert jobs[0]["id"] == "SELPHY_CP1500-8"
    assert jobs[0]["owner"] == "remroot"


def test_get_print_queue_linux_empty(monkeypatch):
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "")

    queue_depth, jobs = get_print_queue_linux("SELPHY_CP1500")

    assert queue_depth == 0
    assert jobs == []
