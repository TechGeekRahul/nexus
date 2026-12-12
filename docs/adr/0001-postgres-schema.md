# ADR 0001: Postgres schema choices

The relational tables follow the v1 data model. A few storage details are not spelled out there.

## Identifiers

Primary keys are UUIDs generated in Postgres with `gen_random_uuid()`. Ingestion inserts rows from more than one process, and UUIDs avoid a shared sequence. `decision_participants` uses `(decision_id, person_id, role)` because one person can hold more than one role on a decision. `sync_cursors` uses `(source_id, stream)`. `decision_evidence` has its own id: a decision can cite the same document more than once, so the row needs an identity the column list does not provide.

`orgs` is the tenant root. Every other table has `org_id`, including the junction tables.

## Embeddings

`chunks.embedding` is `vector(768)`. The default `nexus-embed` model is `ollama/nomic-embed-text`, which returns 768 dimensions, and an HNSW index cannot be built on an unbounded `vector`. The index uses cosine distance. Changing the embedding model to a different width requires a new migration.

`chunks.tsv` is a stored generated column, `to_tsvector('english', text)`, with a GIN index. The application does not write that column.

## Audit log

`audit_log` rejects `UPDATE` and `DELETE` with a trigger. Soft correction is a new row, not an edit.
