# A04 retrieval comparison (k=3, 8 labelled queries, EMP101, today 2026-12-06)

| Strategy | Hit@1 | Hit@3 | MRR | Avg context tokens |
|---|---|---|---|---|
| recency | 0.125 | 0.375 | 0.229 | 53.0 |
| relevance | 1.0 | 1.0 | 1.0 | 21.1 |

| Strategy | Query | Rank of expected event |
|---|---|---|
| recency | Book the same room as our design review | missed |
| recency | Is the Hampi projector I reported fixed? | missed |
| recency | I need the whiteboard room again for sprint planning | 3 |
| recency | What happened with the all-hands booking? | missed |
| recency | Set up another QA sync like last time | missed |
| recency | Book a small room for a vendor call | 2 |
| recency | Any news on the cold AC complaint? | 1 |
| recency | Book a small room for a 1:1 with a new joiner | missed |
| relevance | Book the same room as our design review | 1 |
| relevance | Is the Hampi projector I reported fixed? | 1 |
| relevance | I need the whiteboard room again for sprint planning | 1 |
| relevance | What happened with the all-hands booking? | 1 |
| relevance | Set up another QA sync like last time | 1 |
| relevance | Book a small room for a vendor call | 1 |
| relevance | Any news on the cold AC complaint? | 1 |
| relevance | Book a small room for a 1:1 with a new joiner | 1 |
