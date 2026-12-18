import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import DATABASE_PATH

logger = logging.getLogger(__name__)

MAX_RECORDS = 500
_CUPS_REQUEST_ID = re.compile(r"request id is (\S+)")


@dataclass
class PrintJobRecord:
    job_id: str
    mediaitem_id: str
    printer_name: str
    created_at: float


def parse_job_id(stdout: str) -> str | None:
    """extract the CUPS job id from `lp` output, None for custom commands that print nothing alike"""
    match = _CUPS_REQUEST_ID.search(stdout)
    return match.group(1) if match else None


class PrintJobTracker:
    """remembers which CUPS job printed which mediaitem; persisted so it survives app restarts."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()

    def _load(self) -> list[PrintJobRecord]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return [PrintJobRecord(**item) for item in raw]
        except FileNotFoundError:
            return []
        except Exception as exc:
            logger.warning(f"print job tracker file {self._path} unreadable, starting empty: {exc}")
            return []

    def _save(self, records: list[PrintJobRecord]):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        tmp_path.write_text(json.dumps([asdict(r) for r in records]), encoding="utf-8")
        os.replace(tmp_path, self._path)

    def record(self, job_id: str, mediaitem_id: str, printer_name: str):
        with self._lock:
            records = self._load()
            records.append(PrintJobRecord(job_id, mediaitem_id, printer_name, time.time()))
            self._save(records[-MAX_RECORDS:])

    def records(self) -> list[PrintJobRecord]:
        with self._lock:
            return self._load()


print_job_tracker = PrintJobTracker(Path(DATABASE_PATH, "print_jobs.json"))
