# Data, database and evaluation (Nischal - N01 to N08)

Branch `feat/data-evaluation`, reviewer: Vamsi.

## 1. Quick start

```powershell
python scripts/generate_data.py --check             # data/*.csv, seed 111
python -m servicemate.database.loader --reset       # data/servicemate.db
python -m pytest -q                                 # all tests
python -m evaluation.run                            # frozen test plan, scripted failures
python -m evaluation.run --failure-mode random --repeat 10 --run-id V04-RANDOM-01
python -m evaluation.report logs/V04-RANDOM-01.jsonl --save
python -m servicemate.event_log verify logs/V04-RANDOM-01.jsonl
```

Only the standard library plus `pydantic`, `pytest`, `tzdata` (already in requirements.txt) are used.

## 2. Synthetic data (N01, N03)

Fictional company NandiTech Solutions Pvt. Ltd., Bengaluru campus, Tower B. Every name and ID is made up.

| File | Rows | Notes |
|---|---|---|
| `data/rooms.csv` | 10 | 6 core rooms identical to `tools/database.py`, plus Kabini, Sharavathi, Krishna, Bhadra |
| `data/employees.csv` | 50 | `EMP101`-`EMP150`; EMP101-103 are the named core users |
| `data/bookings.csv` | 200 | 10 working days, 14-28 Dec 2026 (25 Dec skipped), 08:00-20:00 IST, 30-min blocks |
| `data/maintenance_tickets.csv` | 3 | one per status: OPEN, IN_PROGRESS, RESOLVED |

Seed 111 always produces byte-identical files (`tests/test_generate_data.py` checks that the CSVs in the repo match the generator output).

### Fixture records used by the test cases

| What | Record |
|---|---|
| Occupied slot | `BK-0001` Kaveri, 15 Dec 11:00-13:00, EMP102 |
| EMP101's own booking (cancel tests) | `BK-0002` Narmada, 16 Dec 10:00-11:00 |
| Someone else's booking (ownership refusal) | `BK-0003` Sahyadri, 16 Dec 14:00-15:00, EMP103 |
| Already cancelled | `BK-0004` Nilgiri, 17 Dec 09:00-10:00 |
| No room for 12+ people | `BK-0005..0007` fill Sahyadri, Hampi, Krishna on 22 Dec 10:00-11:00 |
| Maintenance room | Tungabhadra (room 6), status `MAINTENANCE`, ticket `MT-0001` |
| Known free windows | Kaveri 15 Dec 14-18, Sahyadri 15 Dec 14-18, Hampi all of 18 Dec, Kabini 14 Dec 09-12, Krishna 23 Dec 14-17, Kaveri 28 Dec 10-12 |

## 3. Schema (N02)

`servicemate/database/schema.sql`. Dates are `YYYY-MM-DD`, times are `HH:MM` IST with an exclusive end, so the
overlap rule is `existing.start < new.end AND existing.end > new.start` with plain string comparison.

| Table | Key fields for the tools |
|---|---|
| employees | `employee_id` (ownership checks) |
| rooms | `room_id`, `room_name`, `capacity`, `equipment`, `status` - same columns as `tools/database.py` |
| bookings | `booking_id`, `employee_id`, `room_id`, `booking_date`, `start_time`, `end_time`, `status`, `attendees` (default 1) |
| approved_actions | `action_id`, `employee_id`, `tool_name`, `payload_hash` - written only after the user confirms |
| action_receipts | `action_id` -> stored `result_json`; replaying an action returns this instead of writing twice |
| maintenance_tickets | `ticket_id`, `employee_id`, `room_id`, `issue`, `status` |

Foreign keys are on. A booking for an unknown employee or room raises `sqlite3.IntegrityError`.
Running `initialize_database()` from `tools/database.py` on a loaded DB changes nothing (tested).

## 4. Loader (N04)

`python -m servicemate.database.loader [--csv-dir data] [--db path] [--reset]`

It validates all rows before writing. It rejects missing IDs, malformed dates or times, unknown employees or rooms, overlapping active bookings, attendees above capacity and confirmed bookings in a maintenance room. Each problem is reported with file and line number, and nothing is written. `fresh_fixture_db()` gives a clean copy for each independent case.

## 5. Event log (N06)

`servicemate/event_log.py`, JSONL, one event per line, written to `logs/<run_id>.jsonl`.

| Field | Meaning |
|---|---|
| `seq`, `prev_hash` | order + SHA-256 of the previous line; `verify_log` detects edits/deletions |
| `run_id`, `case_id`, `session_id` | traceability from a report number back to a run and case |
| `event` | `run_start`, `llm_call`, `tool_call`, `tool_attempt`, `turn_result`, `case_result`, `run_end` |
| `name` | model id or tool name |
| `settings` | temperature etc. for LLM calls; failure mode/rate/seed for the run |
| `latency_ms`, `input_tokens`, `output_tokens`, `total_tokens` | measurements |
| `outcome`, `error_code` | `ok`/`SUCCESS`/`CONFLICT`/`CIRCUIT_OPEN`/... |

Privacy: API keys (including any value of an env var whose name contains KEY/TOKEN/SECRET), e-mails, phone
numbers and fields such as `preference_value`, `memory_value`, `full_name` are redacted before writing.

Shared use (Mimi / Vamsi):

```python
from servicemate.event_log import EventLogger
log = EventLogger("logs/demo.jsonl")
with log.timed_llm_call(name=model_id, settings={"temperature": 0}, case_id=cid, session_id=sid) as rec:
    resp = client.models.generate_content(...)
    rec["input_tokens"] = resp.usage_metadata.prompt_token_count
    rec["output_tokens"] = resp.usage_metadata.candidates_token_count
log.reliability_trace(controller.state.trace, case_id=cid)   # V04 attempts, retries, circuit opens
```

## 6. Test plan (N05)

`evaluation/cases/test_plan_v1.json`, frozen with fixture seed 111. It has 36 cases:

| Category | Cases | IDs |
|---|---|---|
| missing_details | 5 | TC01-TC05 |
| multi_ask | 3 | TC06-TC08 |
| out_of_scope | 3 | TC09-TC11 |
| multi_step (with end state) | 5 | TC12-TC16 |
| rule_refusal | 6 | TC17-TC22 |
| safe_write (confirmation, duplicates, tampering) | 4 | TC23-TC26 |
| v04_recovery (retry, 3-strike stop, partial failure) | 5 | TC27-TC31 |
| returning_user RU1 (14, 21, 28 Dec) | 3 | TC32-TC34 |
| privacy | 2 | TC35-TC36 |

Each case has turns with expected behaviour, `scripted_actions` (exact tool calls with expected status), an optional
`failure_script` for the V04 injector, and `expected_db` SQL assertions for the end state. `layers` says whether the
case can be scored by the scripted tool adapter (`tools`), by the full agent (`agent`), or both.

## 7. Evaluator (N06)

`python -m evaluation.run [--adapter tools|module:Class] [--cases TC27,TC28] [--failure-mode scripted|random] [--repeat N] [--real-sleep]`

* Each independent case runs on a fresh copy of the fixture DB. Cases in the same `sequence` keep their DB between sessions.
* Each session runs on its own date (`evaluation/clock.py` freezes "today" in the input models to `session_date` 08:00 IST).
* Scoring is based on the database. A reply that claims success without a matching action receipt fails `no_false_success`.
  See `tests/test_evaluator.py::test_fake_booking_reply_fails`.
* Random mode (`--failure-mode random`) uses a 20% failure rate. Cases that depend on a scripted failure pattern are skipped. The DB is only checked
  when no circuit opened, and false-success is always checked.
* Retry waits are logged as `delay_seconds`. Use `--real-sleep` to actually wait (for the demo).
* Mimi's agent plugs in via `--adapter`. The interface is in the `evaluation/adapters.py` docstring. Agent-only cases
  (missing details, out of scope, memory, privacy) are SKIPPED by the scripted adapter until then.

## 8. Report tables and cost (N07, N08)

* `python -m evaluation.report logs/<run>.jsonl --save` prints pass/fail by category, V04 tool reliability
  (attempts, injected failures, retries, circuit opens), latency percentiles and per-model token use.
  Every value comes from the log.
* `python -m evaluation.cost --log logs/<before>.jsonl --after logs/<after>.jsonl --model <id>` gives monthly
  cost before and after the optimisation, using measured tokens per conversation, `evaluation/workload.json`
  and `evaluation/pricing.json`. Pricing is left blank on purpose. Fill it from the provider page with the URL and the date you checked.

## 9. Recording segment

1. `python -m servicemate.database.loader --reset` loads a clean fixture.
2. `python -m evaluation.run --cases TC28 --real-sleep` shows the expected `CIRCUIT_OPEN` result, 3 attempts and 0 new bookings.
3. `python -m evaluation.report logs/<run>.jsonl` and `python -m servicemate.event_log verify logs/<run>.jsonl`
   reproduce a published metric from the unedited log.

## 10. Known limitations

* The fixture dates are fixed in Dec 2026. The frozen clock keeps the cases valid after those dates pass.
* Model comparison and cost need `llm_call` events from the agent adapter (Mimi). Until then the model table is empty.
* `claims_success` is a phrase-based detector. It is a safety net, and the main pass/fail decision is still made by the DB assertions.
