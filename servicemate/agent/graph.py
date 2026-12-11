"""Durable request and approval graph shared by all entry points."""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from servicemate.agent.extract import extract_turn
from servicemate.agent.memory_flow import apply_defaults, memory_reply, recall_booking, remember_booking
from servicemate.agent.router import NOTHING_PENDING, OUT_OF_SCOPE, POLICY, approval, is_bulk_change, is_direct_policy
from servicemate.agent.tool_runner import ToolRunner
from servicemate.agent.workflows import (
    SLOT_LABELS, after_booking_conflict, approval_prompt, execute_write, guided_room_request,
    prepare_request, write_reply,
)
from servicemate.schemas.actions import ToolStatus
from servicemate.schemas.conversation import Request


class State(TypedDict, total=False):
    employee: str
    today: str
    text: str
    messages: list[dict]
    requests: list[dict]
    proposals: list[dict]
    workflow: dict
    parsed: dict
    last_room: str | None
    last_booking_id: str | None
    pending_memory: list[dict]
    guided_action: dict | None
    room_search: dict | None
    erase_checkpoints: bool
    next_node: str


@dataclass
class Context:
    employee: str
    today: date
    office_db: Path
    tools: ToolRunner
    mode: str
    erase_checkpoints: bool = False

    def event(self, phase, **data):
        if self.tools.logger:
            self.tools.logger.write(
                "lifecycle", case_id=self.tools.case_id, session_id=self.tools.session_id,
                phase=phase, data=data,
            )


def _with_message(state, role, content):
    return [*state.get("messages", []), {"role": role, "content": content}]


def _reply(state, text, *, tool_activity=None, **updates):
    messages = _with_message(state, "assistant", text)
    if tool_activity:
        messages[-1]["tool_activity"] = tool_activity
    return {"messages": messages, **updates}


def _merge_requests(previous, current):
    if not previous:
        return current
    items = [Request.model_validate(item) for item in previous]
    target = next((i for i, item in enumerate(items) if item.missing_slots()), 0)
    if len(current) == 1 and current[0].intent in {"details", items[target].intent}:
        changes = current[0].model_dump(exclude_unset=True, exclude_none=True, exclude={"intent"})
        items[target] = Request.model_validate({**items[target].model_dump(), **changes})
        return items
    return current


def build_graph(service):
    def context(state):
        tools = ToolRunner(service.fault_policy, previous=state.get("workflow"), logger=service.logger,
                           case_id=service.case_id, session_id=service.session_id)
        return Context(state["employee"], date.fromisoformat(state["today"]), service.office_db, tools, service.mode)

    def understand(state):
        current = dict(state)
        text = current["text"].strip()
        current["messages"] = _with_message(current, "user", text)
        if not current.get("requests"):
            current["workflow"] = {}
        ctx = context(current)

        def reply(message, **changes):
            ctx.event("respond", route=changes.get("next_node", "end"))
            base = {"workflow": ctx.tools.snapshot(), "parsed": {}, "proposals": [], "next_node": "end",
                    "pending_memory": [], "guided_action": None, "room_search": None,
                    "erase_checkpoints": ctx.erase_checkpoints}
            return _reply(current, message, tool_activity=ctx.tools.activity(), **{**base, **changes})

        if action := current.get("guided_action"):
            ctx.event("understand", route="guided_booking")
            message, item, search = guided_room_request(ctx, action, current.get("room_search"))
            return reply(message, requests=[], proposals=[item] if item else [], room_search=search,
                         next_node="confirm" if item else "end")

        if recalled := recall_booking(service.memory, ctx, text):
            return reply(recalled, pending_memory=current.get("pending_memory", []),
                         room_search=current.get("room_search"))

        memory_turn = memory_reply(service.memory, ctx, text, current.get("pending_memory", []))
        if memory_turn is not None:
            message, pending_memory = memory_turn
            return reply(message, requests=[], pending_memory=pending_memory)
        if approval(text) is not None:
            return reply(NOTHING_PENDING)
        if is_bulk_change(text):
            parsed = {"intent": "out_of_scope", "intents": ["out_of_scope"], "missing_slots": []}
            ctx.event("understand", intents=parsed["intents"])
            return reply(OUT_OF_SCOPE, requests=[], parsed=parsed)
        if service.direct_policy and is_direct_policy(text):
            ctx.event("understand", route="direct_policy")
            return reply(POLICY, requests=[])
        turn, error = extract_turn(
            service.model, text, ctx.today, prompt_version=service.prompt_version,
            max_output_tokens=service.max_output_tokens, reasoning=service.reasoning,
            logger=service.logger, case_id=service.case_id, session_id=service.session_id,
        )
        if error:
            ctx.event("understand", outcome=error)
            if error == "context_budget":
                return reply("That message is too long to process safely. Please split it into shorter requests.")
            return reply("I couldn't understand that request. Could you rephrase it?")
        requests = [
            apply_defaults(service.memory, ctx.employee, item, text)
            for item in _merge_requests(current.get("requests", []), turn.requests)
        ]
        requests = [
            item.model_copy(update={"room_name": current["last_room"]})
            if item.intent == "raise_maintenance_ticket" and not item.room_name and current.get("last_room")
            and "its " in text.lower() else item
            for item in requests
        ]
        missing = sorted({slot for item in requests for slot in item.missing_slots()})
        intents = [item.intent for item in requests]
        writes = {"book_room", "cancel_booking", "raise_maintenance_ticket"}
        primary = next((item for item in intents if item in writes), intents[0])
        parsed = {"intent": primary, "intents": intents, "missing_slots": missing}
        ctx.event("understand", intents=intents, missing_slots=missing)
        if missing:
            ask = ", ".join(SLOT_LABELS[key] for key in missing)
            return reply(f"Could you tell me {ask}?", requests=[item.model_dump() for item in requests], parsed=parsed)
        if any(item.intent == "details" for item in requests):
            return reply("Which action would you like me to take with those details?", requests=[], parsed=parsed)

        ctx.event("plan", route=service.mode if writes.intersection(intents) else "lookup_or_policy")
        messages, proposals = [], []
        for request in requests:
            message, proposed = prepare_request(ctx, request)
            if message:
                messages.append(message)
            if proposed:
                proposals.append(proposed)
        if proposals:
            messages.append(approval_prompt(proposals))
        return reply(
            "\n\n".join(messages), requests=[], proposals=proposals, parsed=parsed,
            next_node="confirm" if proposals else "end",
        )

    def confirm(state):
        items = state["proposals"]
        answer = interrupt({"proposals": items})
        text = answer["text"].strip()
        kind = items[0]["kind"] if len(items) == 1 else "batch"
        decision = approval(text, kind=kind)
        messages = _with_message(state, "user", text)
        if decision == "yes":
            return {"messages": messages, "today": answer["today"], "next_node": "execute"}
        if decision == "no":
            return _reply({**state, "messages": messages}, "I left everything unchanged.",
                          proposals=[], workflow={}, parsed={}, next_node="end")
        if decision == "mismatch":
            return _reply(
                {**state, "messages": messages}, "Please review the pending action.\n\n" + approval_prompt(items),
                parsed={}, next_node="confirm", workflow={**state["workflow"], "calls": []},
            )
        ctx = context({**state, "today": answer["today"]})
        if recalled := recall_booking(service.memory, ctx, text):
            return _reply({**state, "messages": messages}, recalled, parsed={}, next_node="confirm",
                          workflow={**state["workflow"], "calls": []})
        if text.lower().strip(".!?") in {
            "ok, take the alternative", "okay, take the alternative", "take the alternative", "the alternative",
        }:
            return _reply(
                {**state, "messages": messages}, approval_prompt(items), parsed={}, next_node="confirm",
                workflow={**state["workflow"], "calls": []},
            )
        previous = []
        if len(items) == 1 and items[0]["kind"] == "booking":
            item = items[0]
            fields = {key: item[key] for key in Request.model_fields if key in item}
            previous = [{"intent": "book_room", **fields}]
        return {"text": text, "today": answer["today"], "proposals": [],
                "workflow": {}, "parsed": {}, "requests": previous, "next_node": "understand"}

    def execute(state):
        ctx = context(state)
        messages, last_room, booking_id = [], state.get("last_room"), None
        retry_proposal = None
        for item in state["proposals"]:
            ctx.event("act", action=item["kind"], action_id=item["action_id"])
            result = execute_write(ctx, item)
            ctx.event("observe", outcome=result.status.value, action_id=item["action_id"])
            if result.status == ToolStatus.SUCCESS and item["kind"] == "booking":
                last_room = result.data["room_name"]
                booking_id = result.data["booking_id"]
                remember_booking(service.memory, ctx, result, item)
            if result.status == ToolStatus.CONFLICT and item["kind"] == "booking" and len(state["proposals"]) == 1:
                retry_proposal = after_booking_conflict(ctx, item)
            messages.append(write_reply(item["kind"], result))
        if retry_proposal is not None:
            messages.append(approval_prompt([retry_proposal]))
        ctx.event("respond", route="write_result")
        return _reply(
            state, "\n\n".join(messages), proposals=[retry_proposal] if retry_proposal else [],
            parsed={}, workflow=ctx.tools.snapshot(), last_room=last_room, last_booking_id=booking_id,
            tool_activity=ctx.tools.activity(),
            next_node="confirm" if retry_proposal else "end",
        )

    graph = StateGraph(State)
    graph.add_node("understand", understand)
    graph.add_node("confirm", confirm)
    graph.add_node("execute", execute)
    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", lambda s: s["next_node"], {"confirm": "confirm", "end": END})
    graph.add_conditional_edges("confirm", lambda s: s["next_node"], {
        "end": END, "confirm": "confirm", "execute": "execute", "understand": "understand",
    })
    graph.add_conditional_edges("execute", lambda s: s["next_node"], {"confirm": "confirm", "end": END})
    return graph.compile(checkpointer=service.saver)
