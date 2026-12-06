# Verification and handoff

The recorded measurements use synthetic data and the frozen plan v1.1. The fixed and ReAct runs use the deterministic offline model. The hosted runs are labelled separately. Use the JSONL links as original evidence and rerun with a new ID. The meeting-hours discrepancy with the later study kit remains an open team decision. The benchmark uses the merged 08:00–20:00 tool contract.

## Integration evidence

| Run | Passed | Skipped | User turns | Model interface calls | Tool calls | Attempt events |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Fixed](../logs/MIMI-FIXED-V11.jsonl) | 33 | 3 | 59 | 33 offline | 42 | 48 |
| [ReAct](../logs/MIMI-REACT-V11.jsonl) | 33 | 3 | 59 | 33 offline | 42 | 48 |
| [Tools](../logs/MIMI-TOOLS-V11.jsonl) | 26 | 10 | — | 0 | See log | See log |

The fixed and ReAct runs tie on this workload. The tool pass covers the three internal-only cases, TC25, TC26 and TC31, that the conversation runner skips.

A controlled race produced a difference. EMP102 took the proposed slot after EMP101 saw the offer. [Fixed](../logs/MIMI-COLLISION-V11-fixed.jsonl) stopped after the conflict, with zero new bookings for EMP101 and two turns. [ReAct](../logs/MIMI-COLLISION-V11-react.jsonl) checked another eligible room, showed a new proposal and wrote one booking after a fresh yes. It used three turns and four tool calls. Fixed used two tool calls. The quicker exit is appropriate when an alternate cannot be authorised or the user wants to end after a conflict.

The [fresh-process trace](../logs/MIMI-RESTART-V11.jsonl) passed five phases. The same proposal and action ID survived restart. Approval increased the seed from 200 to 201 rows with eight attendees on the confirmed booking. Replay kept 201. Later dated visits updated and forgot a preference, and the final process verified it remained absent.

The integrated Streamlit regression exercises a booking and the Bookings & tickets cancellation shortcut. The starting 200 rows stayed unchanged while waiting. Approving the booking increased the count by one. Clicking Cancel left the row confirmed and displayed the pending cancellation. Only the subsequent yes changed its status.

## Prompting and generation settings

Workers AI GPT-OSS 20B used an output cap of 1,200 and low reasoning. Each prompt saw the same five frozen first turns. An exact case pass requires valid structured output, the expected intents, the annotated explicit slots, and the expected missing fields.

| Run | Valid outputs | Intent matches | Annotated slots correct | Exact cases |
| --- | ---: | ---: | ---: | ---: |
| [V1 instructions](../logs/MIMI-CONTROL-20261206-cloudflare-prompt-v1.jsonl) | 3/5 | 3/5 | 13/20 | 3/5 |
| [V2 with examples](../logs/MIMI-CONTROL-20261206-cloudflare-prompt-v2.jsonl) | 5/5 | 5/5 | 19/20 | 4/5 |

For the missing-detail cases TC01–TC02, V1 passed 1/2 and V2 passed 2/2. For the compound cases TC06–TC07, V1 passed 2/2 and V2 passed 1/2. V1's two failures were timeouts. V2 preserved both TC07 intents but dropped the explicit headcount. The pooled increase therefore includes provider availability and does not isolate a prompt effect by itself.

An [earlier V2 draft](../evaluation/results/MIMI-20261206-cloudflare-models.json) classified TC02, “I need a meeting room,” as an availability check. The revision added the rule that this phrasing starts a booking and leaves missing fields absent. The [revised prompt trial](../logs/MIMI-CONTROL-20261206-cloudflare-prompt-v2.jsonl) classified it as booking and reported the missing headcount. This is a concrete before-and-after example, with one sample in each configuration.

The independent [160-token-cap trial](../logs/MIMI-CONTROL-20261206-cloudflare-cap-160.jsonl) repeated TC06 with V2 and low reasoning. It passed and used 140 reported output tokens. The 1,200 cap used 134 on the matching case. Both passed. This single trial shows the tighter cap was sufficient once and does not establish a token saving. Keep the tested 1,200 default for the mixed workload.

## Hosted model comparison and lifecycle

Both models saw TC02, TC06 and TC12, with V2, low reasoning, a 1,200 cap, prompt-only extraction, the same validator and the same fixture. Compare provider-call latency rather than the benchmark's quota pacing.

| Run | Outcome | Calls | Input tokens | Output tokens | Median provider call | Paid estimate per 2,640 conversations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Cloudflare GPT-OSS 20B](../logs/MIMI-CONTROL-20261206-cloudflare-models.jsonl) | 3/3 | 3 | 2,299 | 308 | 1.19 s | $0.49 |
| [Gemini 3.5 Flash-Lite](../logs/MIMI-CONTROL-20261206-gemini-models.jsonl) | 3/3 | 3 | 2,335 | 309 | 0.97 s | $1.30 |

Cloudflare cost less in the assumed workload. Flash-Lite had lower observed median latency. The three-case sample is too small for a general reliability ranking. Either hosted model can be used for a repeat demonstration. Prefer the offline model for a demo that must run without network access.

The original [Gemini 3.6 smoke](../logs/R20261206T003628-5523b4-smoke-gemini.jsonl) passed. Later Gemini 3.6 calls hit HTTP 504 or a client timeout. The interrupted [prompt run](../logs/MIMI-20261206-gemini-prompt-v1.jsonl) and [structured probe](../logs/MIMI-GEMINI-STRUCTURED-20261206.jsonl) preserve those outcomes. The paired measurement used the explicit Gemini 3.5 Flash-Lite fallback. An [earlier Cloudflare run](../logs/MIMI-20261206-cloudflare-models.jsonl) also includes a transport failure. Use the completed paired workload for the cost table and include the earlier runs in failure analysis.

In [Cloudflare TC12](../logs/MIMI-CONTROL-20261206-cloudflare-models.jsonl), one extraction used 768 input and 92 output tokens. The app planned the fixed booking, read availability, and returned the exact proposal. After yes it executed one write and returned booking ID BK-3c6cb053d37b42c38fb1df5b9a9b7f0d. The matching SQLite row was Kaveri, 15 December 2026, 15:00–17:00, eight attendees, CONFIRMED. The tool, confirmation and reply required no provider tokens.

The cost assumptions are 120 conversations per working day and 22 working days. Use the observed mean input and output tokens separately and multiply each by its per-million price. The estimates are paid equivalents. The billing dashboard would be required to state actual spend. [Published Cloudflare rates](https://developers.cloudflare.com/workers-ai/models/gpt-oss-20b/) · [Published Gemini rates](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite)

## Direct policy optimisation

Both questions passed with the same reply in [model routing](../logs/MIMI-CONTROL-20261206-cloudflare-policy-model.jsonl) and [direct routing](../logs/MIMI-CONTROL-20261206-cloudflare-policy-direct.jsonl). The baseline made two model calls, using 1,500 input and 56 output tokens. The direct route made zero model calls. Median wall time was 4,264.6 ms with model routing and 12.9 ms direct. If the entire 2,640-conversation workload consisted of these policy questions, the model charge projection would drop from $0.42 to $0.00. For a mixed workload, apply that saving only to the policy category.

## Review notes for Aishwarya's memory and demo PR

Reviewed the interfaces and integration from [PR #2](https://github.com/sanchayata-nayal/servicemate-chat-assistant/pull/2) during this work.

1. The original Bookings & tickets shortcut recorded approval directly on click. That could bypass the main confirmation flow. It now sends a cancellation request through ConversationService. The integrated Streamlit test verifies the status before and after yes.
2. A pending proposal needs a stable ID across processes. The integrated five-phase restart trace keeps the proposal on the employee's thread and verifies no duplicate booking after replay.
3. TC33's written rule accepted a suitable VC room but v1.0 asserted Krishna specifically. V1.1 checks that eligibility and the approved headcount in the saved row. The integration also fixed the booking write that had been storing the default one attendee.

These notes document the technical review performed with AI assistance. Mimi should independently review the findings and record her human peer review in GitHub. Aishwarya should review the integration branch and keep her own contribution evidence.

## Course submission checks

- Run the required confirmation, recovery and memory captures in BITS Prayogshala and retain the real run IDs. The evidence linked here was generated locally.
- Verify the current LMS deadline, resolve the booking-hours decision, and agree the final submission revision with the team.
- Add the final scoring sample, report PDF, human reviews, equal video segments and faculty access checks. Tag the approved revision assignment-1 and verify the ZIP before submission.
