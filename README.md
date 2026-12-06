# servicemate-chat-assistant
### Group 111

ServiceMate is an office facilities assistant for AIMLCZG521 Conversational AI Assignment 1. It uses a synthetic Tower B fixture, SQLite, and a LangGraph conversation workflow. It confirms bookings, cancellations and tickets before writing.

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

In the browser, select **Continue with SSO** and choose a fictional profile to try the demo. Type in **Assistant**, use **Book a room** to find and choose a room, or use **Report a problem**. Review the approval card before making a change. Open **Bookings & tickets** to view upcoming, past and cancelled bookings or your tickets. Search and resume conversations from the chat history rail. **My account** contains saved memory, settings and sign-out.

### Optional company SSO

The assignment demo runs with fictional profiles. To connect a company identity provider, install the auth extra with `python -m pip install "streamlit[auth]==1.68.0"`. Register your Streamlit callback URL with your OpenID Connect provider and create a local `.streamlit/secrets.toml`:

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "<random signing secret>"
client_id = "<provider client ID>"
client_secret = "<provider client secret>"
server_metadata_url = "<provider OpenID discovery URL>"

[employee_identities]
"<issuer>|<subject>" = "EMP101"
```

Map each provider’s issued `iss` and `sub` claims to the corresponding employee ID. Restart the server after configuring SSO. SSO mode requires a mapped active employee and disables the fictional profile picker. Keep the secrets file local. [Streamlit authentication guide](https://docs.streamlit.io/develop/concepts/connections/authentication)

## Team responsibilities and evidence

- **Sanchayata** — model adapters, prompts, validation, LangGraph, CLI and shared integration.
- **Nischal** — seed data, shared SQLite schema, evaluator and metrics.
- **Vamsi** — office tools, safe writes, V04 recovery and calendar export.
- **Aishwarya** — checkpoints, employee memory, Streamlit and report coordination.

[Walkthrough and commands](docs/reproducibility.md) · [Design and task explanations](docs/design.md) · [Verification and open submission checks](docs/verification.md)
