from datetime import date, time

import pytest

from evaluation.clock import frozen_clock
from servicemate.schemas.actions import ToolStatus
from servicemate.tools.availability import check_availability


@pytest.mark.parametrize(("day", "start", "duration", "reason"), [
    (date(2026, 12, 19), "10:00", 1, "Monday to Friday"),
    (date(2026, 12, 15), "08:30", 1, "09:00-18:00"),
    (date(2026, 12, 15), "17:30", 1, "09:00-18:00"),
    (date(2026, 12, 15), "10:15", 1, "30-minute boundaries"),
    (date(2026, 12, 15), "10:00", 0.25, "30-minute boundaries"),
])
def test_tool_policy_rejects_invalid_slot_before_opening_db(day, start, duration, reason, tmp_path):
    target = tmp_path / "must-stay-absent.db"
    with frozen_clock("2026-12-14", at=time(8, 0)):
        result = check_availability({
            "booking_date": day, "start_time": start,
            "duration_hours": duration, "capacity": 2,
        }, target)
    assert result.status == ToolStatus.INVALID_INPUT
    assert reason in result.data["errors"][0]["message"]
    assert not target.exists()
