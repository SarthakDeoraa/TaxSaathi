"""Embedding provider: Gemini gemini-embedding-001 with deterministic offline fallback."""

from __future__ import annotations

import hashlib
import math
import re

from taxsaathi.config import Settings, get_settings

TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingProvider:
    """Produces fixed-dimension unit-normalized float32 embeddings."""

    def __init__(self, settings: Settings | None = None, dim: int = 256, force_offline: bool = False) -> None:
        self.settings = settings or get_settings()
        self.force_offline = force_offline
        self.use_gemini = bool(self.settings.gemini_api_key) and not force_offline
        self.dim = 768 if self.use_gemini else dim
        self._client = None

    def _get_gemini_client(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.use_gemini:
            try:
                from google.genai import types

                client = self._get_gemini_client()
                response = client.models.embed_content(
                    model=self.settings.gemini_embedding_model,
                    contents=texts,
                    config=types.EmbedContentConfig(output_dimensionality=self.dim),
                )
                return [self._normalize(list(emb.values)) for emb in response.embeddings]
            except Exception:
                # Fall back to deterministic local embeddings if API quota/network fails
                pass
        return [self._offline_embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]

    def _offline_embed(self, text: str) -> list[float]:
        """Deterministic feature-hashing embedding over word unigrams, bigrams, and char trigrams."""
        vec = [0.0] * self.dim
        tokens = TOKEN_RE.findall(text.lower())
        features: list[tuple[str, float]] = []
        for tok in tokens:
            features.append((f"w:{tok}", 2.0))
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append((f"c:{tok[i : i + 3]}", 0.5))
        for i in range(len(tokens) - 1):
            features.append((f"b:{tokens[i]}_{tokens[i + 1]}", 1.5))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight
        return self._normalize(vec)

    @staticmethod
    def _normalize(vec: list[float]) -> list[float]:
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            return vec
        return [v / norm for v in vec]
