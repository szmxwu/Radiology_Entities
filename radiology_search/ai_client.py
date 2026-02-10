from __future__ import annotations

from typing import Any, Dict, List

import requests

from . import config


class AIClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or config.AI_BASE_URL).rstrip("/")

    def embed_query(self, user_query: str) -> List[float]:
        text = f"{config.QUERY_INSTRUCTION_PREFIX}{user_query}"
        payload = {
            "input": [text],
            "model": config.EMBEDDING_MODEL,
            "encoding_format": "float",
        }
        resp = requests.post(f"{self.base_url}/embeddings", json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        emb = data["data"][0]["embedding"]
        if not isinstance(emb, list) or len(emb) != config.EMBEDDING_DIM:
            raise ValueError(
                f"Embedding 维度异常：期望 {config.EMBEDDING_DIM}，实际 {len(emb) if isinstance(emb, list) else type(emb)}"
            )
        return emb

    def rerank(self, query: str, documents: List[str]) -> List[float]:
        """调用 rerank，返回与 documents 等长的 relevance_score 列表。"""
        payload: Dict[str, Any] = {
            "model": config.RERANK_MODEL,
            "query": query,
            "documents": documents,
        }
        resp = requests.post(f"{self.base_url}/rerank", json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()

        # 兼容常见 OpenAI-compatible rerank 输出：data=[{index,relevance_score},...]
        scores = [0.0] * len(documents)
        for item in data.get("results", []):
            idx = item.get("index")
            score = item.get("relevance_score")
            if isinstance(idx, int) and 0 <= idx < len(scores):
                scores[idx] = float(score)
        return scores
