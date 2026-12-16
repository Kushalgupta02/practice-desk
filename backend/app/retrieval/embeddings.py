"""Local CPU ONNX semantic embeddings via FastEmbed (supports low-memory mode)."""

from typing import List, Optional

from fastembed import TextEmbedding
import numpy as np

from app.config import get_settings

_embed_model: Optional[TextEmbedding] = None
_loaded_model_name: Optional[str] = None


def resolve_embedding_model_name() -> str:
    settings = get_settings()
    if settings.embedding_model:
        return settings.embedding_model
    return "minishlab/potion-base-8M" if settings.low_memory_mode else "BAAI/bge-small-en-v1.5"


def get_embedding_model() -> TextEmbedding:
    """Lazy-load FastEmbed model once per process with single-thread memory conservation."""
    global _embed_model, _loaded_model_name
    target = resolve_embedding_model_name()
    if _embed_model is None or _loaded_model_name != target:
        _embed_model = TextEmbedding(model_name=target, threads=1)
        _loaded_model_name = target
    return _embed_model


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Compute unit-normalized embeddings for a batch of passages."""
    if not texts:
        return []
    model = get_embedding_model()
    vecs = list(model.embed(texts, batch_size=16))
    out: List[List[float]] = []
    for v in vecs:
        arr = np.asarray(v, dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        if norm > 0:
            arr = arr / norm
        out.append([round(float(x), 6) for x in arr.tolist()])
    return out


def embed_query(query: str) -> List[float]:
    """Embed a single user query using the same model."""
    vecs = embed_texts([query])
    return vecs[0] if vecs else []
