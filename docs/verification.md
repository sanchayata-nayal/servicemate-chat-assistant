# Verification

The v1.2 fixture uses weekday bookings from 09:00 to 18:00 IST. Fixed and ReAct use the offline model for the full suite. The hosted runs use smaller paired samples. See the [original evidence index](../logs/README.md), [replay commands](reproducibility.md) and [log format](data_and_evaluation.md#5-event-log).

## Conversation and tools

| Run ID | Passed | Skipped | User turns | Tool calls |
| --- | ---: | ---: | ---: | ---: |
| [SHIP-FIXED-V12](../logs/SHIP-FIXED-V12.jsonl) | 33 | 3 | 59 | 42 |
| [SHIP-REACT-V12](../logs/SHIP-REACT-V12.jsonl) | 33 | 3 | 59 | 42 |
| [SHIP-TOOLS-V12](../logs/SHIP-TOOLS-V12.jsonl) | 26 | 10 | | 38 |

TC25, TC26 and TC31 run at the tool layer. Together the assistant and tool runs cover all 36 cases.

Another employee takes the slot after the assistant offers it. The fixed flow stops with no new booking after two turns. ReAct offers an alternative and books it after fresh approval on the third turn. [Fixed trace](../logs/SHIP-COLLISION-V12-fixed.jsonl), [ReAct trace](../logs/SHIP-COLLISION-V12-react.jsonl).

The restart check keeps the same proposal. The fixture has 200 bookings before approval and 201 after approval and replay. The final process checks that a forgotten preference stays absent. The Streamlit tests also verify that the cancellation shortcut opens a proposal before changing the booking. [Restart trace](../logs/SHIP-RESTART-V12.jsonl).

The scripted demo covers extraction repair, a successful booking retry, and the cutoff after three failures. The seeded random run records 73 temporary failures in 359 attempts and three circuit openings. [Scripted demo](../logs/SHIP-DEMO-V12.jsonl), [random-failure run](../logs/SHIP-RANDOM-V12.jsonl).

## Prompts and token limits

On Workers AI GPT-OSS 20B, both prompts passed 4 of 5 frozen first turns. V1 missed the maintenance room in TC06. V2 recovered that room and missed the explicit headcount in TC07. [V1 prompt run](../logs/SHIP-V12-cloudflare-prompt-v1.jsonl), [V2 prompt run](../logs/SHIP-V12-cloudflare-prompt-v2.jsonl).

| Output cap | Valid outputs | Exact passes | Mean output tokens |
| --- | ---: | ---: | ---: |
| 160 | 14/15 | 11/15 | 86.5 |
| 1,200 | 15/15 | 12/15 | 90.0 |

The cap experiment repeats each of the five inputs three times per cap. The 1,200-token cap stays the default. [Paired cap trials](../logs/CAP-20261207-cloudflare-caps.jsonl).

Compact input and full history both complete the booking after a short conversation. After 40 policy turns, compact input stays under the 3,200-token estimate, preserves all five booking fields and writes one booking. Full history exceeds the budget and writes none. [Context-budget comparison](../logs/CONTEXT-20261207.jsonl).

## Hosted models and cost

| Model | Cases passed | Input tokens | Output tokens | Median provider call | Estimated monthly cost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cloudflare GPT-OSS 20B | 3/3 | 2,299 | 307 | 2.21 s | $0.49 |
| Gemini 3.5 Flash-Lite | 3/3 | 2,335 | 271 | 0.88 s | $1.21 |

The sample covers TC02, TC06 and TC12. Monthly estimates use 120 conversations per working day and 22 working days, with rates from [`evaluation/pricing.json`](../evaluation/pricing.json). [Cloudflare run](../logs/SHIP-V12-cloudflare-models.jsonl), [Gemini run](../logs/SHIP-V12-gemini-models.jsonl).

The direct-policy comparison answered the same two questions with both routes. Model routing used two calls and took 982 ms at the median. Direct routing used zero model calls and took 16 ms. The projected model charge falls from $0.42 to $0.00 for the policy-only workload. [Model route](../logs/SHIP-V12-cloudflare-policy-model.jsonl), [direct route](../logs/SHIP-V12-cloudflare-policy-direct.jsonl).

## Reply quality

The scoring sheet covers 18 sampled replies from the ReAct run. [Scoring sheet](../evidence/release/reply_quality.csv), [score summary](../evidence/release/reply_quality_summary.md).
