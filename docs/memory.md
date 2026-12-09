# ServiceMate memory

## 1. How to Run

Install dependencies and run the following commands:

```bash
pip install -r requirements.txt
python -m pytest tests/test_memory.py -v
streamlit run app.py
python -m evaluation.run --adapter servicemate.memory.eval_adapter:MemoryDemoAdapter --cases TC32,TC33,TC34,TC35,TC36
python -m evaluation.verify_restart --run-id MEMORY-RESTART-01
python -m scripts.compare_short_term --out logs/local/short-term
python -m scripts.memory_visits --all --out logs/local/memory-visits
```

The restart and dated-visit checks launch new Python processes. Choose a fresh run ID or output directory for each replay.

## 2. Main Files

| File | Task | Purpose |
|---|---|---|
| `checkpoints.py` | A01, A02 | Saves and restores conversations and supports forgetting saved data. |
| `long_term.py` | A02, A04 | Manages employee preferences, past events, consent and memory retrieval. |
| `short_term.py` | A03 | Manages recent messages, booking details and context limits. |
| `stub_graph.py` | Testing | Runs a small booking graph for isolated memory tests. |
| `memory_restart_demo.py` | A01 | Tests conversation recovery after a restart. |
| `compare_short_term.py` | A03 | Compares different short-term memory strategies. |
| `memory_visits.py` | A02, A04 | Tests memory retrieval across multiple visits. |
| `demo_service.py` | A05 | Provides sample replies using memory and booking functions. |
| `app.py` | A05 | Provides the Streamlit demo interface. |
| `eval_adapter.py` | A02, A04 | Connects the memory demo to the evaluation tests TC32–TC36. |
| `test_memory.py` | All | Contains memory-related tests. |

## 3. Runtime flow

`ConversationService` uses a SQLite checkpointer keyed by employee and conversation. The graph saves the proposal and its action ID before pausing for approval. LangGraph can replay the paused node after a restart using the same ID.

`memory_flow.py` handles consent, updates, inspection and forgetting. A booking-history question searches that employee's saved booking notes by relevance. The service scrubs saved checkpoint copies after the turn because LangGraph persists state again after the memory node runs.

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

See the [short-term comparison](../evidence/A03/short_term_comparison.md) and the [retrieval results](../evidence/A04/retrieval_comparison.md).
