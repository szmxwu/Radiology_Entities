from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Optional

from .export_task import export_tasks

from .ai_client import AIClient
from .db import Cursor, PostgresVectorStore, SearchFilters
from . import config


def _build_doc_text(row: Dict[str, Any]) -> str:
    # task.md 指定格式
    sentence = row.get("sentence") or ""
    gt = row.get("ground_truth") or "未知"
    return f"影像表现: {sentence} ; 最终诊断: {gt}"


class SearchService:
    def __init__(self):
        self.ai = AIClient()
        self.store = PostgresVectorStore()

    def close(self) -> None:
        self.store.close()

    def search(
        self,
        query: str,
        orientation: str = "",
        part: str = "",
        require_ground_truth: bool = False,
        require_evidence_sentences: bool = False,
        rerank: bool = True,
        similarity_threshold: float = config.SIMILARITY_THRESHOLD,
        batch_size: int = config.BATCH_SIZE,
        display_limit: int = config.DISPLAY_LIMIT,
    ) -> Dict[str, Any]:
        # 1) embed query
        qvec = self.ai.embed_query(query)

        filters = SearchFilters(
            orientation=orientation,
            part=part,
            require_ground_truth=require_ground_truth,
            require_evidence_sentences=require_evidence_sentences,
        )

        # 模式约束：阈值筛选/全量导出时强制关闭 rerank
        if not rerank:
            return self._search_export_mode(
                query=query,
                qvec=qvec,
                filters=filters,
                similarity_threshold=similarity_threshold,
                batch_size=batch_size,
                display_limit=display_limit,
            )

        # rerank 模式：为了速度与成本，只召回一小批然后精排
        candidates = self.store.recall_batch(
            qvec,
            filters=filters,
            similarity_threshold=similarity_threshold,
            batch_size=min(batch_size, 1000),
            cursor=None,
        )

        docs = [_build_doc_text(r) for r in candidates]
        scores = self.ai.rerank(query=query, documents=docs) if docs else []

        merged: List[Dict[str, Any]] = []
        for i, row in enumerate(candidates):
            item = {
                "id": row.get("id"),
                "accession_number": row.get("accession_number") or "",
                "modality": row.get("modality") or "",
                "orientation": (row.get("orientation") or "").strip(),
                "partlist": row.get("partlist_first") or "",
                "sentence": row.get("sentence") or "",
                "ground_truth": row.get("ground_truth") or "",
                "evidence_sentences": row.get("evidence_sentences") or "",
                "quality_flag": row.get("quality_flag") or "",
                "score": float(scores[i]) if i < len(scores) else 0.0,
            }
            merged.append(item)

        merged.sort(key=lambda x: x["score"], reverse=True)
        merged = merged[:display_limit]
        return {
            "count": len(merged),
            "results": merged,
            "mode": "rerank",
        }

    def _search_export_mode(
        self,
        query: str,
        qvec: List[float],
        filters: SearchFilters,
        similarity_threshold: float,
        batch_size: int,
        display_limit: int,
    ) -> Dict[str, Any]:
        """启动后台导出任务并立即返回 task_id。

        前端应轮询 /api/export/status 获取进度与下载链接。
        """

        task_id = export_tasks.create_task(
            query=query,
            qvec=qvec,
            filters=filters,
            similarity_threshold=similarity_threshold,
            batch_size=batch_size,
            display_limit=display_limit,
        )
        return {
            "mode": "export",
            "task_id": task_id,
            "status": "queued",
            "count": 0,
            "results": [],
        }
