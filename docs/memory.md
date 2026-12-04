# ServiceMate Memory (A01–A04)
Owner: Aishwarya  
Branch: `feat/memory-demo`  
Reviewer: Sanchayata

## 1. How to Run

Install dependencies and run the following commands:

```bash
pip install -r requirements.txt
python -m pytest tests/test_memory.py -v
streamlit run app.py
python -m evaluation.run --adapter servicemate.memory.eval_adapter:MemoryDemoAdapter --cases TC32,TC33,TC34,TC35,TC36
python -m scripts.memory_restart_demo --all --workdir evidence/A01/run
python -m scripts.compare_short_term --out evidence/A03
python -m scripts.memory_visits --all --out evidence/A04
```

Each phase or visit runs in a new Python process. This helps verify that the data is saved and can be restored after a restart.

## 2. Main Files

| File | Task | Purpose |
|---|---|---|
| `checkpoints.py` | A01, A02 | Saves and restores conversations and supports forgetting saved data. |
| `long_term.py` | A02, A04 | Manages employee preferences, past events, consent and memory retrieval. |
| `short_term.py` | A03 | Manages recent messages, booking details and context limits. |
| `stub_graph.py` | Testing | Provides a sample booking graph until the actual agent is ready. |
| `memory_restart_demo.py` | A01 | Tests conversation recovery after a restart. |
| `compare_short_term.py` | A03 | Compares different short-term memory strategies. |
| `memory_visits.py` | A02, A04 | Tests memory retrieval across multiple visits. |
| `demo_service.py` | A05 | Provides sample replies using memory and booking functions. |
| `app.py` | A05 | Provides the Streamlit demo interface. |
| `eval_adapter.py` | A02, A04 | Connects the memory demo to the evaluation tests TC32–TC36. |
| `test_memory.py` | All | Contains memory-related tests. |

## 3. Integration with Sanchayata's Graph

The graph should use the SQLite checkpointer to save and resume conversations:

```python
from langgraph.types import Command
from servicemate.memory import open_checkpointer, thread_config, pending_interrupt

saver = open_checkpointer("servicemate_memory.db")      # once per process
graph = builder.compile(checkpointer=saver)
cfg = thread_config(employee_id, conversation_id)       # employee_id from the login
graph.invoke(inputs, cfg)                               # pauses at interrupt()
pending_interrupt(graph, employee_id, conversation_id)  # after restart: same proposal, or None
graph.invoke(Command(resume="yes"), cfg)                # continue after approval
```

Important rules:

1. Store the proposal, `action_id` and workflow step in graph state.
2. Generate the `action_id` before calling `interrupt()`. LangGraph re-runs the paused step from the start when it resumes, so an id created there would change.
3. Load employee preferences and relevant past events using `LongTermMemory.build_context()`.
4. Ask for consent before saving preferences, using `propose_preference()` for the question and `answer_consent()` with the employee's yes/no.
5. Use `forget_preference()` when an employee asks to forget something, and `describe_memory()` when they ask what is remembered.
6. If forget runs inside a graph node, run `scrub_employee_checkpoints` again after the turn, because LangGraph re-saves the state after the node.
7. The service should provide `handle_turn()`, `transcript()`, `pending_proposal()` and `new_visit()`.

The `DemoService` contains examples of these functions.

## 4. Testing with Multiple Visits

The memory system is tested using three visits for employee EMP101:

- Visit 1: Saves preferred floor 3 after consent. The employee declines saving the preferred room.
- Visit 2: Recalls a previous booking and updates the preferred floor to 5.
- Visit 3: Shows saved information and then forgets the preferred floor.

After forgetting, the floor preference should no longer exist in the database, summaries, rebuilt context or checkpoints.

EMP102 is used to test employee data isolation.

## 5. Important Design Decisions

Short-term memory (A03)

Keeping only recent messages can cause important booking details to be lost.

Using structured booking details with recent messages preserves important information.

Our comparison showed:
- Recent messages alone: 0 of 8 booking facts retained.
- Structured state with recent messages: 8 of 8 facts retained, for about 2 extra tokens.
- Under a tight budget, oldest-first trimming kept 0 of 8 facts; preserve-active trimming kept 8 of 8.

Recommendation: structured booking state, the last 4 messages, and trimming that keeps booking details (preserve-active).

Long-term memory (A02)

- Preferences are saved only after consent.
- Only approved preference types can be stored.
- Updated preferences replace old values.
- Employees can ask to forget their saved information.

Memory retrieval (A04)

Two retrieval methods were compared:

- Recency-based retrieval: Hit@1 = 0.125.
- Keyword relevance retrieval: Hit@1 = 1.0.

Keyword relevance performed better on our small test dataset. More testing is needed to confirm its general accuracy.

Token counting

Token counts are currently estimated using characters divided by four. Gemini's token counter should be connected for more accurate results.

## 6. Limitations and Pending Work

- Replace `stub_graph.py` with Sanchayata's actual agent graph.
- Connect the memory functions to the real `handle_turn()` service.
- Re-run the evidence in Prayogshala and capture screenshots for the report.

The current evidence was generated outside Prayogshala and needs to be verified there.
