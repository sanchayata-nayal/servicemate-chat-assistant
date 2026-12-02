
import hashlib
import json

from datetime import datetime, timezone

from servicemate.schemas.actions import (
    BookingInput,
    CancellationInput,
    MaintenanceInput,
    SessionContext,
    ApprovedAction
)

from servicemate.tools.database import get_connection


# Map each request model to its allowed tool
TOOL_NAMES = {
    BookingInput: "book_room",
    CancellationInput: "cancel_booking",
    MaintenanceInput: "raise_maintenance_ticket"
}


def payload_hash(request):

    payload = request.model_dump(mode="json")

    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False
    )

    return hashlib.sha256(
        canonical.encode("utf-8")
    ).hexdigest()


def record_confirmed_action(
    request,
    session: SessionContext,
    db_path=None
):

    """
    Trusted application function.

    Call only after the user explicitly approves
    the exact stored proposal.

    Never expose this function as an LLM tool.
    """

    if not isinstance(session, SessionContext):

        raise PermissionError(
            "Trusted employee session required."
        )

    tool_name = TOOL_NAMES.get(type(request))

    if tool_name is None:

        raise ValueError(
            "Unsupported action type."
        )

    # Revalidate the typed request
    request = type(request).model_validate(
        request.model_dump()
    )

    approval = ApprovedAction(
        action_id=request.action_id,
        employee_id=session.employee_id,
        tool_name=tool_name,
        payload_hash=payload_hash(request)
    )

    conn = get_connection(db_path)

    try:

        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute("""
            SELECT *
            FROM approved_actions
            WHERE action_id = ?
        """, (
            str(approval.action_id),
        )).fetchone()

        if existing is not None:

            if (
                existing["employee_id"]
                != approval.employee_id

                or existing["tool_name"]
                != approval.tool_name

                or existing["payload_hash"]
                != approval.payload_hash
            ):

                raise PermissionError(
                    "Action ID belongs to another proposal."
                )

            conn.commit()

            return approval

        conn.execute("""
            INSERT INTO approved_actions (
                action_id,
                employee_id,
                tool_name,
                payload_hash,
                approved_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            str(approval.action_id),
            approval.employee_id,
            approval.tool_name,
            approval.payload_hash,
            datetime.now(timezone.utc).isoformat()
        ))

        conn.commit()

        return approval

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


# Preserve compatibility with VA03
def record_confirmed_booking(
    request: BookingInput,
    session: SessionContext,
    db_path=None
):

    if not isinstance(request, BookingInput):

        raise TypeError(
            "BookingInput required."
        )

    return record_confirmed_action(
        request,
        session,
        db_path
    )


def record_confirmed_cancellation(
    request: CancellationInput,
    session: SessionContext,
    db_path=None
):

    if not isinstance(request, CancellationInput):

        raise TypeError(
            "CancellationInput required."
        )

    return record_confirmed_action(
        request,
        session,
        db_path
    )


def record_confirmed_maintenance(
    request: MaintenanceInput,
    session: SessionContext,
    db_path=None
):

    if not isinstance(request, MaintenanceInput):

        raise TypeError(
            "MaintenanceInput required."
        )

    return record_confirmed_action(
        request,
        session,
        db_path
    )
