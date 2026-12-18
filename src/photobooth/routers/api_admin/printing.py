import logging

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from ...appconfig import appconfig
from ...utils.printer import cancel_all_print_jobs
from ..api.printing import reset_queue_status_cache

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/print", tags=["admin", "print"])


class PrintCancelAllResult(BaseModel):
    canceled: int


@router.post("/cancel-all")
def api_admin_print_cancel_all() -> PrintCancelAllResult:
    """cancel all unfinished print jobs on every configured printer"""
    printer_names = {a.processing.printer_name for a in appconfig.share.actions if a.processing.printer_name}

    canceled = 0
    reset_queue_status_cache()
    try:
        for name in sorted(printer_names):
            canceled += cancel_all_print_jobs(name)
    except Exception as exc:
        logger.warning(f"could not cancel print jobs, error: {exc}")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "print system not available") from exc

    return PrintCancelAllResult(canceled=canceled)
