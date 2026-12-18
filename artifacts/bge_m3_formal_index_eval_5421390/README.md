# BGE-M3 Formal Retrieval Strategy Comparison

Job: `5421390`

The job imported the formal FBBP snapshot into one live PostgreSQL + pgvector instance before evaluating all strategies. The dataset contained 90,556 records: 86,564 raw records, 1,996 protein cards, and 1,996 interaction cards.

The evaluation set contains 12 deterministic queries derived from interaction cards. It is a template-grounded regression check, not an independent human challenge set.

| Strategy | Recall@5 | MRR@5 | Mean retrieval latency |
| --- | ---: | ---: | ---: |
| Dense BGE-M3 | 0.416667 | 0.416667 | 10.59 ms |
| PostgreSQL FTS | 0.250000 | 0.104167 | 1886.87 ms |
| Weighted hybrid + FTS | 1.000000 | 0.958333 | 1642.22 ms |
| RRF hybrid + FTS | 1.000000 | 1.000000 | 1641.10 ms |

The FTS query builder was updated to extract domain-bearing tokens and combine them with OR semantics. This avoids requiring every word in a natural-language request to occur in the same document. The result demonstrates that lexical/entity signals are useful for structured IDs, while the current FTS path still needs latency optimization before production use.

The numbers are stored in `bge_m3_formal_index_summary.json`; per-query rankings are stored in `bge_m3_formal_index_details.jsonl`.
