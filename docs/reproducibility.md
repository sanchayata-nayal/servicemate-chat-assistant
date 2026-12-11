# Run and verify ServiceMate

Run commands from the repo root in PowerShell. Before live calls, check the configured account's quota. All examples use fabricated campus records.

## 1 · Set up

~~~powershell
git status --short --branch
python -m venv .venv
$sm = ".\.venv\Scripts\python.exe"
& $sm -m pip install -r requirements.txt
& $sm -m pytest -q
$env:SERVICEMATE_DB = Join-Path $env:TEMP "servicemate-office-$PID.db"
$env:SERVICEMATE_MEMORY_DB = Join-Path $env:TEMP "servicemate-memory-$PID.db"
& $sm -m servicemate.database.loader --db $env:SERVICEMATE_DB
~~~

Use Python 3.12 and reuse an existing virtual environment if present. The loader should report 200 starting booking rows. Use a new filename or an isolated evaluator workspace for each independent run.

## 2. Check model extraction

~~~powershell
& $sm -m scripts.smoke_models --out logs/local
& $sm -m scripts.smoke_models --malformed --out logs/local
& $sm -m pytest -q tests/test_models.py tests/test_conversation_schema.py
~~~

The smoke checks cover valid and malformed replies. The tests also cover provider timeouts and schema validation.

For one real request per provider, copy .env.example to .env only when .env is absent and fill the blank credentials locally. The two following commands use network access and write original metadata logs.

~~~powershell
& $sm -m scripts.smoke_models --provider gemini
& $sm -m scripts.smoke_models --provider cloudflare
~~~

## 3 · Run the integrated assistant

~~~powershell
& $sm main.py --provider mock --mode fixed --failure-mode off
& $sm -m streamlit run app.py
~~~

Start a visit for EMP101. Ask for desk hours and then ask for the smallest room for eight with VC on 15 December 2026 from 15:00 to 17:00 IST. The CLI demo requires a future slot on your actual clock. Use the frozen evaluator commands below for the same case after that date.

Stop after the proposal and copy the conversation ID. Restart using the same memory and office paths, employee and ID.

~~~powershell
& $sm main.py --provider mock --mode fixed --failure-mode off --resume YOUR_CONVERSATION_ID
~~~

Say yes. Check the booking ID displayed. A second yes creates no extra row. In a fresh fixture, say no and verify no new row. Changing the time before approval creates a new proposal ID. In Streamlit, use **History** to resume a conversation, **New chat** to start a fresh one and **Request cancellation** in **Bookings & tickets** to open a cancellation proposal.

For the unreliable backend, the CLI default is random at 20%. Use --failure-mode once or down for controlled demos. Streamlit has equivalent selectable modes. To demonstrate three failed write attempts specifically, use the frozen TC28 runner: a global Outage setting can stop an earlier availability lookup.

## 4 · Reproduce the full offline cases

~~~powershell
$env:SERVICEMATE_PROVIDER = "mock"
$env:SERVICEMATE_PROMPT = "v2"
$env:SERVICEMATE_MODE = "fixed"
& $sm -m evaluation.run --adapter servicemate.agent.eval_adapter:AgentAdapter --run-id REVIEW-FIXED
$env:SERVICEMATE_MODE = "react"
& $sm -m evaluation.run --adapter servicemate.agent.eval_adapter:AgentAdapter --run-id REVIEW-REACT
& $sm -m evaluation.run --run-id REVIEW-TOOLS
& $sm -m evaluation.compare_orchestration --run-prefix REVIEW-COLLISION
& $sm -m evaluation.verify_restart --run-id REVIEW-RESTART
& $sm -m servicemate.event_log verify logs/REVIEW-REACT.jsonl
~~~

Use fresh run IDs every time. The agent runs cover 33 conversational cases. Three cases exercise internal tool contracts directly and are scored in the tools run. For a quick replay, append --cases TC12,TC27,TC28. Use --real-sleep when timing retries. The evaluator pins the case date and starts independent cases from the same seed.

Plan revision 1.3 keeps the original requests and fixture. It also checks the committed slot in TC12 and verifies the actual tool outcomes and attempt counts in TC27–TC30. With --failure-mode random, both adapters skip cases that require a scripted fault sequence. The conversation runner reports random cutoffs and checks the reply, the cutoff and the database changes against the observed receipts.

## 5. Reproduce the model and context comparisons

~~~powershell
& $sm -m evaluation.conversation_experiments --provider cloudflare --run-prefix REVIEW-LIVE
& $sm -m evaluation.conversation_experiments --provider gemini --model-id gemini-3.5-flash-lite --run-prefix REVIEW-LIVE --sections models
& $sm -m evaluation.conversation_experiments --provider cloudflare --run-prefix REVIEW-CAPS --sections caps
& $sm -m evaluation.compare_context --log logs/REVIEW-CONTEXT.jsonl
& $sm -m evaluation.report logs/REVIEW-LIVE-cloudflare-models.jsonl
& $sm -m evaluation.cost --model "@cf/openai/gpt-oss-20b" --log logs/REVIEW-LIVE-cloudflare-policy-model.jsonl --after logs/REVIEW-LIVE-cloudflare-policy-direct.jsonl
~~~

The cap experiment runs each of five frozen first turns three times per setting. The context experiment uses the offline model to compare compact input and full history with the same budget.

## 6 · Prepare your evidence and demo

1. Explain why a room choice is deterministic in the tool layer and how a changed constraint can steer the ReAct search.
2. Show the exact proposal before writing, resume it after restart, then show the completed row and ID.
3. Use **Book a room → Find rooms** in a new chat. The default **Fails once, then recovers** preset makes the first office-tool attempt fail in that chat. Show the retry status as it happens, then expand **Tool activity** for the recorded attempts. In **My account → Settings → Office system**, choose **Down (3 failures)** and repeat in a new chat to show the cutoff. Mark these as simulated office-tool faults in the report.
4. In Prayogshala rerun confirmation, recovery and memory after restart. Save the terminal or app captures with the revision and run ID.
5. Link your commits, experiment and review in the report. Document any assistance and what you verified. In the recording, explain one design decision and one problem you solved.
6. Coordinate report assembly and check the current LMS cutoff. Verify the final assignment-1 tag, faculty access, report, video link and final ZIP after the team approves the submission revision.
