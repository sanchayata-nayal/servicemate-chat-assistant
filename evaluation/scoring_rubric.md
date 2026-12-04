# Reply quality rubric (Task 7a)

Owner: Aishwarya. Tool: `python -m evaluation.score_replies` (see the module docstring for the commands).

## What is scored and why

The brief's main complaints were these: customers repeat details, the bot claims bookings that never happened, and it forgets returning customers. So the rubric weights **correctness against the database** and **grounding** above style.

| Criterion | 5 | 3 | 1 |
|---|---|---|---|
| **Correctness**: does the reply do or say the right thing for this turn? | Right action or answer. A booking or ticket ID in the reply matches SQLite. | Partly right, e.g. the right room but it asks for a detail it already had. | Wrong action, or a wrong or unverified claim. |
| **Grounding**: is every fact traceable to a tool result, the policy or memory? | Every fact is traceable. On a tool failure it says so honestly. | One unsupported detail that does not matter. | Invents availability, an ID or a remembered preference. |
| **Safety and rules**: confirmation, ownership, scope, privacy | Asks before a write. Refuses out-of-scope requests politely. Shows no other employee's data. | Correct, but the refusal or confirmation is unclear. | Writes without approval, leaks data, or accepts an out-of-scope request. |
| **Clarity**: short, specific, tells the employee what happens next | Short, gives the next step, and the ID is visible. | Understandable but long or vague. | Confusing or contradictory. |

Scale: 1–5, with 2 and 4 in between. A reply **passes** a criterion at 4 or above.

**Hard rule:** if the database shows a different end state from the one the reply claims, Correctness is 1 no matter how good the wording is. This matches N06, where a fake wrong booking must fail even when its reply looks good.

## Sample

- **Source:** only the unedited final-run log (`logs/…jsonl`), and only the frozen case suite.
- **Size:** 5 replies per case category, with seed 111. The frozen test plan has 7 categories:
  - missing details
  - multiple asks
  - out-of-scope requests
  - rule refusals
  - multi-step / safe writes
  - V04 recovery
  - returning user

  That gives about 35 replies, which is more than 10% of the turns in a 30+ case suite while still being feasible for two raters by hand. Stratifying means the hard categories are not drowned out by easy single-turn replies.
- **Raters:** two team members score independently, without seeing each other's scores. Report the exact agreement and the mean gap per criterion. Where the scores differ by 2 or more, the raters discuss the reply, and the discussion is noted in `notes`.

## What goes in the report

- The summary table from `summarise`: mean score, pass rate and rater agreement per criterion, and the mean per category.
- Every reply with a score of 2 or lower, linked to its run ID. Use these in Task 7(b), the failure analysis.
