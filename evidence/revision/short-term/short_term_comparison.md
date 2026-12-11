# A03 short-term memory comparison

Context budget: `{'total': 2400, 'system_prompt': 700, 'reply_reserve': 400, 'long_term_memory': 250, 'active_state': 150, 'tool_results': 300, 'history': 600}`. Tight history budget for C/D: 150 tokens.
Token counter: estimate: ceil(chars/4) + 4 per message.

## Final turn ("Yes, go ahead and book the room we discussed.")

| Config | Tokens | Facts kept | Missing facts |
|---|---|---|---|
| A_recent_window_6 | 158 | 0/8 | date, group_size, equipment, start_time, duration, floor, room, action_id |
| B_structured_plus_recent_4 | 160 | 8/8 | none |
| C_pressure_oldest_first | 126 | 0/8 | date, group_size, equipment, start_time, duration, floor, room, action_id |
| D_pressure_preserve_active | 128 | 8/8 | none |

## Window-size sweep at the final turn

| Strategy | Window (messages) | Tokens | Facts kept |
|---|---|---|---|
| recent_window | 2 | 52 | 0/8 |
| structured_plus_recent | 2 | 105 | 8/8 |
| recent_window | 4 | 107 | 0/8 |
| structured_plus_recent | 4 | 160 | 8/8 |
| recent_window | 6 | 158 | 0/8 |
| structured_plus_recent | 6 | 210 | 8/8 |
| recent_window | 8 | 206 | 7/8 |
| structured_plus_recent | 8 | 258 | 8/8 |
| recent_window | 10 | 236 | 7/8 |
| structured_plus_recent | 10 | 289 | 8/8 |
| recent_window | 13 | 284 | 8/8 |
| structured_plus_recent | 13 | 337 | 8/8 |

## Tokens per user turn

| Turn | Full history | A_recent_window_6 | B_structured_plus_recent_4 | C_pressure_oldest_first | D_pressure_preserve_active |
|---|---|---|---|---|---|
| 1 | 19 | 16 (1 facts) | 31 (1 facts) | 16 (1 facts) | 16 (1 facts) |
| 2 | 55 | 48 (3 facts) | 74 (3 facts) | 48 (3 facts) | 48 (3 facts) |
| 3 | 89 | 79 (6 facts) | 100 (6 facts) | 79 (6 facts) | 79 (6 facts) |
| 4 | 141 | 111 (8 facts) | 132 (8 facts) | 127 (8 facts) | 127 (8 facts) |
| 5 | 195 | 129 (7 facts) | 151 (8 facts) | 129 (7 facts) | 126 (8 facts) |
| 6 | 254 | 153 (7 facts) | 158 (8 facts) | 121 (0 facts) | 133 (8 facts) |
| 7 | 310 | 158 (0 facts) | 160 (8 facts) | 126 (0 facts) | 128 (8 facts) |

## Context sent at the final turn

### A_recent_window_6

```
assistant: The facilities desk is staffed from 08:00 to 20:00 IST on working days. Rooms can only be booked inside those hours.
user: And is the Hampi projector fixed yet? It was flickering last week.
assistant: There is an open maintenance ticket for the Hampi projector. The facilities team has not closed it yet, so I would avoid Hampi for presentations.
user: Okay. What is the rule if I need to cancel a room later?
assistant: You can cancel your own booking before it starts. I will ask you to confirm the cancellation, and other employees cannot cancel it for you.
user: Fine. Yes, go ahead and book the room we discussed.
```

### B_structured_plus_recent_4

```
Active request: intent=book_room; room_name=Kaveri; booking_date=2026-12-08; start_time=10:00; duration_hours=1; capacity=6; equipment=['video conferencing']; floor=3; action_id=A-7f3c; status=awaiting_approval
assistant: There is an open maintenance ticket for the Hampi projector. The facilities team has not closed it yet, so I would avoid Hampi for presentations.
user: Okay. What is the rule if I need to cancel a room later?
assistant: You can cancel your own booking before it starts. I will ask you to confirm the cancellation, and other employees cannot cancel it for you.
user: Fine. Yes, go ahead and book the room we discussed.
```

### C_pressure_oldest_first

```
user: And is the Hampi projector fixed yet? It was flickering last week.
assistant: There is an open maintenance ticket for the Hampi projector. The facilities team has not closed it yet, so I would avoid Hampi for presentations.
user: Okay. What is the rule if I need to cancel a room later?
assistant: You can cancel your own booking before it starts. I will ask you to confirm the cancellation, and other employees cannot cancel it for you.
user: Fine. Yes, go ahead and book the room we discussed.
```

### D_pressure_preserve_active

```
user: Six people, and we need video conferencing.
user: 10:00 for one hour. Ideally on floor 3 near my team.
assistant: Kaveri (floor 3, 8 seats, video conferencing) is free on 8 Dec from 10:00 to 11:00. Shall I book it? Reference A-7f3c.
user: Okay. What is the rule if I need to cancel a room later?
assistant: You can cancel your own booking before it starts. I will ask you to confirm the cancellation, and other employees cannot cancel it for you.
user: Fine. Yes, go ahead and book the room we discussed.
```
