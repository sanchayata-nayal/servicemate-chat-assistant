"""Typed, untrusted model output. Write authorisation is application state."""
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Intent = Literal[
    "policy", "check_availability", "book_room", "list_bookings", "cancel_booking",
    "raise_maintenance_ticket", "out_of_scope", "details", "unknown",
]

RoomName = Annotated[str, Field(min_length=1, max_length=80)]
LocalTime = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    intent: Intent
    room_name: RoomName | None = None
    alternate_room: RoomName | None = None
    booking_date: str | None = None
    start_time: LocalTime | None = None
    duration_hours: float | None = Field(default=None, gt=0, le=4)
    capacity: int | None = Field(default=None, ge=1, le=50)
    equipment: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(default=None, max_length=8)
    booking_id: str | None = Field(default=None, pattern=r"^BK-[0-9A-Za-z]+$", max_length=64)
    issue: str | None = Field(default=None, min_length=1, max_length=500)
    flexible_room: bool = False

    @field_validator("booking_date")
    @classmethod
    def validate_date(cls, value):
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("Use an ISO calendar date.")
        return value

    def missing_slots(self):
        required = {
            "book_room": ("booking_date", "start_time", "capacity"),
            "check_availability": ("booking_date", "start_time"),
            "cancel_booking": ("booking_id",) if not self.room_name else (),
            "raise_maintenance_ticket": ("room_name", "issue"),
        }
        return [field for field in required.get(self.intent, ()) if getattr(self, field) is None]


class ExtractedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    requests: list[Request] = Field(min_length=1, max_length=4)
