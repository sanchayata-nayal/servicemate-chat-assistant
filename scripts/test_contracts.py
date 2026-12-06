
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    AvailabilityInput,
    ToolResult,
    ToolStatus
)


# Calculate tomorrow's date automatically
tomorrow = next_booking_day(datetime.now(
    ZoneInfo("Asia/Kolkata")
).date())


# TEST 1: Valid room request
def test_valid_request():

    print("\nTEST 1: Valid room request")

    request = AvailabilityInput(
        booking_date=tomorrow,
        start_time="11:00",
        duration_hours=2,
        capacity=8,
        equipment=["Projector", "VC"]
    )

    assert request.capacity == 8
    assert request.end_time.strftime("%H:%M") == "13:00"

    print(request.model_dump_json(indent=2))
    print("Calculated end time:", request.end_time)
    print("RESULT: PASSED")


# TEST 2: Invalid capacity
def test_invalid_capacity():

    print("\nTEST 2: Invalid capacity")

    try:

        AvailabilityInput(
            booking_date=tomorrow,
            start_time="11:00",
            duration_hours=2,
            capacity=-5
        )

    except ValidationError as error:

        print(error)
        print("RESULT: PASSED")

    else:

        raise AssertionError(
            "Negative capacity was incorrectly accepted."
        )


# TEST 3: Invalid office hours
def test_invalid_office_hours():

    print("\nTEST 3: Invalid office hours")

    try:

        AvailabilityInput(
            booking_date=tomorrow,
            start_time="19:00",
            duration_hours=2,
            capacity=8
        )

    except ValidationError as error:

        print(error)
        print("RESULT: PASSED")

    else:

        raise AssertionError(
            "Invalid office hours were accepted."
        )


# TEST 4: Structured tool result
def test_tool_result():

    print("\nTEST 4: Structured tool result")

    result = ToolResult(
        status=ToolStatus.SUCCESS,
        message="Room availability checked.",
        data={"room_name": "Kaveri"}
    )

    assert result.status == ToolStatus.SUCCESS

    print(result.model_dump_json(indent=2))
    print("RESULT: PASSED")


# Execute all four tests
if __name__ == "__main__":

    print("=" * 50)
    print("SERVICEMATE - GROUP 111")
    print("VA01 - PYDANTIC CONTRACT VALIDATION")
    print("=" * 50)

    test_valid_request()
    test_invalid_capacity()
    test_invalid_office_hours()
    test_tool_result()

    print("\n" + "=" * 50)
    print("ALL 4 CONTRACT TESTS PASSED")
    print("=" * 50)
