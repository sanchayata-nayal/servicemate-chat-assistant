
import sqlite3
import hmac

from typing import Callable
from datetime import datetime, timezone

from pydantic import ValidationError

from servicemate.schemas.actions import (
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import (
    get_connection
)

from servicemate.tools.reliability import (
    ReliabilityController
)


# Change these constants only if your existing
# action_receipts table uses different names.

RECEIPT_RESULT_COLUMN = "result_json"

BOOKING_TOOL_NAME = "book_room"


# ==========================================
# VA06 - LOST RESPONSE SIMULATION
# ==========================================

class LostResponseAfterCommit(Exception):
    pass


def simulate_lost_response(operation):

    result = operation()

    if result.status == ToolStatus.SUCCESS:

        # Simulate losing the response AFTER
        # the successful backend operation.
        raise LostResponseAfterCommit(
            "Backend committed, but response was lost."
        )

    return result


# ==========================================
# VA06 - UNCERTAIN RESULT
# ==========================================

def uncertain_result(action_id, reason):

    return ToolResult(
        status=ToolStatus.UNCERTAIN,
        message=(
            "Unable to verify the booking outcome. "
            "Do not submit a replacement booking "
            "until the original action is checked."
        ),
        data={
            "action_id": str(action_id),
            "reason": reason,
            "verified": False,
            "reconciled": False
        }
    )


# ==========================================
# VA06 - RECEIPT RECONCILIATION
# ==========================================

def reconcile_booking(
    request,
    session,
    approved_payload_hash,
    db_path=None
):

    action_id = str(request.action_id)

    conn = None

    try:

        conn = get_connection(db_path)

        # Enforce read-only behaviour on this connection.
        conn.execute("PRAGMA query_only = ON")

        # Read receipt and booking from one snapshot.
        conn.execute("BEGIN")

        receipt = conn.execute(
            """
            SELECT *
            FROM action_receipts
            WHERE action_id = ?
            """,
            (action_id,)
        ).fetchone()

        # No receipt does not prove that
        # a booking definitely failed.
        if receipt is None:

            return uncertain_result(
                action_id,
                "ACTION_RECEIPT_NOT_FOUND"
            )

        receipt = dict(receipt)

        # Verify employee identity.
        if receipt["employee_id"] != session.employee_id:

            return ToolResult(
                status=ToolStatus.PERMISSION_DENIED,
                message=(
                    "You are not authorized to "
                    "reconcile this action."
                )
            )

        # Verify operation type.
        if receipt["tool_name"] != BOOKING_TOOL_NAME:

            return ToolResult(
                status=ToolStatus.INVALID_INPUT,
                message="Action belongs to another tool."
            )

        # Verify the exact approved payload.
        if not hmac.compare_digest(
            str(receipt["payload_hash"]),
            str(approved_payload_hash)
        ):

            return ToolResult(
                status=ToolStatus.INVALID_INPUT,
                message=(
                    "Action does not match "
                    "the approved request."
                )
            )

        # Recover the original ToolResult.
        try:

            saved_result = ToolResult.model_validate_json(
                receipt[RECEIPT_RESULT_COLUMN]
            )

        except (
            ValidationError,
            TypeError,
            ValueError
        ):

            return uncertain_result(
                action_id,
                "INVALID_RECEIPT_RESULT"
            )

        if saved_result.status != ToolStatus.SUCCESS:

            return uncertain_result(
                action_id,
                "RECEIPT_NOT_SUCCESSFUL"
            )

        booking_id = saved_result.data.get(
            "booking_id"
        )

        if not booking_id:

            return uncertain_result(
                action_id,
                "BOOKING_ID_MISSING"
            )

        # Verify the actual committed booking.
        booking = conn.execute(
            """
            SELECT
                b.*,
                r.room_name
            FROM bookings b
            JOIN rooms r
                ON b.room_id = r.room_id
            WHERE b.booking_id = ?
            """,
            (booking_id,)
        ).fetchone()

        if booking is None:

            return uncertain_result(
                action_id,
                "BOOKING_ROW_NOT_FOUND"
            )

        booking = dict(booking)

        # Check the booking owner.
        if booking["employee_id"] != session.employee_id:

            return uncertain_result(
                action_id,
                "BOOKING_OWNER_MISMATCH"
            )

        # Verify the room and time against
        # the original approved request.
        expected_date = request.booking_date.isoformat()

        expected_start = request.start_time.strftime(
            "%H:%M"
        )

        expected_end = request.end_time.strftime(
            "%H:%M"
        )

        actual_start = str(
            booking["start_time"]
        )

        actual_end = str(
            booking["end_time"]
        )

        if (
            booking["room_name"].casefold()
            != request.room_name.casefold()

            or booking["booking_date"]
            != expected_date

            or actual_start
            not in (expected_start, expected_start + ":00")

            or actual_end
            not in (expected_end, expected_end + ":00")
        ):

            return uncertain_result(
                action_id,
                "BOOKING_DETAILS_MISMATCH"
            )

        # The original operation may have succeeded
        # but the booking could have been cancelled later.
        current_status = booking["status"]

        if current_status not in (
            "CONFIRMED",
            "CANCELLED"
        ):

            return uncertain_result(
                action_id,
                "UNRECOGNIZED_BOOKING_STATUS"
            )

        message = (
            "Original booking successfully verified "
            "using its action receipt."
        )

        if current_status == "CANCELLED":

            message = (
                "The original booking succeeded, "
                "but it has since been cancelled."
            )

        # Return verified evidence without writing
        # another booking or another action receipt.
        return ToolResult(
            status=ToolStatus.SUCCESS,
            message=message,
            data={
                **saved_result.data,

                "action_id": action_id,

                "booking_id": booking_id,

                "verified": True,

                "reconciled": True,

                "current_booking_status":
                    current_status
            }
        )

    except sqlite3.OperationalError:

        return uncertain_result(
            action_id,
            "DATABASE_UNAVAILABLE"
        )

    except KeyError:

        return uncertain_result(
            action_id,
            "RECEIPT_OR_BOOKING_SCHEMA_MISMATCH"
        )

    finally:

        if conn is not None:

            conn.close()


# ==========================================
# VA06 - CONFLICT HANDLING
# ==========================================

def handle_booking_conflict(result, action_id):

    if result.status != ToolStatus.CONFLICT:

        return result

    return ToolResult(
        status=ToolStatus.CONFLICT,
        message=(
            "The selected room is no longer available. "
            "A fresh room proposal and confirmation "
            "are required."
        ),
        data={
            **result.data,

            "action_id": str(action_id),

            "requires_fresh_proposal": True,

            "requires_confirmation": True,

            "retry_same_booking": False,

            "next_action": "CHECK_AVAILABILITY"
        }
    )


# ==========================================
# VA06 - RECOVERY CONTROLLER
# ==========================================

class RecoveryController:

    def __init__(
        self,
        reliability_controller=None,
        reconciler=reconcile_booking
    ):

        self.reliability = (
            reliability_controller
            if reliability_controller is not None
            else ReliabilityController()
        )

        self.reconciler = reconciler

        self.trace = []

    def log_event(
        self,
        event,
        action_id,
        status=None
    ):

        self.trace.append({
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "workflow_id":
                self.reliability.state.workflow_id,

            "action_id": str(action_id),

            "event": event,

            "status":
                status.value
                if status is not None
                else None
        })

    def execute_booking(
        self,
        request,
        session,
        approved_payload_hash,
        operation: Callable[[], ToolResult],
        db_path=None,
        *,
        lose_response_after_commit=False
    ):

        action_id = request.action_id

        self.log_event(
            "BOOKING_REQUESTED",
            action_id
        )

        def protected_operation():

            if lose_response_after_commit:

                try:

                    return simulate_lost_response(
                        operation
                    )

                except LostResponseAfterCommit:

                    self.log_event(
                        "RESPONSE_LOST_AFTER_COMMIT",
                        action_id,
                        ToolStatus.UNCERTAIN
                    )

                    # Do not let VA05 blindly retry
                    # an ambiguous write outcome.
                    return uncertain_result(
                        action_id,
                        "RESPONSE_LOST_AFTER_COMMIT"
                    )

            return operation()

        result = self.reliability.execute(
            BOOKING_TOOL_NAME,
            protected_operation,
            action_id=action_id
        )

        # Ordinary successful booking.
        if result.status == ToolStatus.SUCCESS:

            self.log_event(
                "BOOKING_SUCCESS",
                action_id,
                result.status
            )

            return result

        # Slot changed after the proposal.
        if result.status == ToolStatus.CONFLICT:

            self.log_event(
                "BOOKING_CONFLICT",
                action_id,
                result.status
            )

            return handle_booking_conflict(
                result,
                action_id
            )

        # Unknown write outcome:
        # reconcile without executing another write.
        if result.status == ToolStatus.UNCERTAIN:

            self.log_event(
                "RECONCILIATION_STARTED",
                action_id,
                result.status
            )

            recovered = self.reconciler(
                request,
                session,
                approved_payload_hash,
                db_path
            )
            if recovered.status == ToolStatus.SUCCESS:

                self.reliability.state.failure_counts[
                BOOKING_TOOL_NAME
                ] = 0
            event = (
                "RECONCILIATION_SUCCESS"
                if recovered.status == ToolStatus.SUCCESS
                else "RECONCILIATION_NOT_VERIFIED"
            )

            self.log_event(
                event,
                action_id,
                recovered.status
            )

            return recovered

        # Other statuses are passed back unchanged.
        self.log_event(
            "BOOKING_STOPPED",
            action_id,
            result.status
        )

        return result
