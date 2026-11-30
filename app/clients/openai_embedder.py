"""``Embedder`` over OpenAI embeddings (``text-embedding-3-small``, 1536 dims)."""

from collections.abc import Sequence

import openai

from app.core.exceptions import EmbeddingError

# OpenAI accepts up to 2048 inputs per request.
MAX_BATCH = 2048


class OpenAIEmbedder:
    def __init__(self, client: openai.AsyncOpenAI | None, model: str) -> None:
        """``client`` is ``None`` when no key is configured; every call fails."""
        self._client = client
        self._model = model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._client is None:
            raise EmbeddingError("OPENAI_API_KEY is not set.")
        vectors: list[list[float]] = []
        try:
            for start in range(0, len(texts), MAX_BATCH):
                response = await self._client.embeddings.create(
                    model=self._model, input=list(texts[start : start + MAX_BATCH])
                )
                ordered = sorted(response.data, key=lambda d: d.index)
                vectors.extend(list(d.embedding) for d in ordered)
        except openai.OpenAIError as exc:
            raise EmbeddingError(f"Embedding failed: {type(exc).__name__}.") from exc
        return vectors
