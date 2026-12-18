# BM25 + Reranker Joint Evaluation

This artifact records job `5423368`, which re-ranked the frozen candidates
from the real ParadeDB BM25 formal evaluation with the local
`BAAI/bge-reranker-v2-m3` FlagEmbedding model.

| Field | Value |
|---|---:|
| Candidate backend | ParadeDB `pg_search` BM25 |
| Reranker | FlagEmbedding `BAAI/bge-reranker-v2-m3` |
| Queries | 435 |
| Candidate top-k | 8 |
| Output top-k | 5 |
| BM25 Recall@5 | 0.954023 |
| BM25 + reranker Recall@5 | 0.951724 |
| BM25 MRR@5 | 0.863065 |
| BM25 + reranker MRR@5 | 0.652375 |
| BM25 mean latency | 51.68 ms |
| BM25 + reranker mean latency | 1,920.06 ms |
| Total pipeline mean latency | 1,971.74 ms |
| Total pipeline P95 latency | 3,446.06 ms |

This is a frozen-candidate replay: BM25 candidate generation and reranking
are both real, while the replay keeps candidate-generation effects separate
from reranker effects. The result is a diagnostic baseline rather than a
claimed quality improvement. The reranker needs score calibration, candidate
size and model/field tuning before being promoted to the default route.
