# ServiceMate conversation design

Group 111, Variant V04, NandiTech Tower B. The assistant can find and book a room, cancel the current employee's booking, or report a maintenance issue. The demo and CLI use fictional employee IDs. Streamlit can also map verified company SSO identities to employee records.

## Where the pieces meet

~~~mermaid
flowchart LR
    CLI["main.py CLI"] --> Service["service.py ConversationService.handle_turn"]
    UI["app.py Streamlit"] --> Service
    Eval["agent/eval_adapter.py AgentAdapter"] --> Service
    Service --> Graph["agent/graph.py LangGraph"]
    Graph --> Fast["router.py policy / approval"]
    Graph --> Extract["agent/extract.py"]
    Extract --> Models["llm/ adapters"]
    Extract --> Schema["schemas/conversation.py Pydantic"]
    Graph --> State["memory/checkpoints.py SQLite checkpoints"]
    Graph --> Memory["agent/memory_flow.py and memory/long_term.py"]
    Graph --> Paths["agent/workflows.py and agent/react.py"]
    Paths --> Gate["confirm → execute_write"]
    Paths --> Tools["agent/tool_runner.py V04 controller"]
    Gate --> Tools
    Tools --> DB["tools/ and office SQLite"]
    Service --> Log["event_log.py JSONL"]
    Tools --> Log
    Extract --> Log
~~~

The graph has three nodes. **Understand** handles exact policy questions, memory commands, and typed extraction. It fills a draft from later turns, chooses the route, and builds proposals from tool results. **Confirm** pauses the graph with the already-saved proposals. **Execute** submits confirmed actions, records verified outcomes, and can propose an alternate after a booking conflict in ReAct mode.

| Request | Pattern | Reason |
| --- | --- | --- |
| When does the facilities desk close? | Direct answer | The policy is known. The fast path serves the small allowlisted wording without a provider call. |
| Is Kaveri free on 15 December at 3 pm? | Single read | One SQLite availability lookup answers it after the necessary slots are present. |
| Book a room for eight with VC | Fixed workflow | The normal sequence is predictable. Check, propose, ask, execute, verify. |
| Book Kaveri, another room is fine | Bounded ReAct | A result of zero eligible rooms, or a conflict after approval, can change the next permitted search. It still waits for approval before a new write. |

## Implementation decisions

### M01 · Repository and setup

The repo boundary keeps configuration, code, fixtures, evaluation and evidence reproducible by the other three group members. Work on an ordinary feature branch. Use the supplied CSVs and a new SQLite file for an independent case. Keep a populated .env, local databases, local runtime logs and the virtual environment out of Git. The final submission has its own reviewed tag.

### M02 · A model interface with a small surface

A provider call returns **raw text**, reported model, and token metadata in ModelResponse. It cannot run tools. ModelRequest carries the instructions and evaluation settings. Gemini uses the Google Gen AI SDK. Cloudflare uses its Chat Completions endpoint. The scripted MockModel lets tests feed an exact invalid reply or timeout. LocalModel is a separate deterministic option for operating the full app offline.

Read llm/base.py first. Follow call_model into one adapter, then look at the corresponding llm_call event. A request can return text successfully and still fail JSON parsing. A gateway timeout has no usable extraction or token count. The common logger records metadata so the experiment can make that distinction.

### M03 · Validate the extraction

Read schemas/conversation.py and agent/extract.py. A turn contains an ordered list of intents with typed slots. Pydantic rejects an impossible date, a string headcount and extra fields such as an invented approval. The application checks for missing required slots, retains the draft and asks a focused question. A malformed JSON or schema reply gets at most one format repair. Provider transport errors surface as a clarification without touching the office DB.

Try a scripted valid list with two intents, then replace integer 8 with string "8". A decimal time or a time outside the business rules is handled at the typed tool boundary. A valid but wrong capacity is a quality error caught by a labelled example or DB end-state check.

### M04 · Route and run the same service everywhere

Read agent/router.py, service.py and agent/graph.py. Start with the policy route, then a single lookup, then a booking. Use the same service from the CLI, Streamlit and evaluator. A shell session can choose an offline provider for development and real provider for evidence. The evaluator supplies the employee, case date, isolated DB and log context instead of bypassing the service.

### M05 · Treat approval as application state

A proposal contains the employee's thread, tool kind, canonical payload and a UUID created before the graph pauses. The approval node accepts a small set of explicit answers. Text that changes the request goes back through extraction and proposal generation with a fresh action ID. A decline clears the proposal. Streamlit's cancellation shortcut also opens a proposal.

The write uses the trusted session, records a hash of the approved payload and rechecks booking constraints in the transaction. SQLite stores a receipt so a replay returns the existing outcome. If the response is lost, the recovery controller checks the receipt and the booking row before reporting success. The booking stores the approved attendee count.

### M06 · Compare fixed and ReAct using the same tools

The fixed workflow can make one predefined second lookup. ReAct reads the result and chooses the next room search allowed by the employee's stated preferences. The search is capped at three tool steps. The error, stop and approval rules are application code. A conflict after approval can produce a proposal for a different room only when the employee permitted an alternative. The new payload gets a new ID and a new yes.

`ToolRunner` wraps the reliability controller. Random mode injects failures with a 20% probability. Scripted cases fail on specific attempts. The workflow snapshot preserves the per-tool failure streak and open circuits through restart. The app waits between retries, and the evaluator waits when run with `--real-sleep`. After three failures, the circuit blocks further calls to that tool in the same workflow.

### M07 · Measure prompting and one settings change

The prompt files share an output contract. V1 uses instructions. V2 adds examples for missing details, implicit booking, combined requests and time ranges. The paired trials score the same frozen inputs for valid output, intent and explicit slots. The output-cap experiment repeats each input at both limits.

### M08 · Show outcomes and the full lifecycle

Follow one case ID in the JSONL log. Lifecycle records show the route and decisions. The provider and tool records carry call outcome, latency and usage when reported. The case checks verify SQLite, so a plausible reply alone cannot pass. The paired collision demo starts from the same seed in both modes, inserts the same competing booking, checks the first approval makes zero rows for EMP101, and verifies the different outcomes after the conflict.

### M09 · Measure the policy fast path

The direct-policy option can be switched off with CLI flag --model-policy or evaluator setting SERVICEMATE_DIRECT_POLICY=false. The model route still uses the team's policy text in the reply. This gives a paired comparison of the same expected answer with different call counts. Evidence belongs in the report alongside dated prices and the stated workload assumption.

## State and privacy

The checkpointer stores the thread key, typed draft, last booking room, exact proposals and reliability state outside the LLM. An employee-level preference is saved only after consent. The memory service uses that preference for the employee's own relevant later request and can inspect, update or erase it. The event log does not contain raw prompts, raw model text or personal preference values. The Streamlit transcript and office database contain synthetic demo information. Forgetting preferences clears their saved conversational copies while office booking records stay subject to the booking and cancellation workflow.

Plan v1.2 uses weekday bookings from 09:00 to 18:00 IST in 30-minute blocks. The assistant, tools, fixture loader and generator use the same policy. Plan v1.1 corrected TC33 to accept any eligible VC room with at least ten seats and to check the saved attendee count.

The extraction request has a 3,200-estimated-token limit for the prompt, current message, repair instructions and reply allowance. The application keeps the draft and past messages in its own state. The context event records estimates. Provider events record actual usage when the model returns it.
