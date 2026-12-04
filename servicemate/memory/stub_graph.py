"""Stand-in booking graph used to test memory before the real graph exists.

This is NOT the conversation graph (that lives in ``servicemate/agent``). It is
the smallest LangGraph that has the same shape as the fixed booking workflow:

    propose  ->  await_approval (interrupt)  ->  execute (book_room tool)

It lets A01 prove, with the real checkpointer and the real SQLite booking tool,
that a conversation stopped at the approval question can be resumed in a fresh
process and that approval still creates exactly one booking. When the agent graph
is ready, the same checks run against it by swapping ``build_booking_graph``.
"""

from __future__ import annotations

import operator
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from servicemate.memory.checkpoints import pending_interrupt, thread_config


class BookingState(TypedDict, total=False):
    employee_id: str
    conversation_id: str
    session_date: str
    request: dict            # room_name, booking_date, start_time, duration_hours, capacity, equipment
    proposal: dict           # request + action_id + text shown to the employee
    action_id: str
    approval: str            # "approved" | "declined"
    result: dict
    status: str              # proposed | awaiting_approval | booked | declined | failed
    memory_context: str
    pending_preference: dict | None
    messages: Annotated[list[dict], operator.add]


def _book_with_office_tools(proposal: dict, employee_id: str, office_db: str | Path) -> dict:
    """Confirm and book through the office booking tools."""
    from servicemate.schemas.actions import BookingInput, SessionContext
    from servicemate.tools.booking import book_room
    from servicemate.tools.confirmation import record_confirmed_booking

    request = BookingInput(
        action_id=proposal["action_id"],
        room_name=proposal["room_name"],
        booking_date=proposal["booking_date"],
        start_time=proposal["start_time"],
        duration_hours=proposal["duration_hours"],
        capacity=proposal["capacity"],
        equipment=tuple(proposal.get("equipment", ())),
    )
    session = SessionContext(employee_id=employee_id)
    record_confirmed_booking(request, session, office_db)
    result = book_room(request, session, office_db)
    return {"status": result.status.value, "message": result.message, "data": result.data}


def build_booking_graph(checkpointer, office_db: str | Path,
                        book_fn: Callable[[dict, str, str | Path], dict] | None = None):
    book = book_fn or _book_with_office_tools

    def propose(state: BookingState) -> dict:
        req = state["request"]
        action_id = str(uuid4())  # created here, before the interrupt, so it is stable
        text = (f"I can book {req['room_name']} on {req['booking_date']} at {req['start_time']} "
                f"for {req['duration_hours']} h ({req['capacity']} people). Shall I go ahead? (yes/no)")
        proposal = {**req, "action_id": action_id, "text": text}
        return {"proposal": proposal, "action_id": action_id, "status": "awaiting_approval",
                "messages": [{"role": "assistant", "content": text}]}

    def await_approval(state: BookingState) -> dict:
        answer = interrupt({"type": "approval", "proposal": state["proposal"]})
        approved = str(answer).strip().lower() in {"yes", "y", "approve", "confirm"}
        return {"approval": "approved" if approved else "declined",
                "messages": [{"role": "user", "content": str(answer)}]}

    def execute(state: BookingState) -> dict:
        if state.get("approval") != "approved":
            return {"status": "declined",
                    "messages": [{"role": "assistant", "content": "Okay, I have not booked anything."}]}
        result = book(state["proposal"], state["employee_id"], office_db)
        ok = result["status"] == "SUCCESS"
        reply = (f"Booked. Your booking ID is {result['data'].get('booking_id')}." if ok
                 else f"I could not complete the booking: {result['message']}")
        return {"result": result, "status": "booked" if ok else "failed",
                "messages": [{"role": "assistant", "content": reply}]}

    g = StateGraph(BookingState)
    g.add_node("propose", propose)
    g.add_node("await_approval", await_approval)
    g.add_node("execute", execute)
    g.add_edge(START, "propose")
    g.add_edge("propose", "await_approval")
    g.add_edge("await_approval", "execute")
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)


def start_booking(graph, employee_id: str, conversation_id: str, request: dict,
                  user_text: str, session_date: str, memory_context: str = "",
                  extra_messages: list[dict] | None = None) -> dict | None:
    """Run until the approval question. Returns the pending proposal."""
    graph.invoke({
        "employee_id": employee_id,
        "conversation_id": conversation_id,
        "session_date": session_date,
        "request": request,
        "memory_context": memory_context,
        "pending_preference": None,
        "messages": [{"role": "user", "content": user_text}] + (extra_messages or []),
    }, thread_config(employee_id, conversation_id))
    return pending_interrupt(graph, employee_id, conversation_id)


def resume_booking(graph, employee_id: str, conversation_id: str, answer: str) -> dict[str, Any]:
    """Answer the saved approval question. Returns final state values."""
    config = thread_config(employee_id, conversation_id)
    graph.invoke(Command(resume=answer), config)
    return graph.get_state(config).values
