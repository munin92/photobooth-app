"""
AppConfig class providing central config

"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class GroupPrintQueueOverlay(BaseModel):
    """
    Configure the print queue overlay shown on top of the booth's UI.
    """

    model_config = ConfigDict(title="Print Queue Overlay")

    enabled: bool = Field(
        default=False,
        description="Enable the print queue overlay displaying pending print jobs.",
    )

    position: Literal["top-left", "top-right", "bottom-left", "bottom-right"] = Field(
        default="bottom-right",
        description="Corner of the screen the print queue overlay is anchored to.",
    )

    opacity: float = Field(
        default=0.85,
        ge=0.0,
        le=1.0,
        description="Opacity of the overlay, from 0.0 (transparent) to 1.0 (opaque).",
    )

    poll_interval_ms: int = Field(
        default=2000,
        ge=500,
        le=30000,
        description="Interval in milliseconds to poll the print queue for updates.",
    )

    show_printer_status: bool = Field(
        default=True,
        description="Show the printer status (e.g. idle, printing, error) in the overlay.",
    )
