# Original evaluation evidence

These JSONL files are the original runs cited in the assignment report. The [verification page](../docs/verification.md) explains the results, and the [run guide](../docs/reproducibility.md) shows how to reproduce them.

| Evidence | Original files |
| --- | --- |
| Frozen suite | [Fixed](SHIP-FIXED-V12.jsonl), [ReAct](SHIP-REACT-V12.jsonl), [tools](SHIP-TOOLS-V12.jsonl) |
| Slot collision | [Fixed](SHIP-COLLISION-V12-fixed.jsonl), [ReAct](SHIP-COLLISION-V12-react.jsonl) |
| Approval across restart and memory | [Restart](SHIP-RESTART-V12.jsonl) |
| Extraction repair and V04 | [Scripted trial](SHIP-DEMO-V12.jsonl), [seeded random failures](SHIP-RANDOM-V12.jsonl) |
| Prompt and token limits | [V1](SHIP-V12-cloudflare-prompt-v1.jsonl), [V2](SHIP-V12-cloudflare-prompt-v2.jsonl), [output caps](CAP-20261207-cloudflare-caps.jsonl), [context budget](CONTEXT-20261207.jsonl) |
| Hosted models and policy optimisation | [Cloudflare](SHIP-V12-cloudflare-models.jsonl), [Gemini](SHIP-V12-gemini-models.jsonl), [model policy route](SHIP-V12-cloudflare-policy-model.jsonl), [direct policy route](SHIP-V12-cloudflare-policy-direct.jsonl) |
| Reply quality | [Scoring sheet](../evidence/release/reply_quality.csv), [summary](../evidence/release/reply_quality_summary.md) |

Validate a trace from the repository root with `python -m servicemate.event_log verify logs/SHIP-REACT-V12.jsonl`. Use a fresh run ID for each replay.
