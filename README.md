# servicemate-chat-assistant
ServiceMate is Group 111's office facilities assistant for AIMLCZG521 Conversational AI Assignment 1. It uses a synthetic Tower B fixture, SQLite, and a LangGraph conversation workflow. It confirms bookings, cancellations and tickets before writing.

## Start on Windows

```powershell
python -m venv .venv
$sm = ".\.venv\Scripts\python.exe"
& $sm -m pip install -r requirements.txt
& $sm -m pytest -q
& $sm main.py --provider mock --mode fixed --failure-mode off
& $sm -m streamlit run app.py
```

The app starts without API credentials. To call real models, use the names in [.env.example](.env.example) in a local, ignored `.env` and select `--provider gemini` or `--provider cloudflare` in the CLI. The CLI and Streamlit use the same service as the evaluator. An empty office database path is initialized from the supplied CSVs.

In the browser, type in **Assistant** or use **Check availability**, **Book a room**, or **Report a problem**. Review the approval card before making a change. Open **Bookings & tickets** to see the result, download a calendar entry or request cancellation. **History** resumes a saved chat, and **Workspace** contains employee selection, reply animation, and demo settings.

## Team responsibilities and evidence

- **Sanchayata** — model adapters, prompts, validation, LangGraph, CLI and shared integration.
- **Nischal** — seed data, shared SQLite schema, evaluator and metrics.
- **Vamsi** — office tools, safe writes, V04 recovery and calendar export.
- **Aishwarya** — checkpoints, employee memory, Streamlit and report coordination.

[Walkthrough and commands](docs/reproducibility.md) · [Design and task explanations](docs/design.md) · [Verification and open submission checks](docs/verification.md)
