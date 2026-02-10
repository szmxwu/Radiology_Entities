from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import psycopg2
import psycopg2.extras

from . import config


@dataclass
class SearchFilters:
    orientation: str = ""  # 期望值: "左" | "右" | "双" | ""(全部)
    part: str = ""  # 解剖关键词，做正则匹配
    require_ground_truth: bool = False
    require_evidence_sentences: bool = False


@dataclass
class Cursor:
    """Keyset pagination cursor."""

    last_distance: float
    last_id: int


class PostgresVectorStore:
    def __init__(self):
        self._conn = psycopg2.connect(
            host=config.PG_HOST,
            port=config.PG_PORT,
            user=config.PG_USER,
            password=config.PG_PASSWORD,
            dbname=config.PG_DBNAME,
        )

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def _qvec_text(self, query_embedding: List[float]) -> str:
        return "[" + ",".join(f"{float(x):.10f}" for x in query_embedding) + "]"

    def count_by_threshold(
        self,
        query_embedding: List[float],
        filters: SearchFilters,
        similarity_threshold: float,
    ) -> int:
        """统计满足相似度阈值的数据量（用于进度与汇总）。"""
        qvec_text = self._qvec_text(query_embedding)

        where_clauses: List[str] = ["embedding IS NOT NULL"]
        params: Dict[str, Any] = {
            "qvec": qvec_text,
            "sim_th": float(similarity_threshold),
        }

        if filters.orientation in {"左", "左侧"}:
            where_clauses.append("orientation <> '右'")
        elif filters.orientation in {"右", "右侧"}:
            where_clauses.append("orientation <> '左'")

        if filters.part:
            where_clauses.append("array_to_string(partlist, '|||') ~ %(part_re)s")
            params["part_re"] = filters.part

        if filters.require_ground_truth:
            where_clauses.append("groundTruth IS NOT NULL AND groundTruth <> ''")

        if filters.require_evidence_sentences:
            where_clauses.append("evidence_sentences IS NOT NULL AND cardinality(evidence_sentences) > 0")

        # similarity = 1 - distance
        where_clauses.append("(1 - (embedding <=> (%(qvec)s)::vector)) >= %(sim_th)s")
        where_sql = " AND ".join(where_clauses)

        sql = f"""
            SELECT COUNT(*) AS cnt
            FROM {config.PG_TABLE}
            WHERE {where_sql};
        """

        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])

    def recall_batch(
        self,
        query_embedding: List[float],
        filters: SearchFilters,
        similarity_threshold: float,
        batch_size: int,
        cursor: Optional[Cursor] = None,
    ) -> List[Dict[str, Any]]:
        """按阈值筛选后，使用 Keyset pagination 分批召回。"""

        # task.md 的“软过滤”逻辑：
        # 选“左” -> 排除 orientation='右'
        # 选“右” -> 排除 orientation='左'
        where_clauses: List[str] = ["embedding IS NOT NULL"]
        qvec_text = self._qvec_text(query_embedding)

        params: Dict[str, Any] = {
            "qvec": qvec_text,
            "sim_th": float(similarity_threshold),
            "limit": int(batch_size),
        }

        if filters.orientation in {"左", "左侧"}:
            where_clauses.append("orientation <> '右'")
        elif filters.orientation in {"右", "右侧"}:
            where_clauses.append("orientation <> '左'")

        if filters.part:
            # 转字符串做 regex 匹配（根据 task.md）
            where_clauses.append("array_to_string(partlist, '|||') ~ %(part_re)s")
            params["part_re"] = filters.part

        if filters.require_ground_truth:
            where_clauses.append("groundTruth IS NOT NULL AND groundTruth <> ''")

        if filters.require_evidence_sentences:
            where_clauses.append("evidence_sentences IS NOT NULL AND cardinality(evidence_sentences) > 0")

        # 阈值过滤：similarity = 1 - distance
        where_clauses.append("(1 - (embedding <=> (%(qvec)s)::vector)) >= %(sim_th)s")

        # Keyset 翻页条件：按 (distance ASC, id ASC) 排序
        if cursor is not None:
            where_clauses.append(
                "((embedding <=> (%(qvec)s)::vector) > %(last_distance)s) OR "
                "((embedding <=> (%(qvec)s)::vector) = %(last_distance)s AND id > %(last_id)s))"
            )
            params["last_distance"] = float(cursor.last_distance)
            params["last_id"] = int(cursor.last_id)

        where_sql = " AND ".join(where_clauses)

        # pgvector: <=> 为 cosine distance (需要 pgvector 支持)
        sql = f"""
            SELECT
                id,
                Accession_number AS accession_number,
                modality,
                orientation,
                partlist,
                sentence,
                groundTruth AS ground_truth,
                evidence_sentences,
                quality_flag,
                (embedding <=> (%(qvec)s)::vector) AS distance,
                (1 - (embedding <=> (%(qvec)s)::vector)) AS similarity
            FROM {config.PG_TABLE}
            WHERE {where_sql}
            ORDER BY (embedding <=> (%(qvec)s)::vector) ASC, id ASC
            LIMIT %(limit)s;
        """

        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

        # partlist 是数组，前端展示时方便取第一个
        results: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            pl = item.get("partlist")
            if isinstance(pl, list) and pl:
                item["partlist_first"] = pl[0]
            else:
                item["partlist_first"] = ""
            results.append(item)
        return results

    def fetch_excel_chunk_by_ids(self, ids: List[int]) -> List[Dict[str, Any]]:
        """按 id 批量回查导出字段（避免把大字段重复放在keyset循环里做复杂计算）。"""
        if not ids:
            return []
        sql = f"""
            SELECT
                id,
                Accession_number AS accession_number,
                modality,
                orientation,
                partlist,
                sentence,
                groundTruth AS ground_truth,
                evidence_sentences,
                quality_flag
            FROM {config.PG_TABLE}
            WHERE id = ANY(%(ids)s)
            ORDER BY id ASC;
        """
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, {"ids": ids})
            return [dict(r) for r in cur.fetchall()]
