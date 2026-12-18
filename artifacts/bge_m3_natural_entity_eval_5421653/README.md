# Natural Entity Retrieval Challenge

Job: `5421653`

This run used the same formal snapshot and one live PostgreSQL + pgvector database. It evaluated 435 interaction cards whose canonical name and organism pair were unique. The generated requests omitted `INT-xxxxx` identifiers, so the evaluation did not use the exact interaction-id filter.

| Strategy | Recall@5 | MRR@5 | Mean retrieval latency |
| --- | ---: | ---: | ---: |
| Dense BGE-M3 | 0.549425 | 0.301637 | 11.22 ms |
| PostgreSQL FTS | 0.682759 | 0.422151 | 12.35 ms |
| Weighted hybrid + FTS | 0.862069 | 0.404117 | 23.94 ms |
| RRF hybrid + FTS | 0.862069 | 0.423544 | 23.94 ms |

The FTS path recognizes protein and organism phrases and uses phrase conjunction for the natural entity request. This reduced the prior 8.2-second hybrid path to 23.94 ms on the same evaluation suite. The challenge is deterministic and derived from formal cards; it is a regression challenge rather than an independently authored human benchmark.
