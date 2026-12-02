
import sqlite3

from pydantic import ValidationError

from servicemate.schemas.actions import (
    CancellationInput,
    SessionContext,
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import get_connection

from servicemate.tools.receipts import (
    verify_approval,
    get_action_receipt,
    save_action_receipt,
    is_database_busy
)


def cancel_booking(
    request,
    session: SessionContext,
    db_path=None
):

    # Step 1: Validate input
    try:

        if isinstance(request, CancellationInput):

            request = request.model_dump()

        request = CancellationInput.model_validate(
            request
        )

    except ValidationError:

        return ToolResult(
            status=ToolStatus.INVALID_INPUT,
            message="Invalid cancellation request."
        )

    # Step 2: Validate trusted session
    if not isinstance(session, SessionContext):

        return ToolResult(
            status=ToolStatus.PERMISSION_DENIED,
            message="Trusted employee session required."
        )

    tool_name = "cancel_booking"

    conn = None

    try:

        conn = get_connection(db_path)

        # Step 3: Begin write transaction
        conn.execute("BEGIN IMMEDIATE")

        # Step 4: Verify exact user approval
        if not verify_approval(
            conn, request, session, tool_name
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.PERMISSION_DENIED,
                message="Cancellation is not approved."
            )

        # Step 5: Handle replay
        receipt = get_action_receipt(
            conn, request, session, tool_name
        )

        if receipt is not None:

            conn.commit()

            return receipt

        # Step 6: Find booking
        booking = conn.execute("""
            SELECT b.*, r.room_name
            FROM bookings b
            JOIN rooms r
              ON b.room_id = r.room_id
            WHERE b.booking_id = ?
        """, (
            request.booking_id,
        )).fetchone()

        if booking is None:

            conn.rollback()

            return ToolResult(
                status=ToolStatus.INVALID_INPUT,
                message="Booking does not exist."
            )

        # Step 7: Check ownership
        if (
            booking["employee_id"]
            != session.employee_id
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.PERMISSION_DENIED,
                message="You do not own this booking."
            )

        # Step 8: Check current booking status
        if booking["status"] != "CONFIRMED":

            conn.rollback()

            return ToolResult(
                status=ToolStatus.CONFLICT,
                message="Booking is no longer active."
            )

        # Step 9: Soft cancellation
        cursor = conn.execute("""
            UPDATE bookings
            SET status = 'CANCELLED'

            WHERE booking_id = ?
              AND employee_id = ?
              AND status = 'CONFIRMED'
        """, (
            request.booking_id,
            session.employee_id
        ))

        if cursor.rowcount != 1:

            conn.rollback()

            return ToolResult(
                status=ToolStatus.CONFLICT,
                message="Booking could not be cancelled."
            )

        # Step 10: Prepare result
        result = ToolResult(
            status=ToolStatus.SUCCESS,
            message="Booking cancelled successfully.",
            data={
                "action_id": str(request.action_id),
                "booking_id": request.booking_id,
                "employee_id": session.employee_id,
                "room_name": booking["room_name"],
                "booking_date": booking["booking_date"],
                "start_time": booking["start_time"],
                "end_time": booking["end_time"],
                "booking_status": "CANCELLED"
            }
        )

        # Step 11: Save receipt
        save_action_receipt(
            conn,
            request,
            session,
            tool_name,
            result
        )

        # Step 12: Commit cancellation and receipt
        conn.commit()

        return result

    except sqlite3.OperationalError as error:

        if conn is not None:

            conn.rollback()

        if is_database_busy(error):

            return ToolResult(
                status=ToolStatus.TEMPORARY_FAILURE,
                message="Database is temporarily busy."
            )

        raise

    except Exception:

        if conn is not None:

            conn.rollback()

        raise

    finally:

        if conn is not None:

            conn.close()
