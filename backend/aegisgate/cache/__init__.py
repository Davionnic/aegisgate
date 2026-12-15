"""Two-tier exact and semantic caching subsystem for AegisGate."""

from aegisgate.cache.embeddings import EMBEDDING_DIM, cosine_similarity, embed_text
from aegisgate.cache.exact import CachedPayload, ExactCache
from aegisgate.cache.manager import TwoTierCacheManager
from aegisgate.cache.semantic import SemanticCache

__all__ = [
    "CachedPayload",
    "EMBEDDING_DIM",
    "ExactCache",
    "SemanticCache",
    "TwoTierCacheManager",
    "cosine_similarity",
    "embed_text",
]
