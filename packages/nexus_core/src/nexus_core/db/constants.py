"""Schema constants that more than one module needs."""

# nomic-embed-text, the default for the nexus-embed alias, returns 768 dimensions.
# HNSW indexes require a fixed width, so chunks.embedding is vector(768).
EMBEDDING_DIMENSIONS = 768
