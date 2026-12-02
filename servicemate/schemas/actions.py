
from datetime import date, time, datetime, timedelta
from enum import Enum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    field_validator,
    model_validator
)


# ==========================================
# STANDARD TOOL RESULT STATUSES
# ==========================================

class ToolStatus(str, Enum):

    SUCCESS = "SUCCESS"
    CONFLICT = "CONFLICT"
    INVALID_INPUT = "INVALID_INPUT"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    TEMPORARY_FAILURE = "TEMPORARY_FAILURE"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    UNCERTAIN = "UNCERTAIN"


# ==========================================
# COMMON INPUT CONFIGURATION
# ==========================================

class StrictInput(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        frozen=True
    )


# ==========================================
# TRUSTED EMPLOYEE SESSION
# ==========================================

class SessionContext(StrictInput):

    employee_id: str = Field(min_length=1)


# ==========================================
# VA02 - ROOM AVAILABILITY INPUT
# ==========================================

class AvailabilityInput(StrictInput):

    room_name: str | None = Field(
        default=None,
        min_length=1
    )

    booking_date: date

    start_time: time

    duration_hours: float = Field(
        gt=0,
        le=4
    )

    capacity: int = Field(
        ge=1,
        le=50
    )

    equipment: tuple[str, ...] = Field(
        default_factory=tuple
    )

    @field_validator("booking_date")
    @classmethod
    def validate_date(cls, value):

        today = datetime.now(
            ZoneInfo("Asia/Kolkata")
        ).date()

        if value < today:
            raise ValueError(
                "Booking date cannot be in the past."
            )

        return value

    @field_validator("equipment")
    @classmethod
    def validate_equipment(cls, values):

        cleaned = tuple(
            item.strip().casefold()
            for item in values
        )

        if any(not item for item in cleaned):
            raise ValueError(
                "Equipment names cannot be empty."
            )

        return tuple(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def validate_booking_slot(self):

        if (
            self.start_time.tzinfo is not None
            or self.start_time.second != 0
            or self.start_time.microsecond != 0
        ):
            raise ValueError(
                "Use local time in HH:MM format."
            )

        minutes = self.duration_hours * 60

        if abs(minutes - round(minutes)) > 1e-8:
            raise ValueError(
                "Duration must represent whole minutes."
            )

        start = datetime.combine(
            self.booking_date,
            self.start_time
        )

        end = start + timedelta(
            minutes=round(minutes)
        )

        opening = datetime.combine(
            self.booking_date,
            time(8, 0)
        )

        closing = datetime.combine(
            self.booking_date,
            time(20, 0)
        )

        if start < opening or end > closing:
            raise ValueError(
                "Meeting must be within 08:00-20:00."
            )

        now = datetime.now(
            ZoneInfo("Asia/Kolkata")
        ).replace(tzinfo=None)

        if start < now:
            raise ValueError(
                "Meeting start time cannot be in the past."
            )

        return self

    @property
    def end_time(self):

        start = datetime.combine(
            self.booking_date,
            self.start_time
        )

        end = start + timedelta(
            minutes=round(self.duration_hours * 60)
        )

        return end.time()


# ==========================================
# VA03 - ROOM BOOKING INPUT
# ==========================================

class BookingInput(AvailabilityInput):

    room_name: str = Field(min_length=1)

    action_id: UUID


# ==========================================
# VA04 - CANCELLATION INPUT
# ==========================================

class CancellationInput(StrictInput):

    booking_id: str = Field(min_length=1)

    action_id: UUID


# ==========================================
# VA04 - MAINTENANCE TICKET INPUT
# ==========================================

class MaintenanceInput(StrictInput):

    room_name: str = Field(min_length=1)

    issue: str = Field(
        min_length=5,
        max_length=500
    )

    action_id: UUID


# ==========================================
# TRUSTED APPROVAL CONTRACT
# ==========================================

class ApprovedAction(StrictInput):

    action_id: UUID

    employee_id: str = Field(min_length=1)

    tool_name: str = Field(min_length=1)

    payload_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$"
    )


# ==========================================
# STANDARD TOOL OUTPUT
# ==========================================

class ToolResult(BaseModel):

    status: ToolStatus

    message: str

    data: dict[str, Any] = Field(
        default_factory=dict
    )
