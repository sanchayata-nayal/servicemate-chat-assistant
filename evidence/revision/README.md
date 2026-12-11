# Revised submission evidence

Group 111, variant V04, uploader 2025AA05965.

## Source and report

The 169 tracked files were copied from the corrected working checkout based on the local `assignment-1` commit `1d09310e79e1f9bcbb7da1a6082a4529b6d9196a`. The snapshot includes 17 changed tracked files. `source-sha256.txt` identifies every tracked file in this snapshot. Its SHA-256 is `19065209bd071fd9bc4cc7de635a541920baffed011e6988e0a43092ef007f16`. The GitHub tag identifies the original revision.

The supplied updated PDF had 10 pages. The packaged copy restores 11 clickable links from its matching Word document. Page 8's reference labelled Figure A7 opens the restart evidence in Figure A3 on page 9. The PDF body and appearance are preserved. This package records the Stream destination from the report. Faculty playback permissions require verification with a faculty account.

## Evidence for the report and the corrected source

The original `logs/SHIP-*.jsonl`, prompt-cap and context logs, and original `evidence/` materials support the report's historical results. The 18 rated replies on page 8 come from `SHIP-REACT-V12`; `evidence/release/reply_quality.csv` records those ratings. The corrected TC30 reply identifies the failed maintenance action. Archived hosted counts and costs were recalculated without calling the providers again.

| Check | Corrected-source result | Evidence |
| --- | --- | --- |
| Automated suite | 205 passed | [pytest](pytest.txt) |
| Frozen suite, revision 1.3 | Fixed 33, ReAct 33 and tools 26 applicable passes, with all 36 distinct cases covered | [Fixed](results/AFTER-FIX-FIXED.json), [ReAct](results/AFTER-FIX-REACT.json), [tools](results/AFTER-FIX-TOOLS.json) |
| ReAct random stress run | 290 applicable passes, 3 cutoffs and 84/427 injected failures | [agent](results/AFTER-FIX-RANDOM-AGENT.json) |
| Tool random stress run | 210 applicable passes, 3 cutoffs and 73/359 injected failures | [tools](results/AFTER-FIX-RANDOM-TOOLS.json) |
| Collision, process restart and context budget | Baseline and ReAct collision reproduced, five restart phases passed, compact context preserved all five booking fields under pressure | [collision](collision.txt), [restart](restart.txt), [context](context.txt) |
| Memory strategies | Retrieval ranked 8/8 target notes first, and structured short-term state retained 8/8 facts | [retrieval](memory-visits/retrieval_comparison.md), [short-term](short-term/short_term_comparison.md) |
| CLI and fixture | One two-hour booking after action-specific approval. All four regenerated fixture CSVs match | [CLI](cli.txt), [fixture](fixture.txt) |

The `logs/AFTER-FIX-*.jsonl` files are the original corrected-source run logs. Revision result JSON retains the recorded data and uses repository-relative log paths. Revision 1.3 preserves the existing requests and fixture while asserting the committed slot and actual retry counts. The random benchmarks skip cases that require a scripted failure sequence.

Follow [the run guide](../../docs/reproducibility.md) from the repository root to replay the cases. Use a new run ID for each replay.
