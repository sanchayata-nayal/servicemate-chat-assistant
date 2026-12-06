"""A bounded observation-driven room search. Mutations are never search steps."""
from servicemate.schemas.actions import ToolStatus

MAX_SEARCH_STEPS = 3


def search_rooms(initial, allowed_rooms, lookup, trace, *, excluded_room=None):
    """Try a named room, a permitted alternate, then a broader permitted search."""
    args = dict(initial)
    for step in range(MAX_SEARCH_STEPS):
        trace("plan", route="react", step=step + 1, reason="initial_request" if step == 0 else "no_eligible_room")
        result = lookup(args)
        trace("observe", route="react", step=step + 1, outcome=result.status.value)
        if result.status != ToolStatus.SUCCESS:
            return result, []
        rooms = [
            room for room in result.data["rooms"]
            if room["room_name"].casefold() != (excluded_room or "").casefold()
        ]
        if rooms or step >= len(allowed_rooms):
            return result, rooms
        args = {**initial, "room_name": allowed_rooms[step]}
    return result, []
