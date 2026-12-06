"""The booking rules shared by the assistant, tools and synthetic fixture."""
from datetime import time, timedelta

OFFICE_OPEN = "09:00"
OFFICE_CLOSE = "18:00"
SLOT_MINUTES = 30
HOURS = f"{OFFICE_OPEN}-{OFFICE_CLOSE}"
POLICY = (
    f"Tower B room bookings run Monday to Friday, {HOURS} IST, in {SLOT_MINUTES}-minute blocks. "
    "You can cancel only your own bookings."
)


def slot_problem(day, start, end):
    """Check calendar and slot boundaries. The write tool also checks availability."""
    if day.weekday() >= 5:
        return "Rooms can be booked Monday to Friday."
    lower = time.fromisoformat(OFFICE_OPEN)
    upper = time.fromisoformat(OFFICE_CLOSE)
    if not lower <= start < end <= upper:
        return f"Meeting must be within {HOURS} IST and end after it starts."
    if start.minute % SLOT_MINUTES or end.minute % SLOT_MINUTES:
        return f"Start and end must be on {SLOT_MINUTES}-minute boundaries."
    return None


def next_booking_day(day):
    result = day + timedelta(days=1)
    while result.weekday() >= 5:
        result += timedelta(days=1)
    return result
