# ADR 0002: Temporal graph on the Neo4j driver

Graphiti 1.0 was checked against the v1 graph. `add_episode` sends text to an LLM and stores the entities and edges that model returns. Those edges are not the fixed set (`AUTHORED`, `REVIEWED`, `MODIFIES`, and the rest), and they do not carry `evidence_doc_ids`, `acl_principals`, and `org_id` as first-class properties.

The facts this slice can prove are already on the document: who wrote it, which repo or channel it belongs to, and which issue, pull request, commit, or thread it discusses. A projection writes those nodes and edges. Decision, incident, and module edges use the same writer when a later pipeline has evidence for them. Nothing is deleted. When a document is the last evidence for an edge, the edge's `valid_to` is set to the document's deletion time.
