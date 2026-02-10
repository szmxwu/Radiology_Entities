from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Sequence, Tuple
import threading
import time

import requests
from requests import exceptions as req_exc

from . import config


class LRUCache:
    def __init__(self, maxsize: int) -> None:
        self.maxsize = maxsize
        self._store: "OrderedDict[Any, Any]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> Any | None:
        if self.maxsize <= 0:
            return None
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
                return self._store[key]
        return None

    def set(self, key: Any, value: Any) -> None:
        if self.maxsize <= 0:
            return
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = value
            if len(self._store) > self.maxsize:
                self._store.popitem(last=False)


class ModelClient:
    def __init__(self) -> None:
        self._thread_local = threading.local()
        self._llm_thread_local = threading.local()
        self._embedding_cache = LRUCache(config.CACHE_SIZE)
        self._rerank_cache = LRUCache(config.CACHE_SIZE)
        self._connection_cache = LRUCache(config.CACHE_SIZE)
        self._llm_cache = LRUCache(config.CACHE_SIZE)
        self._embedding_semaphore = (
            threading.Semaphore(config.EMBEDDING_MAX_CONCURRENCY)
            if config.EMBEDDING_MAX_CONCURRENCY > 0
            else None
        )
        self._llm_batch_supported: bool | None = None
        self._llm_last_call = 0.0
        self._llm_lock = threading.Lock()
        self._stats = {
            "rerank_calls": 0,
            "rerank_hits": 0,
            "llm_calls": 0,
            "llm_hits": 0,
        }
        self._stats_lock = threading.Lock()

    def _get_session(self) -> requests.Session:
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            self._thread_local.session = session
        return session

    def _get_llm_session(self) -> requests.Session:
        session = getattr(self._llm_thread_local, "session", None)
        if session is None:
            session = requests.Session()
            if str(config.LLM_API_URL2).startswith("https"):
                session.verify = False
            self._llm_thread_local.session = session
        return session

    def _post_with_retry(
        self,
        session: requests.Session,
        url: str,
        payload: Dict[str, Any],
        headers: Dict[str, str] | None = None,
    ) -> requests.Response:
        retries = max(int(config.REQUEST_RETRIES), 0)
        backoff = max(float(config.REQUEST_BACKOFF), 0.0)
        attempt = 0
        while True:
            try:
                resp = session.post(
                    url, json=payload, headers=headers, timeout=config.REQUEST_TIMEOUT
                )
                resp.raise_for_status()
                return resp
            except (req_exc.ChunkedEncodingError, req_exc.ConnectionError, req_exc.Timeout) as exc:
                if attempt >= retries:
                    raise
                sleep_time = backoff * (2 ** attempt)
                if sleep_time > 0:
                    time.sleep(sleep_time)
                attempt += 1

    def _throttle_llm(self) -> None:
        interval = max(config.LLM_CALL_INTERVAL, 0.0)
        if interval <= 0:
            return
        with self._llm_lock:
            now = time.monotonic()
            elapsed = now - self._llm_last_call
            if elapsed < interval:
                time.sleep(interval - elapsed)
            self._llm_last_call = time.monotonic()

    def _record_rerank(self, cache_hit: bool) -> None:
        with self._stats_lock:
            if cache_hit:
                self._stats["rerank_hits"] += 1
            else:
                self._stats["rerank_calls"] += 1

    def _record_llm(self, cache_hit: bool, count: int = 1) -> None:
        with self._stats_lock:
            if cache_hit:
                self._stats["llm_hits"] += count
            else:
                self._stats["llm_calls"] += count

    def get_stats(self, reset: bool = False) -> Dict[str, int]:
        with self._stats_lock:
            stats = dict(self._stats)
            if reset:
                self.reset_stats()
        return stats

    def reset_stats(self) -> None:
        for key in self._stats:
            self._stats[key] = 0

    def embed_texts(self, texts: Sequence[str]) -> List[List[float]]:
        if not texts:
            return []
        embeddings: List[List[float]] = [None] * len(texts)  # type: ignore[list-item]
        missing_texts: List[str] = []
        missing_indices: List[int] = []

        for idx, text in enumerate(texts):
            cached = self._embedding_cache.get(text)
            if cached is not None:
                embeddings[idx] = cached
            else:
                missing_texts.append(text)
                missing_indices.append(idx)

        if missing_texts:
            payload = {
                "input": list(missing_texts),
                "model": config.EMBEDDING_MODEL_NAME,
                "encoding_format": "float",
            }
            session = self._get_session()
            if self._embedding_semaphore:
                with self._embedding_semaphore:
                    resp = self._post_with_retry(session, config.EMBEDDING_API_URL, payload)
            else:
                resp = self._post_with_retry(session, config.EMBEDDING_API_URL, payload)
            data = resp.json()
            new_embeddings: List[List[float]] = []
            for item in data.get("data", []):
                new_embeddings.append(item.get("embedding", []))
            if len(new_embeddings) != len(missing_texts):
                raise ValueError(
                    f"Embedding 返回数量异常：期望 {len(missing_texts)}，实际 {len(new_embeddings)}"
                )
            for idx, emb in zip(missing_indices, new_embeddings):
                self._embedding_cache.set(texts[idx], emb)
                embeddings[idx] = emb

        return embeddings

    def rerank(self, query: str, documents: Sequence[str]) -> List[float]:
        if not documents:
            return []
        cache_key = (query, tuple(documents))
        cached = self._rerank_cache.get(cache_key)
        if cached is not None:
            self._record_rerank(cache_hit=True)
            return cached
        payload: Dict[str, Any] = {
            "model": config.RERANK_MODEL_NAME,
            "query": query,
            "documents": list(documents),
        }
        resp = self._post_with_retry(self._get_session(), config.RERANK_API_URL, payload)
        data = resp.json()
        scores = [0.0] * len(documents)
        for item in data.get("results", []):
            idx = item.get("index")
            score = item.get("relevance_score")
            if isinstance(idx, int) and 0 <= idx < len(scores):
                scores[idx] = float(score)
        self._rerank_cache.set(cache_key, scores)
        self._record_rerank(cache_hit=False)
        return scores

    def predict_connections(
        self, context_a: Sequence[str], next_clause_b: Sequence[str]
    ) -> List[int]:
        if not context_a:
            return []
        cache_key = (tuple(context_a), tuple(next_clause_b))
        cached = self._connection_cache.get(cache_key)
        if cached is not None:
            return cached
        payload = {"context_A": list(context_a), "next_clause_B": list(next_clause_b)}
        resp = self._post_with_retry(
            self._get_session(), config.SENTENCE_CONNECTION_URL, payload
        )
        result = resp.json()
        result=result['labels']
        if not isinstance(result, list):
            raise ValueError("句子连接模型返回格式异常")
        parsed = [int(x) for x in result]
        self._connection_cache.set(cache_key, parsed)
        return parsed

    def llm_judge(self, prompt: str) -> str:
        cached = self._llm_cache.get(prompt)
        if cached is not None:
            self._record_llm(cache_hit=True)
            return cached
        headers = {"Content-Type": "application/json"}
        if config.API_KEY:
            headers["Authorization"] = config.API_KEY
        payload = {
            "model": config.LLM_MODEL_NAME2,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        self._throttle_llm()
        resp = self._post_with_retry(
            self._get_llm_session(), config.LLM_API_URL2, payload, headers=headers
        )
        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            return ""
        message = choices[0].get("message", {})
        content = str(message.get("content", ""))
        self._llm_cache.set(prompt, content)
        self._record_llm(cache_hit=False)
        return content

    def llm_judge_batch(self, prompts: Sequence[str]) -> List[str]:
        if not prompts:
            return []
        results: List[str] = [""] * len(prompts)
        missing_prompts: List[str] = []
        missing_indices: List[int] = []

        for idx, prompt in enumerate(prompts):
            cached = self._llm_cache.get(prompt)
            if cached is not None:
                results[idx] = cached
                self._record_llm(cache_hit=True)
            else:
                missing_prompts.append(prompt)
                missing_indices.append(idx)

        if not missing_prompts:
            return results

        if self._llm_batch_supported is False:
            for idx, prompt in zip(missing_indices, missing_prompts):
                results[idx] = self.llm_judge(prompt)
            return results

        try:
            batch_outputs = self._request_llm_batch(missing_prompts)
            for idx, output in zip(missing_indices, batch_outputs):
                self._llm_cache.set(prompts[idx], output)
                results[idx] = output
            self._record_llm(cache_hit=False, count=len(missing_prompts))
            self._llm_batch_supported = True
        except Exception:
            self._llm_batch_supported = False
            for idx, prompt in zip(missing_indices, missing_prompts):
                results[idx] = self.llm_judge(prompt)
        return results

    def _request_llm_batch(self, prompts: Sequence[str]) -> List[str]:
        headers = {"Content-Type": "application/json"}
        if config.API_KEY:
            headers["Authorization"] = config.API_KEY

        outputs: List[str] = []
        batch_size = max(1, config.LLM_BATCH_SIZE)
        for start in range(0, len(prompts), batch_size):
            chunk = list(prompts[start : start + batch_size])
            payload: Dict[str, Any] = {
                "model": config.LLM_MODEL_NAME2,
                config.LLM_BATCH_FIELD: chunk,
                "temperature": 0,
            }
            self._throttle_llm()
            resp = self._post_with_retry(
                self._get_llm_session(), config.LLM_API_URL2, payload, headers=headers
            )
            outputs.extend(self._parse_llm_batch_response(resp.json(), len(chunk)))
        return outputs

    def _parse_llm_batch_response(self, data: Any, expected_len: int) -> List[str]:
        if isinstance(data, list):
            outputs = [self._normalize_llm_output(item) for item in data]
            if len(outputs) != expected_len:
                raise ValueError("LLM 批量返回数量异常")
            return outputs

        if isinstance(data, dict):
            if "labels" in data and isinstance(data["labels"], list):
                outputs = [self._normalize_llm_output(x) for x in data["labels"]]
                if len(outputs) != expected_len:
                    raise ValueError("LLM 批量返回数量异常")
                return outputs

            if "choices" in data and isinstance(data["choices"], list):
                choices = data["choices"]
                if len(choices) != expected_len:
                    raise ValueError("LLM 批量返回数量异常")
                outputs = [
                    self._normalize_llm_output(choice.get("message", {}).get("content", ""))
                    for choice in choices
                ]
                return outputs

            if "data" in data and isinstance(data["data"], list):
                items = data["data"]
                if len(items) != expected_len:
                    raise ValueError("LLM 批量返回数量异常")
                outputs = [self._normalize_llm_output(item) for item in items]
                return outputs

        raise ValueError("LLM 批量返回格式无法解析")

    def _normalize_llm_output(self, value: Any) -> str:
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, int):
            return "Yes" if value == 1 else "No"
        if isinstance(value, dict):
            if "message" in value:
                return str(value["message"].get("content", ""))
            if "content" in value:
                return str(value.get("content", ""))
        return str(value)

    def self_check(self) -> None:
        """Validate all model endpoints. Raises on any failure."""
        # Embedding check
        _ = self.embed_texts(["模型自检"])
        print("embedding check passed.")
        # Rerank check
        _ = self.rerank("模型自检", ["模型自检文档"])
        print("rerank check passed.")
        # Sentence connection check
        _ = self.predict_connections(["模型自检句子"], ["模型自检补句"])
        print("sentence connection check passed.")
        # LLM check
        _ = self.llm_judge("请回答 Yes")
        print("LLM check passed.")

class FakeModelClient(ModelClient):
    """Used in tests to avoid external calls."""

    def __init__(self, embeddings: Dict[str, List[float]] | None = None) -> None:
        super().__init__()
        self._embeddings = embeddings or {}

    def embed_texts(self, texts: Sequence[str]) -> List[List[float]]:
        return [self._embeddings.get(text, [1.0, 0.0]) for text in texts]

    def rerank(self, query: str, documents: Sequence[str]) -> List[float]:
        self._record_rerank(cache_hit=False)
        return [0.9 for _ in documents]

    def predict_connections(
        self, context_a: Sequence[str], next_clause_b: Sequence[str]
    ) -> List[int]:
        return [1 for _ in context_a]

    def llm_judge(self, prompt: str) -> str:
        self._record_llm(cache_hit=False)
        return "Yes"

    def llm_judge_batch(self, prompts: Sequence[str]) -> List[str]:
        self._record_llm(cache_hit=False, count=len(prompts))
        return ["Yes" for _ in prompts]
