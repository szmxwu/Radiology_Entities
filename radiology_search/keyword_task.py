from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import threading
import uuid
from typing import Any, Dict, List, Optional

from .ai_client import AIClient
from .db import PostgresVectorStore, SearchFilters


@dataclass
class KeywordTaskState:
    task_id: str
    status: str  # queued|running|done|error
    created_at: str
    updated_at: str
    error: str = ""
    total: int = 0
    processed: int = 0
    results: List[Dict[str, Any]] = field(default_factory=list)
    similarity_threshold: float = 0.0


class KeywordTaskManager:
    """后台关键词统计任务（线程 + 内存状态）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: Dict[str, KeywordTaskState] = {}

    def create_task(self, *, keywords: List[str], similarity_threshold: float) -> str:
        task_id = uuid.uuid4().hex
        now = datetime.now().isoformat(timespec="seconds")
        state = KeywordTaskState(
            task_id=task_id,
            status="queued",
            created_at=now,
            updated_at=now,
            total=len(keywords),
            processed=0,
            results=[],
            similarity_threshold=similarity_threshold,
        )
        with self._lock:
            self._tasks[task_id] = state

        t = threading.Thread(
            target=self._run_task,
            args=(task_id, keywords),
            daemon=True,
            name=f"keyword-task-{task_id[:8]}",
        )
        t.start()
        return task_id

    def get_state(self, task_id: str) -> Optional[KeywordTaskState]:
        with self._lock:
            return self._tasks.get(task_id)

    def _update(self, task_id: str, **kwargs: Any) -> None:
        with self._lock:
            st = self._tasks.get(task_id)
            if not st:
                return
            for k, v in kwargs.items():
                setattr(st, k, v)
            st.updated_at = datetime.now().isoformat(timespec="seconds")

    def _run_task(self, task_id: str, keywords: List[str]) -> None:
        ai = AIClient()
        store = PostgresVectorStore()
        try:
            self._update(task_id, status="running")
            st = self.get_state(task_id)
            if not st:
                return

            results: List[Dict[str, Any]] = []
            processed = 0

            for kw in keywords:
                kw = kw.strip()
                if not kw:
                    continue
                qvec = ai.embed_query(kw)
                count = store.count_by_threshold(
                    qvec,
                    filters=SearchFilters(orientation="", part=""),
                    similarity_threshold=st.similarity_threshold,
                )
                results.append({"keyword": kw, "count": count})
                processed += 1
                self._update(task_id, processed=processed, results=results)

            self._update(task_id, status="done", processed=processed, results=results)
        except Exception as e:
            self._update(task_id, status="error", error=str(e))
        finally:
            store.close()


keyword_tasks = KeywordTaskManager()
