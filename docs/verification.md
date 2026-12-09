# Verification

The v1.2 fixture uses weekday bookings from 09:00 to 18:00 IST. Fixed and ReAct use the offline model for the full suite. The hosted runs use smaller paired samples. The run IDs below identify the original JSONL files. See [replay commands](reproducibility.md) and the [log format](data_and_evaluation.md#5-event-log).

## Conversation and tools

| Run ID | Passed | Skipped | User turns | Tool calls |
| --- | ---: | ---: | ---: | ---: |
| `SHIP-FIXED-V12` | 33 | 3 | 59 | 42 |
| `SHIP-REACT-V12` | 33 | 3 | 59 | 42 |
| `SHIP-TOOLS-V12` | 26 | 10 | | 38 |

TC25, TC26 and TC31 run at the tool layer. Together the assistant and tool runs cover all 36 cases.

In `SHIP-COLLISION-V12-fixed` and `SHIP-COLLISION-V12-react`, another employee takes the slot after the assistant offers it. The fixed flow stops with no new booking after two turns. ReAct offers an alternative and books it after fresh approval on the third turn.

`SHIP-RESTART-V12` checks that the same proposal survives a restart. The fixture has 200 bookings before approval and 201 after approval and replay. The final process checks that a forgotten preference stays absent. The Streamlit tests also verify that the cancellation shortcut opens a proposal before changing the booking.

## Prompts and token limits

On Workers AI GPT-OSS 20B, both prompts passed 4 of 5 frozen first turns. V1 missed the maintenance room in TC06. V2 recovered that room and missed the explicit headcount in TC07. The paired prompt logs are `SHIP-V12-cloudflare-prompt-v1` and `SHIP-V12-cloudflare-prompt-v2`.

| Output cap | Valid outputs | Exact passes | Mean output tokens |
| --- | ---: | ---: | ---: |
| 160 | 14/15 | 11/15 | 86.5 |
| 1,200 | 15/15 | 12/15 | 90.0 |

`CAP-20261207-cloudflare-caps` repeats each of the five inputs three times per cap. The 1,200-token cap stays the default.

In `CONTEXT-20261207`, compact input and full history both complete the booking after a short conversation. After 40 policy turns, compact input stays under the 3,200-token estimate, preserves all five booking fields and writes one booking. Full history exceeds the budget and writes none.

## Hosted models and cost

| Model | Cases passed | Input tokens | Output tokens | Median provider call | Estimated monthly cost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cloudflare GPT-OSS 20B | 3/3 | 2,299 | 307 | 2.21 s | $0.49 |
| Gemini 3.5 Flash-Lite | 3/3 | 2,335 | 271 | 0.88 s | $1.21 |

The paired logs are `SHIP-V12-cloudflare-models` and `SHIP-V12-gemini-models`. The sample covers TC02, TC06 and TC12. Monthly estimates use 120 conversations per working day and 22 working days, with rates from `evaluation/pricing.json`.

The direct-policy comparison answered the same two questions with both routes. Model routing used two calls and took 982 ms at the median. Direct routing used zero model calls and took 16 ms. The projected model charge falls from $0.42 to $0.00 for the policy-only workload. Source runs are `SHIP-V12-cloudflare-policy-model` and `SHIP-V12-cloudflare-policy-direct`.
