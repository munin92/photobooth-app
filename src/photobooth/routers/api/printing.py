import asyncio
import logging
import time
import uuid

from fastapi import APIRouter, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from ...appconfig import appconfig
from ...utils.printer import (
    PrinterDetails,
    PrinterStatus,
    PrintJobInfo,
    PrintJobState,
    cancel_print_jobs,
    get_print_jobs,
    get_printer_details,
)
from ...utils.printjob_tracker import print_job_tracker

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/print", tags=["print"])

MAX_FINISHED_JOBS_LISTED = 30
# every open booth screen polls; one lpstat round serves all of them, and a hanging CUPS is asked less often
CACHE_SECONDS = 1.5
CACHE_SECONDS_UNREACHABLE = 5.0
_UNFINISHED = (PrintJobState.PENDING, PrintJobState.PROCESSING)


class PrinterInfo(BaseModel):
    name: str
    status: PrinterStatus
    reasons: list[str] = []
    message: str | None = None


class PrintJob(BaseModel):
    id: str
    state: PrintJobState
    mediaitem_id: str | None = None


class MediaPrintStats(BaseModel):
    queued: int = 0
    printing: bool = False
    completed: int = 0
    failed: int = 0
    canceled: int = 0


class PrintQueueStatus(BaseModel):
    printer: PrinterInfo
    reachable: bool = True
    queue_depth: int
    jobs: list[PrintJob]
    media: dict[str, MediaPrintStats]
    timestamp: float


class PrintCancelResult(BaseModel):
    canceled: int


def _configured_printer_name() -> str:
    for action in appconfig.share.actions:
        if action.processing.printer_name:
            return action.processing.printer_name
    return ""


def _media_stats(name: str, jobs: list[PrintJobInfo]) -> dict[str, MediaPrintStats]:
    states = {job.id: job.state for job in jobs}
    media: dict[str, MediaPrintStats] = {}

    for record in print_job_tracker.records():
        if record.printer_name != name:
            continue

        stats = media.setdefault(record.mediaitem_id, MediaPrintStats())
        # CUPS forgets old jobs; a tracked job it no longer lists is long finished.
        state = states.get(record.job_id, PrintJobState.COMPLETED)
        if state is PrintJobState.PENDING:
            stats.queued += 1
        elif state is PrintJobState.PROCESSING:
            stats.printing = True
        elif state is PrintJobState.COMPLETED:
            stats.completed += 1
        elif state is PrintJobState.ABORTED:
            stats.failed += 1
        elif state is PrintJobState.CANCELED:
            stats.canceled += 1

    return media


_cache_lock = asyncio.Lock()
_cache: tuple[float, PrintQueueStatus] | None = None


def reset_queue_status_cache():
    global _cache
    _cache = None


@router.get("/queue-status")
async def api_print_queue_status() -> PrintQueueStatus:
    global _cache
    async with _cache_lock:
        if _cache is not None:
            age = time.monotonic() - _cache[0]
            if age < (CACHE_SECONDS if _cache[1].reachable else CACHE_SECONDS_UNREACHABLE):
                return _cache[1]
        result = await run_in_threadpool(_build_queue_status)
        _cache = (time.monotonic(), result)
        return result


def _build_queue_status() -> PrintQueueStatus:
    name = _configured_printer_name()

    if not name:
        return PrintQueueStatus(
            printer=PrinterInfo(name="", status=PrinterStatus.UNKNOWN),
            queue_depth=0,
            jobs=[],
            media={},
            timestamp=time.time(),
        )

    reachable = True
    details = PrinterDetails(status=PrinterStatus.UNKNOWN)
    try:
        details = get_printer_details(name)
    except Exception as exc:
        reachable = False
        logger.warning(f"could not get printer details for '{name}', error: {exc}")

    job_infos: list[PrintJobInfo] = []
    media: dict[str, MediaPrintStats] = {}
    try:
        job_infos = get_print_jobs(name)
        media = _media_stats(name, job_infos)
    except Exception as exc:
        reachable = False
        logger.warning(f"could not get print jobs for '{name}', error: {exc}")

    tracked = {r.job_id: r.mediaitem_id for r in print_job_tracker.records()} if job_infos else {}
    unfinished = [j for j in job_infos if j.state in _UNFINISHED]
    finished = [j for j in job_infos if j.state not in _UNFINISHED][-MAX_FINISHED_JOBS_LISTED:]

    return PrintQueueStatus(
        printer=PrinterInfo(name=name, status=details.status, reasons=details.reasons, message=details.message),
        reachable=reachable,
        queue_depth=len(unfinished),
        jobs=[PrintJob(id=j.id, state=j.state, mediaitem_id=tracked.get(j.id)) for j in finished + unfinished],
        media=media,
        timestamp=time.time(),
    )


@router.post("/media/{mediaitem_id}/cancel")
def api_print_cancel_media(mediaitem_id: uuid.UUID) -> PrintCancelResult:
    """cancel the waiting print jobs of one mediaitem"""
    item_id = str(mediaitem_id)
    records = [r for r in print_job_tracker.records() if r.mediaitem_id == item_id]
    reset_queue_status_cache()
    if not records:
        return PrintCancelResult(canceled=0)

    try:
        # a processing job is already in the printer, which prints it anyway; canceling would only falsify its state
        waiting_ids: set[str] = set()
        for name in {r.printer_name for r in records}:
            waiting_ids |= {j.id for j in get_print_jobs(name) if j.state is PrintJobState.PENDING}

        return PrintCancelResult(canceled=cancel_print_jobs([r.job_id for r in records if r.job_id in waiting_ids]))
    except Exception as exc:
        logger.warning(f"could not cancel print jobs of {item_id}, error: {exc}")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "print system not available") from exc
