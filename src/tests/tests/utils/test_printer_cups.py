"""parsing of real `lpstat` output, captured from a CUPS 2.x container (LANG=C)."""

import subprocess
from unittest.mock import patch

import pytest

from photobooth.utils import printer
from photobooth.utils.printer import (
    PrinterStatus,
    PrintJobState,
    cancel_all_print_jobs_linux,
    cancel_print_jobs_linux,
    get_print_jobs_linux,
    get_print_queue_linux,
    get_printer_details_linux,
    get_printer_status_linux,
    parse_printer_details_linux,
)

PRINTER_IDLE = """printer DEAD is idle.  enabled since Fri Dec 18 20:58:25 2026
\tForm mounted:
\tContent types: any
\tPrinter types: unknown
\tDescription: DEAD
\tAlerts: none
\tLocation:
\tConnection: direct
"""

PRINTER_PRINTING_MESSAGE = """printer HOLD now printing HOLD-2.  enabled since Fri Dec 18 20:58:28 2026
\tThe printer may not exist or is unavailable at this time.
\tForm mounted:
\tContent types: any
\tAlerts: none
\tLocation:
"""

PRINTER_IDLE_AFTER_ABORT = """printer DEAD is idle.  enabled since Fri Dec 18 20:59:13 2026
\tThe printer is not responding.
\tForm mounted:
\tContent types: any
\tAlerts: none
"""

PRINTER_DISABLED = """printer DEAD disabled since Fri Dec 18 20:59:33 2026 -
\tPaused
\tForm mounted:
\tContent types: any
\tAlerts: paused
"""

# alerts are space separated printer-state-reasons (format from CUPS source, not producible in the container)
PRINTER_WITH_REASONS = """printer SELPHY_CP1500 disabled since Fri Dec 18 20:59:33 2026 -
\tUnable to connect to printer
\tForm mounted:
\tContent types: any
\tAlerts: media-empty-error marker-supply-empty-warning offline-report
"""

JOBS_ALL_LONG = """DEAD-5                  root              1024   Fri Dec 18 20:58:31 2026
\tStatus: The printer is not responding.
\tAlerts: aborted-by-system
\tqueued for DEAD
DEAD-6                  root              1024   Fri Dec 18 20:58:31 2026
\tStatus: The printer is not responding.
\tAlerts: aborted-by-system
\tqueued for DEAD
HOLD-7                  root              1024   Fri Dec 18 20:59:47 2026
\tStatus: The printer may not exist or is unavailable at this time.
\tAlerts: job-printing
\tqueued for HOLD
HOLD-8                  root              1024   Fri Dec 18 20:59:47 2026
\tAlerts: none
\tqueued for HOLD
HOLD-9                  root              1024   Fri Dec 18 20:59:47 2026
\tAlerts: none
\tqueued for HOLD
HOLD-10                 root              1024   Fri Dec 18 20:59:47 2026
\tAlerts: job-canceled-by-user
\tqueued for HOLD
HOLD-11                 root              1024   Fri Dec 18 20:58:25 2026
\tStatus:
\tAlerts: job-completed-successfully
\tqueued for HOLD
"""

# HOLD-9 was canceled while pending: still "Alerts: none" in -W all, but no longer listed as not-completed
JOBS_NOT_COMPLETED = """HOLD-7                  root              1024   Fri Dec 18 20:59:47 2026
HOLD-8                  root              1024   Fri Dec 18 20:59:47 2026
"""


def test_parse_printer_idle():
    details = parse_printer_details_linux(PRINTER_IDLE)
    assert details.status is PrinterStatus.OK
    assert details.reasons == []
    assert details.message is None


def test_parse_printer_printing_with_message():
    details = parse_printer_details_linux(PRINTER_PRINTING_MESSAGE)
    assert details.status is PrinterStatus.BUSY
    assert details.message == "The printer may not exist or is unavailable at this time."


def test_parse_printer_idle_with_old_error_message():
    details = parse_printer_details_linux(PRINTER_IDLE_AFTER_ABORT)
    assert details.status is PrinterStatus.OK
    assert details.message == "The printer is not responding."


def test_parse_printer_disabled():
    details = parse_printer_details_linux(PRINTER_DISABLED)
    assert details.status is PrinterStatus.DISABLED
    assert details.reasons == ["paused"]
    assert details.message == "Paused"


def test_parse_printer_reasons():
    details = parse_printer_details_linux(PRINTER_WITH_REASONS)
    assert details.reasons == ["media-empty-error", "marker-supply-empty-warning", "offline-report"]
    assert details.message == "Unable to connect to printer"


def test_parse_printer_garbage():
    details = parse_printer_details_linux("")
    assert details.status is PrinterStatus.UNKNOWN
    assert details.reasons == []


def test_get_printer_details_uses_english_locale(monkeypatch: pytest.MonkeyPatch):
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        return PRINTER_IDLE

    monkeypatch.setattr(subprocess, "check_output", fake)
    assert get_printer_details_linux("DEAD").status is PrinterStatus.OK
    assert calls[0] == ["env", "LANG=C", "LC_ALL=C", "lpstat", "-l", "-p", "DEAD"]


def test_get_printer_details_failure_raises(monkeypatch: pytest.MonkeyPatch):
    def fake(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, output='lpstat: Invalid destination name in list "NOPE".')

    monkeypatch.setattr(subprocess, "check_output", fake)
    with pytest.raises(RuntimeError):
        get_printer_details_linux("NOPE")


def _fake_lpstat(monkeypatch: pytest.MonkeyPatch):
    def fake(cmd, **kwargs):
        return JOBS_NOT_COMPLETED if "not-completed" in cmd else JOBS_ALL_LONG

    monkeypatch.setattr(subprocess, "check_output", fake)


def test_get_print_jobs_states(monkeypatch: pytest.MonkeyPatch):
    _fake_lpstat(monkeypatch)

    jobs = {j.id: j.state for j in get_print_jobs_linux("X")}

    assert jobs == {
        "DEAD-5": PrintJobState.ABORTED,
        "DEAD-6": PrintJobState.ABORTED,
        "HOLD-7": PrintJobState.PROCESSING,
        "HOLD-8": PrintJobState.PENDING,
        "HOLD-9": PrintJobState.CANCELED,
        "HOLD-10": PrintJobState.CANCELED,
        "HOLD-11": PrintJobState.COMPLETED,
    }


def test_get_print_jobs_owner(monkeypatch: pytest.MonkeyPatch):
    _fake_lpstat(monkeypatch)
    assert get_print_jobs_linux("X")[0].owner == "root"


def test_get_print_jobs_empty(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "")
    assert get_print_jobs_linux("X") == []


def test_get_print_jobs_failure_raises(monkeypatch: pytest.MonkeyPatch):
    def fake(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(subprocess, "check_output", fake)
    with pytest.raises(RuntimeError):
        get_print_jobs_linux("X")


def test_cancel_print_jobs_counts_successes(monkeypatch: pytest.MonkeyPatch):
    issued = []

    def fake_run(cmd, **kwargs):
        issued.append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if cmd[-1] == "HOLD-8" else 1)

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert cancel_print_jobs_linux(["HOLD-7", "HOLD-8", "--evil -a"]) == 1
    assert [c[-1] for c in issued] == ["HOLD-7", "HOLD-8"]  # malformed id never reaches the shell command
    assert issued[0][:5] == ["env", "LANG=C", "LC_ALL=C", "cancel", "HOLD-7"]


def test_cancel_all_counts_unfinished(monkeypatch: pytest.MonkeyPatch):
    _fake_lpstat(monkeypatch)
    issued = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: issued.append(cmd) or subprocess.CompletedProcess(cmd, 0))

    assert cancel_all_print_jobs_linux("HOLD") == 2
    assert issued[0][-3:] == ["cancel", "-a", "HOLD"]


def test_dispatch_unsupported_platform(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(printer.sys, "platform", "plan9")
    with pytest.raises(OSError):
        printer.get_print_jobs("X")
    with pytest.raises(OSError):
        printer.cancel_print_jobs(["X-1"])


@pytest.mark.parametrize("name", ["-hevil.example", "", "a b", "a/b", "x,y"])
def test_option_like_or_invalid_printer_names_never_reach_cups(name):
    with patch("subprocess.check_output") as check_output, patch("subprocess.run") as run:
        for call in (get_printer_details_linux, get_print_jobs_linux, cancel_all_print_jobs_linux, get_printer_status_linux, get_print_queue_linux):
            with pytest.raises((ValueError, RuntimeError)):
                call(name)
        check_output.assert_not_called()
        run.assert_not_called()


def test_option_like_job_ids_are_not_canceled():
    with patch("subprocess.run") as run:
        assert cancel_print_jobs_linux(["-a", "-hevil-1"]) == 0
        run.assert_not_called()
