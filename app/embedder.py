"""Non-blocking FastEmbed singleton (BAAI/bge-small-en-v1.5, CPU ONNX)."""

import asyncio
import logging

import numpy as np

logger = logging.getLogger(__name__)

_model = None
EMBEDDING_DIM = 384


def init_embedder() -> None:
    """Load the quantized BAAI/bge-small-en-v1.5 ONNX model once at startup."""
    global _model
    if _model is None:
        from fastembed import TextEmbedding

        _model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", threads=4)
        logger.info("FastEmbed model BAAI/bge-small-en-v1.5 initialized.")


def is_embedder_ready() -> bool:
    return _model is not None


def _embed_sync(texts: list[str]) -> np.ndarray:
    assert _model is not None, "Embedder not initialized"
    vecs = list(_model.embed(texts))
    return np.asarray(vecs, dtype=np.float32)


async def embed_texts(texts: list[str]) -> np.ndarray:
    """Compute normalized float32 embeddings in a worker thread without blocking asyncio."""
    if not texts:
        return np.empty((0, EMBEDDING_DIM), dtype=np.float32)
    if _model is None:
        return np.empty((0, EMBEDDING_DIM), dtype=np.float32)
    return await asyncio.to_thread(_embed_sync, texts)
