# ParadeDB BM25 Formal Evaluation

This artifact records job `5422368`, which ran the real PostgreSQL `pg_search`
extension (`0.23.5`) over the FBBP formal snapshot.

| Field | Value |
|---|---:|
| Backend | ParadeDB `pg_search` BM25 |
| PostgreSQL | 16.14 |
| Document rows | 90,556 |
| Interaction cards | 1,996 |
| Natural-language queries | 435 |
| Recall@5 | 0.954023 |
| MRR@5 | 0.863065 |
| Mean retrieval latency | 51.68 ms |
| P95 retrieval latency | 77.25 ms |
| Import + BM25 index build | 4,940.90 ms |

The challenge queries are deterministically derived from unique canonical-name,
organism, and scaffold fields in the formal interaction cards. They omit the
interaction ID, so this is a large snapshot-derived regression challenge. It
is not an independently authored human holdout set.

The query path uses ParadeDB's native `USING bm25` index, the `@@@` search
operator, and `pdb.score(id)` ordering. The raw extension probe is kept in
`pg_search_probe.txt`; the full per-query records are in
`paradedb_bm25_formal_details.jsonl`.
