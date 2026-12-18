import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from enum import StrEnum


class PrinterStatus(StrEnum):
    OK = "ok"
    BUSY = "busy"
    DISABLED = "disabled"
    UNKNOWN = "unknown"

    # there are many more states but none of these can be get reliable for all printers on all platforms.
    # so we focus on the 4 most important and fallback to UNKNOWN

    # OFFLINE = "offline"
    # PAPER_OUT = "paper_out"
    # COVER_OPEN = "cover_open"
    # JAM = "jam"


@dataclass
class PrinterStateChange:
    printer: str
    old: PrinterStatus | None
    new: PrinterStatus
    raw: str


def classify_linux(output):
    if "idle" in output:
        return PrinterStatus.OK
    if "disabled" in output:
        return PrinterStatus.DISABLED
    if "printing" in output:
        return PrinterStatus.BUSY

    return PrinterStatus.UNKNOWN


def get_printer_status_linux(printer_name: str):
    try:
        # force english because later parsing.
        status_raw = subprocess.check_output(
            ["lpstat", "-p", _checked_name(printer_name)],
            text=True,
            stderr=subprocess.STDOUT,
            env={"LANG": "C", "LC_ALL": "C"},
        ).lower()
    except Exception as exc:
        raise RuntimeError(f"Error getting stats for printer '{printer_name}'") from exc

    status = classify_linux(status_raw)

    return status, status_raw


# -------------------------
# Windows (pywin32)
# -------------------------
def classify_windows(status_flags: int):
    BUSY = 0x00000200
    PRINTER_STATUS_PAUSED = 0x00000001
    OK = 0x00000000

    if status_flags == OK:
        return PrinterStatus.OK
    if status_flags & PRINTER_STATUS_PAUSED:
        return PrinterStatus.DISABLED
    if status_flags & BUSY:
        return PrinterStatus.BUSY

    return PrinterStatus.UNKNOWN


def get_printer_status_windows(printer_name: str) -> tuple[PrinterStatus, int]:
    import pywintypes  # pyrefly: ignore [missing-import]
    import win32print  # pyrefly: ignore [missing-import]

    try:
        handle = win32print.OpenPrinter(printer_name)
    except pywintypes.error as exc:
        raise RuntimeError(f"Error opening printer '{printer_name}' to get status") from exc

    try:
        info6 = win32print.GetPrinter(handle, 6)
        status_raw = info6["Status"]
    finally:
        win32print.ClosePrinter(handle)

    status = classify_windows(status_raw)

    return status, status_raw


# -------------------------
# Unified API
# -------------------------
def get_printer_status(printer_name):
    if sys.platform == "win32":
        return get_printer_status_windows(printer_name)
    elif sys.platform in ("linux", "darwin"):
        return get_printer_status_linux(printer_name)

    raise OSError(f"System '{sys.platform}' not supported.")


# -------------------------
# Print Queue
# -------------------------
def get_print_queue_linux(printer_name: str):
    try:
        queue_raw = subprocess.check_output(
            ["lpstat", "-o", _checked_name(printer_name)],
            text=True,
            stderr=subprocess.STDOUT,
            env={"LANG": "C", "LC_ALL": "C"},
        )
    except Exception as exc:
        raise RuntimeError(f"Error getting queue for printer '{printer_name}'") from exc

    jobs = []
    for line in queue_raw.splitlines():
        tokens = line.split()
        if len(tokens) < 2 or "-" not in tokens[0]:
            continue
        jobs.append({"id": tokens[0], "owner": tokens[1]})

    return len(jobs), jobs


def get_print_queue_windows(printer_name):
    import pywintypes  # pyrefly: ignore [missing-import]
    import win32print  # pyrefly: ignore [missing-import]

    try:
        handle = win32print.OpenPrinter(printer_name)
    except pywintypes.error as exc:
        raise RuntimeError(f"Error opening printer '{printer_name}' to get queue") from exc

    try:
        raw_jobs = win32print.EnumJobs(handle, 0, -1, 1)
    finally:
        win32print.ClosePrinter(handle)

    jobs = [{"id": str(job["JobId"]), "owner": job.get("pUserName")} for job in raw_jobs]

    return len(jobs), jobs


def get_print_queue(printer_name):
    if sys.platform == "win32":
        return get_print_queue_windows(printer_name)
    elif sys.platform in ("linux", "darwin"):
        return get_print_queue_linux(printer_name)

    raise OSError(f"System '{sys.platform}' not supported.")


# -------------------------
# Printer details, job states and cancel (CUPS only)
# -------------------------
class PrintJobState(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    ABORTED = "aborted"
    CANCELED = "canceled"


@dataclass
class PrinterDetails:
    status: PrinterStatus
    reasons: list[str] = field(default_factory=list)
    message: str | None = None


@dataclass
class PrintJobInfo:
    id: str
    owner: str | None
    state: PrintJobState


_LPSTAT_JOB_LINE = re.compile(r"^(\S+-\d+)\s+(\S+)\s+\d+\s+\S")
_LPSTAT_ENV = ["env", "LANG=C", "LC_ALL=C"]  # parsing relies on english output
_JOB_ID = re.compile(r"^[\w.@+][\w.@+-]*-\d+$")
_PRINTER_NAME = re.compile(r"^[\w.@+][\w.@+-]*$")


def _checked_name(printer_name: str) -> str:
    # names end up as argv of lpstat/cancel; a leading "-" would be read as an option
    if not _PRINTER_NAME.match(printer_name or ""):
        raise ValueError(f"invalid printer name {printer_name!r}")
    return printer_name


def _run_cups(args: list[str]) -> str:
    return subprocess.check_output(_LPSTAT_ENV + args, text=True, stderr=subprocess.STDOUT, timeout=5)


def parse_printer_details_linux(output: str) -> PrinterDetails:
    """parse `lpstat -l -p <name>`"""
    lines = output.splitlines()
    first = lines[0].lower() if lines else ""
    status = classify_linux(first)

    # the line right below the headline carries the printer message, if there is one
    message = None
    if len(lines) > 1 and lines[1].startswith("\t") and not lines[1].strip().startswith("Form mounted:"):
        message = lines[1].strip() or None

    reasons: list[str] = []
    for line in lines[1:]:
        if line.strip().startswith("Alerts:"):
            reasons = [r for r in line.strip().removeprefix("Alerts:").split() if r != "none"]

    return PrinterDetails(status=status, reasons=reasons, message=message)


def get_printer_details_linux(printer_name: str) -> PrinterDetails:
    try:
        return parse_printer_details_linux(_run_cups(["lpstat", "-l", "-p", _checked_name(printer_name)]))
    except Exception as exc:
        raise RuntimeError(f"Error getting details for printer '{printer_name}'") from exc


def _parse_lpstat_jobs_long(output: str) -> list[tuple[str, str, list[str]]]:
    """returns (id, owner, alerts) for each job of `lpstat -W all -l -o`"""
    jobs: list[tuple[str, str, list[str]]] = []
    for line in output.splitlines():
        match = None if line[:1].isspace() else _LPSTAT_JOB_LINE.match(line)
        if match:
            jobs.append((match.group(1), match.group(2), []))
        elif jobs and line.strip().startswith("Alerts:"):
            jobs[-1][2].extend(a for a in line.strip().removeprefix("Alerts:").split() if a != "none")
    return jobs


def classify_job_state(active: bool, alerts: list[str]) -> PrintJobState:
    if active:
        return PrintJobState.PROCESSING if "job-printing" in alerts else PrintJobState.PENDING

    joined = " ".join(alerts)
    if "cancel" in joined:
        return PrintJobState.CANCELED
    if "abort" in joined:
        return PrintJobState.ABORTED
    if "completed" in joined:
        return PrintJobState.COMPLETED
    # a job canceled while still pending carries no alert at all
    return PrintJobState.CANCELED if not alerts else PrintJobState.ABORTED


def get_print_jobs_linux(printer_name: str) -> list[PrintJobInfo]:
    """all jobs CUPS still remembers for the printer, oldest first"""
    try:
        # active list first: a job finishing in between then reads as still active for one poll, never as failed
        active_raw = _run_cups(["lpstat", "-W", "not-completed", "-o", _checked_name(printer_name)])
        everything = _run_cups(["lpstat", "-W", "all", "-l", "-o", _checked_name(printer_name)])
    except Exception as exc:
        raise RuntimeError(f"Error getting jobs for printer '{printer_name}'") from exc

    active_ids = {m.group(1) for line in active_raw.splitlines() if (m := _LPSTAT_JOB_LINE.match(line))}

    return [
        PrintJobInfo(id=job_id, owner=owner, state=classify_job_state(job_id in active_ids, alerts))
        for job_id, owner, alerts in _parse_lpstat_jobs_long(everything)
    ]


def cancel_print_jobs_linux(job_ids: list[str]) -> int:
    """cancel given jobs, returns how many were actually canceled"""
    canceled = 0
    for job_id in job_ids:
        if not _JOB_ID.match(job_id):
            continue
        result = subprocess.run(_LPSTAT_ENV + ["cancel", job_id], capture_output=True, timeout=5, check=False)
        canceled += result.returncode == 0
    return canceled


def cancel_all_print_jobs_linux(printer_name: str) -> int:
    """cancel every unfinished job on the printer, returns how many were unfinished"""
    unfinished = [j for j in get_print_jobs_linux(printer_name) if j.state in (PrintJobState.PENDING, PrintJobState.PROCESSING)]
    subprocess.run(_LPSTAT_ENV + ["cancel", "-a", _checked_name(printer_name)], capture_output=True, timeout=10, check=True)
    return len(unfinished)


def get_printer_details(printer_name: str) -> PrinterDetails:
    if sys.platform in ("linux", "darwin"):
        return get_printer_details_linux(printer_name)
    status, _ = get_printer_status(printer_name)
    return PrinterDetails(status=status)


def get_print_jobs(printer_name: str) -> list[PrintJobInfo]:
    if sys.platform in ("linux", "darwin"):
        return get_print_jobs_linux(printer_name)
    raise OSError(f"System '{sys.platform}' not supported.")


def cancel_print_jobs(job_ids: list[str]) -> int:
    if sys.platform in ("linux", "darwin"):
        return cancel_print_jobs_linux(job_ids)
    raise OSError(f"System '{sys.platform}' not supported.")


def cancel_all_print_jobs(printer_name: str) -> int:
    if sys.platform in ("linux", "darwin"):
        return cancel_all_print_jobs_linux(printer_name)
    raise OSError(f"System '{sys.platform}' not supported.")


# -------------------------
# State Machine + Polling
# -------------------------
def monitor_printer(printer_name, callback, interval=1.0):
    last_state: PrinterStatus | None = None

    while True:
        new_state, new_state_raw = get_printer_status(printer_name)

        if new_state != last_state:
            event = PrinterStateChange(
                printer=printer_name,
                old=last_state,
                new=new_state,
                raw=f"0x{new_state_raw:08X}",
            )
            callback(event)
            last_state = new_state

        time.sleep(interval)


# -------------------------
# Example usage
# -------------------------
if __name__ == "__main__":
    PRINTER = "PDF"  # or "Brother_MFC_L2720DW_series" or "Canon_SELPHY_CP1300"

    def on_state_change(event: PrinterStateChange):
        print(f"[STATE CHANGE] {event.printer}: {event.old} → {event.new}")
        print("RAW:", event.raw)

    monitor_printer(PRINTER, on_state_change, interval=1.0)
