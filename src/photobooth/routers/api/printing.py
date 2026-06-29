import logging
import time

from fastapi import APIRouter
from pydantic import BaseModel

from ...appconfig import appconfig
from ...utils.printer import PrinterStatus, get_print_queue, get_printer_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/print", tags=["print"])


class PrintJob(BaseModel):
    id: str
    owner: str | None = None


class PrintQueueStatus(BaseModel):
    printer_name: str
    queue_depth: int
    printer_status: PrinterStatus
    jobs: list[PrintJob]
    timestamp: float


@router.get("/queue-status")
def api_print_queue_status(printer_name: str | None = None) -> PrintQueueStatus:
    name = printer_name or ""

    if not name:
        for action in appconfig.share.actions:
            if action.processing.printer_name:
                name = action.processing.printer_name
                break

    if not name:
        return PrintQueueStatus(
            printer_name="",
            queue_depth=0,
            printer_status=PrinterStatus.UNKNOWN,
            jobs=[],
            timestamp=time.time(),
        )

    printer_status = PrinterStatus.UNKNOWN
    try:
        printer_status, _ = get_printer_status(name)
    except Exception as exc:
        logger.warning(f"could not get printer status for '{name}', error: {exc}")

    queue_depth = 0
    jobs: list[dict] = []
    try:
        queue_depth, jobs = get_print_queue(name)
    except Exception as exc:
        logger.warning(f"could not get print queue for '{name}', error: {exc}")

    return PrintQueueStatus(
        printer_name=name,
        queue_depth=queue_depth,
        printer_status=printer_status,
        jobs=[PrintJob(**j) for j in jobs],
        timestamp=time.time(),
    )
