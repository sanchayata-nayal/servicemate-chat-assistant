
import sqlite3

from uuid import uuid4
from datetime import datetime, timezone

from pydantic import ValidationError

from servicemate.schemas.actions import (
    MaintenanceInput,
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


def raise_maintenance_ticket(
    request,
    session: SessionContext,
    db_path=None
):

    # Step 1: Validate request
    try:

        if isinstance(request, MaintenanceInput):

            request = request.model_dump()

        request = MaintenanceInput.model_validate(
            request
        )

    except ValidationError:

        return ToolResult(
            status=ToolStatus.INVALID_INPUT,
            message="Invalid maintenance request."
        )

    # Step 2: Verify trusted session
    if not isinstance(session, SessionContext):

        return ToolResult(
            status=ToolStatus.PERMISSION_DENIED,
            message="Trusted employee session required."
        )

    tool_name = "raise_maintenance_ticket"

    conn = None

    try:

        conn = get_connection(db_path)

        # Step 3: Begin transaction
        conn.execute("BEGIN IMMEDIATE")

        # Step 4: Verify confirmation
        if not verify_approval(
            conn, request, session, tool_name
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.PERMISSION_DENIED,
                message="Maintenance request is not approved."
            )

        # Step 5: Check existing receipt
        receipt = get_action_receipt(
            conn, request, session, tool_name
        )

        if receipt is not None:

            conn.commit()

            return receipt

        # Step 6: Validate room
        room = conn.execute("""
            SELECT room_id, room_name
            FROM rooms
            WHERE room_name = ? COLLATE NOCASE
        """, (
            request.room_name,
        )).fetchone()

        if room is None:

            conn.rollback()

            return ToolResult(
                status=ToolStatus.INVALID_INPUT,
                message="Requested room does not exist."
            )

        # Reuse an identical unresolved report from this employee. Check and
        # insert under the same write transaction to cover concurrent approvals.
        issue_key = " ".join(request.issue.casefold().split())
        candidates = conn.execute("""
            SELECT ticket_id, issue, status, created_at
            FROM maintenance_tickets
            WHERE employee_id = ? AND room_id = ? AND status IN ('OPEN', 'IN_PROGRESS')
            ORDER BY created_at, ticket_id
        """, (session.employee_id, room["room_id"]))
        ticket = next((row for row in candidates if " ".join(row["issue"].casefold().split()) == issue_key), None)
        already_reported = ticket is not None
        if ticket is None:
            ticket = {
                "ticket_id": "MT-" + uuid4().hex,
                "issue": request.issue,
                "status": "OPEN",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            conn.execute("""
                INSERT INTO maintenance_tickets (ticket_id, employee_id, room_id, issue, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (ticket["ticket_id"], session.employee_id, room["room_id"], ticket["issue"],
                  ticket["status"], ticket["created_at"]))
            message = "Maintenance ticket created."
        else:
            message = "You already have an unresolved ticket for this issue."

        result = ToolResult(
            status=ToolStatus.SUCCESS,
            message=message,
            data={
                "action_id": str(request.action_id),
                "ticket_id": ticket["ticket_id"],
                "employee_id": session.employee_id,
                "room_name": room["room_name"],
                "issue": ticket["issue"],
                "ticket_status": ticket["status"],
                "already_reported": already_reported,
                "created_at": ticket["created_at"],
            }
        )

        # Step 10: Save action receipt
        save_action_receipt(
            conn,
            request,
            session,
            tool_name,
            result
        )

        # Step 11: Commit both records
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
