from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import os
import threading
import uuid
import zipfile
from collections import Counter
from typing import Any, Dict, List, Optional

import pandas as pd

from .db import Cursor, PostgresVectorStore, SearchFilters


@dataclass
class ExportTaskState:
    task_id: str
    status: str  # queued|running|done|error
    created_at: str
    updated_at: str
    error: str = ""
    query: str = ""
    similarity_threshold: float = 0.0
    batch_size: int = 1000
    display_limit: int = 100
    total: int = 0
    processed: int = 0
    download_url: str = ""
    # 仅用于前端展示
    display_rows: List[Dict[str, Any]] = field(default_factory=list)
    orientation_dist: Dict[str, int] = field(default_factory=dict)
    part_dist_top20: Dict[str, int] = field(default_factory=dict)


class ExportTaskManager:
    """极简后台任务管理器（线程 + 内存状态）。

    说明：
    - 进程重启会丢状态；如果需要持久化，可后续改为写 Postgres/Redis。
    - 一次任务会持有一个独立的 DB 连接（PostgresVectorStore）。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: Dict[str, ExportTaskState] = {}

    def create_task(
        self,
        *,
        query: str,
        qvec: List[float],
        filters: SearchFilters,
        similarity_threshold: float,
        batch_size: int,
        display_limit: int,
    ) -> str:
        task_id = uuid.uuid4().hex
        now = datetime.now().isoformat(timespec="seconds")
        state = ExportTaskState(
            task_id=task_id,
            status="queued",
            created_at=now,
            updated_at=now,
            query=query,
            similarity_threshold=similarity_threshold,
            batch_size=batch_size,
            display_limit=display_limit,
        )
        with self._lock:
            self._tasks[task_id] = state

        t = threading.Thread(
            target=self._run_task,
            args=(task_id, qvec, filters),
            daemon=True,
            name=f"export-task-{task_id[:8]}",
        )
        t.start()
        return task_id

    def get_state(self, task_id: str) -> Optional[ExportTaskState]:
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

    def _run_task(self, task_id: str, qvec: List[float], filters: SearchFilters) -> None:
        store = PostgresVectorStore()
        try:
            st = self.get_state(task_id)
            if not st:
                return
            self._update(task_id, status="running")

            total = store.count_by_threshold(qvec, filters=filters, similarity_threshold=st.similarity_threshold)
            self._update(task_id, total=total)

            ori_counter: Counter[str] = Counter()
            part_counter: Counter[str] = Counter()

            export_dir = os.path.join("output", "exports")
            os.makedirs(export_dir, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            zip_name = f"export_{ts}_{task_id[:8]}.zip"
            zip_path = os.path.join(export_dir, zip_name)

            max_rows_per_xlsx = 1_000_000
            written_rows = 0
            current_file_rows: List[Dict[str, Any]] = []
            xlsx_paths: List[str] = []
            display_rows: List[Dict[str, Any]] = []

            cursor: Optional[Cursor] = None
            processed = 0

            while True:
                batch = store.recall_batch(
                    qvec,
                    filters=filters,
                    similarity_threshold=st.similarity_threshold,
                    batch_size=st.batch_size,
                    cursor=cursor,
                )
                if not batch:
                    break

                processed += len(batch)
                last = batch[-1]
                cursor = Cursor(last_distance=float(last["distance"]), last_id=int(last["id"]))

                # 展示前 N 条
                if len(display_rows) < st.display_limit:
                    for r in batch:
                        if len(display_rows) >= st.display_limit:
                            break
                        display_rows.append(
                            {
                                "id": r.get("id"),
                                "accession_number": r.get("accession_number") or "",
                                "modality": r.get("modality") or "",
                                "orientation": (r.get("orientation") or "").strip(),
                                "partlist": r.get("partlist_first") or "",
                                "sentence": r.get("sentence") or "",
                                "ground_truth": r.get("ground_truth") or "",
                                "evidence_sentences": r.get("evidence_sentences") or "",
                                "quality_flag": r.get("quality_flag") or "",
                            }
                        )

                for r in batch:
                    ori = (r.get("orientation") or "").strip() or "(空)"
                    part = (r.get("partlist_first") or "").strip() or "(空)"
                    ori_counter[ori] += 1
                    part_counter[part] += 1

                    current_file_rows.append(
                        {
                            "Accession_number": r.get("accession_number") or "",
                            "modality": r.get("modality") or "",
                            "orientation": (r.get("orientation") or "").strip(),
                            "partlist": r.get("partlist_first") or "",
                            "sentence": r.get("sentence") or "",
                            "groundTruth": r.get("ground_truth") or "",
                            "evidence_sentences": r.get("evidence_sentences") or "",
                            "quality_flag": r.get("quality_flag") or "",
                        }
                    )

                    if len(current_file_rows) >= max_rows_per_xlsx:
                        start_no = written_rows + 1
                        end_no = written_rows + len(current_file_rows)
                        xlsx_name = f"result_{start_no:09d}_{end_no:09d}.xlsx"
                        xlsx_path = os.path.join(export_dir, xlsx_name)
                        pd.DataFrame(current_file_rows).to_excel(xlsx_path, index=False)
                        xlsx_paths.append(xlsx_path)
                        written_rows += len(current_file_rows)
                        current_file_rows = []

                # 进度更新（每批）
                self._update(task_id, processed=processed, display_rows=display_rows)

            if current_file_rows:
                start_no = written_rows + 1
                end_no = written_rows + len(current_file_rows)
                xlsx_name = f"result_{start_no:09d}_{end_no:09d}.xlsx"
                xlsx_path = os.path.join(export_dir, xlsx_name)
                pd.DataFrame(current_file_rows).to_excel(xlsx_path, index=False)
                xlsx_paths.append(xlsx_path)
                written_rows += len(current_file_rows)

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in xlsx_paths:
                    zf.write(p, arcname=os.path.basename(p))

            for p in xlsx_paths:
                try:
                    os.remove(p)
                except Exception:
                    pass

            orientation_dist = dict(ori_counter)
            part_dist_top20 = dict(part_counter.most_common(20))

            self._update(
                task_id,
                status="done",
                processed=processed,
                display_rows=display_rows,
                orientation_dist=orientation_dist,
                part_dist_top20=part_dist_top20,
                download_url=f"/download/{zip_name}",
            )
        except Exception as e:
            self._update(task_id, status="error", error=str(e))
        finally:
            store.close()


# 全局单例（给 Flask 进程使用）
export_tasks = ExportTaskManager()
