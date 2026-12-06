# Build and explain ServiceMate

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

## 2 · Start with the smallest pipeline check

~~~powershell
& $sm -m scripts.smoke_models --out logs/local
& $sm -m scripts.smoke_models --malformed --out logs/local
& $sm -m pytest -q tests/test_models.py tests/test_conversation_schema.py
~~~

Predict what happens before running each command. The valid mock emits the five smoke fields. The malformed mock returns a text reply that JSON cannot parse. A scripted timeout in the tests has no reply text. In your own example, compare numeric capacity 8 with string "8" and explain which layer catches it.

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

Say yes. Check the booking ID displayed. A second yes creates no extra row. In a fresh fixture, say no and verify no new row. Try a changed time before approval and check that the next proposal has a new ID. In Streamlit, test Resume chat, New visit, and the Cancel button in Bookings & tickets. The cancellation must first appear in Chat as a proposal.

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

## 5 · Reproduce the hosted comparisons

~~~powershell
& $sm -m evaluation.conversation_experiments --provider cloudflare --run-prefix REVIEW-LIVE
& $sm -m evaluation.conversation_experiments --provider gemini --model-id gemini-3.5-flash-lite --run-prefix REVIEW-LIVE --sections models
& $sm -m evaluation.report logs/REVIEW-LIVE-cloudflare-models.jsonl
& $sm -m evaluation.cost --model "@cf/openai/gpt-oss-20b" --log logs/REVIEW-LIVE-cloudflare-policy-model.jsonl --after logs/REVIEW-LIVE-cloudflare-policy-direct.jsonl
~~~

The experiment records a small paired hosted workload. The five prompt cases are first turns from the frozen suite, the model workload is three complete cases, and the direct-policy workload is two paired questions. The token-cap trial uses TC06. Report those sample sizes and avoid generalizing to unseen conversations. The Gemini experiment can pace calls and omits that wait from measured provider latency. An outage is a measured provider outcome. It does not imply that the model misunderstood the prompt.

## 6 · Prepare your evidence and demo

1. Explain why a room choice is deterministic in the tool layer and how a changed constraint can steer the ReAct search.
2. Show the exact proposal before writing, resume it after restart, then show the completed row and ID.
3. Use **Book a room → Find rooms** in a new chat. The default **Fails once, then recovers** preset makes the first office-tool attempt fail in that chat. Show the retry status as it happens, then expand **Tool activity** for the recorded attempts. In **My account → Settings → Office system**, choose **Down (3 failures)** and repeat in a new chat to show the cutoff. Mark these as simulated office-tool faults in the report.
4. In Prayogshala rerun confirmation, recovery and memory after restart. Save the terminal or app captures with the revision and run ID.
5. Link your commits, the comparison you ran and the review you gave. Include what the AI coding assistant contributed and what you verified. For the Microsoft Stream segment, demonstrate one decision and one problem you solved with the team.
6. Coordinate report assembly and check the current LMS cutoff. Verify the final assignment-1 tag, faculty access, report, video link and final ZIP after the team approves the submission revision.

The first useful manual review is to trace the TC12 booking and then change it to an occupied room. Explain where the route changes, why the original approval cannot follow a new room, and how you know SQLite actually changed.
