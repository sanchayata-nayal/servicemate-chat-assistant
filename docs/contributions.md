# Contribution matrix

Owner: Aishwarya (A07). Fill the [[TODO]] cells from GitHub and the final video. 

| Member | BITS ID | Part owned | Files / functions | Test or evaluation owned | Peer review given | Commits / PRs | Video segment |
|---|---|---|---|---|---|---|---|
| Sanchayata | [[TODO]] | Repo setup, model integration, routing, LangGraph, prompts, optimisation switch | `main.py`, `servicemate/service.py::handle_turn`, `agent/`, `llm/`, `schemas/conversation.py`, `prompts/system_v1.txt`, `system_v2.txt` | [Prompt, ReAct and policy comparisons](verification.md) | [Technical review notes for PR #2](verification.md#review-notes-for-aishwaryas-memory-and-demo-pr), human submission pending | [Adapters](https://github.com/sanchayata-nayal/servicemate-chat-assistant/commit/6f3c3ca), [approval](https://github.com/sanchayata-nayal/servicemate-chat-assistant/commit/90cc567), [integration](https://github.com/sanchayata-nayal/servicemate-chat-assistant/commit/e30f67c), [evidence](https://github.com/sanchayata-nayal/servicemate-chat-assistant/commit/60709d3) | [[TODO mm:ss–mm:ss]] |
| Nischal | [[TODO]] | Synthetic data, schema, loader, test suite, evaluator, model and cost runs | `scripts/generate_data.py`, `data/*.csv`, `servicemate/database/`, `event_log.py`, `evaluation/run.py`, `scoring.py`, `report.py`, `cost.py`, `cases/test_plan_v1.json` | Frozen 30+ case suite and evaluator (N05–N07) | Reviews a Vamsi PR (`feat/office-tools`) | [[TODO]] | [[TODO]] |
| Vamsi | [[TODO]] | Office tools, write safety, V04 failure policy, calendar export | `servicemate/tools/*` (`check_availability`, `book_room`, cancellation, maintenance, `ReliabilityController`, recovery, `export_booking_calendar`), `schemas/actions.py` | Fault-injection and recovery tests (VA05–VA08): `tests/test_reliability.py`, `test_recovery.py` | Reviews a Nischal PR (`feat/data-evaluation`) | [[TODO]] | [[TODO]] |
| Aishwarya | 2025aa05762 | Memory and checkpoints, Streamlit demo (book, cancel, tickets, calendar, V04 switch, forget), report and evidence | `servicemate/memory/checkpoints.py`, `long_term.py::LongTermMemory`, `short_term.py`, `demo_service.py`, `app.py`, `scripts/memory_restart_demo.py`, `compare_short_term.py`, `memory_visits.py`, `evaluation/score_replies.py` | Memory tests `tests/test_memory.py` (29), memory cases TC32–36 through the evaluator (`servicemate/memory/eval_adapter.py`), short-term and retrieval comparisons, reply scoring (7a) | Reviews a Sanchayata PR (graph/service) | [[TODO]] | [[TODO]] |

Rerun checks per member:
- **Aishwarya:** `python -m pytest tests/test_memory.py -v` and `python -m scripts.memory_visits --all --out evidence/A04`
- **Vamsi:** `python -m scripts.demo_va08` (see `evidence/VA08/*/run_summary.json`)
- **Nischal:** `python -m evaluation.run` and `python -m evaluation.report logs/<run>.jsonl` (see `docs/data_and_evaluation.md`)
- **Sanchayata:** `python -m pytest tests/test_conversation_service.py -q` and `python -m evaluation.verify_restart --run-id REVIEW-RESTART`. Use a unique run ID.
