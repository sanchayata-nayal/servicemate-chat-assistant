
import sqlite3

from servicemate.schemas.actions import (
    ToolResult,
    ToolStatus
)

from servicemate.tools.confirmation import payload_hash


def verify_approval(
    conn,
    request,
    session,
    tool_name
):

    approval = conn.execute("""
        SELECT *
        FROM approved_actions
        WHERE action_id = ?
    """, (
        str(request.action_id),
    )).fetchone()

    return (
        approval is not None

        and approval["employee_id"]
        == session.employee_id

        and approval["tool_name"]
        == tool_name

        and approval["payload_hash"]
        == payload_hash(request)
    )


def get_action_receipt(
    conn,
    request,
    session,
    tool_name
):

    receipt = conn.execute("""
        SELECT *
        FROM action_receipts
        WHERE action_id = ?
    """, (
        str(request.action_id),
    )).fetchone()

    if receipt is None:

        return None

    if (
        receipt["employee_id"]
        != session.employee_id

        or receipt["tool_name"]
        != tool_name

        or receipt["payload_hash"]
        != payload_hash(request)
    ):

        return ToolResult(
            status=ToolStatus.PERMISSION_DENIED,
            message="Action receipt does not match."
        )

    return ToolResult.model_validate_json(
        receipt["result_json"]
    )


def save_action_receipt(
    conn,
    request,
    session,
    tool_name,
    result
):

    conn.execute("""
        INSERT INTO action_receipts (
            action_id,
            employee_id,
            tool_name,
            payload_hash,
            result_json
        )
        VALUES (?, ?, ?, ?, ?)
    """, (
        str(request.action_id),
        session.employee_id,
        tool_name,
        payload_hash(request),
        result.model_dump_json()
    ))


def is_database_busy(error):

    error_code = getattr(
        error,
        "sqlite_errorcode",
        None
    )

    return (
        error_code is not None

        and (error_code & 0xFF) in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED
        )
    )
