"""Local CPU ONNX semantic embeddings via FastEmbed (BAAI/bge-small-en-v1.5)."""

from typing import List, Optional

from fastembed import TextEmbedding
import numpy as np

_embed_model: Optional[TextEmbedding] = None
EMBED_MODEL_NAME = "BAAI/bge-small-en-v1.5"


def get_embedding_model() -> TextEmbedding:
    """Lazy-load FastEmbed ONNX model once per process."""
    global _embed_model
    if _embed_model is None:
        _embed_model = TextEmbedding(model_name=EMBED_MODEL_NAME)
    return _embed_model


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Compute unit-normalized 384-d embeddings for a batch of passages."""
    if not texts:
        return []
    model = get_embedding_model()
    vecs = list(model.embed(texts, batch_size=32))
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
