from __future__ import annotations

import argparse
import sys
import pathlib as _pathlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Iterable, List

# Ensure repository root is on sys.path so absolute imports work when running script directly
_REPO_ROOT = _pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tqdm import tqdm
from datetime import datetime
from database_update import config
from database_update.db_manager import DatabaseManager
from database_update.logic_engine import ConclusionResult, LogicEngine, RecordEntry
from database_update.model_client import ModelClient
import warnings
warnings.filterwarnings("ignore")

def build_update_rows(
    records: List[RecordEntry], results: Dict[str, ConclusionResult]
) -> List[dict]:
    updates: List[dict] = []
    for row in records:
        if row.report_field != "Conclusion":
            continue
        result = results.get(row.sentence)
        if result:
            updates.append(
                {
                    "id": row.id,
                    "evidence_sentences": result.evidence_sentences,
                    "quality_flag": result.quality_flag,
                }
            )
        else:
            updates.append({"id": row.id, "evidence_sentences": None, "quality_flag": 2})
    return updates


def fetch_batch_data(batch_size: int) -> tuple[list[str], dict[str, list[RecordEntry]]]:
    db_local = DatabaseManager()
    try:
        accessions = db_local.fetch_accession_batch(batch_size)
        if not accessions:
            return [], {}
        db_local.mark_in_progress(accessions)
        all_rows = db_local.fetch_rows_by_accessions(accessions)
        rows_by_accession: Dict[str, List[RecordEntry]] = {}
        for row in all_rows:
            rows_by_accession.setdefault(row.accession_number, []).append(row)
        return accessions, rows_by_accession
    finally:
        db_local.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Update evidence_sentences and quality_flag in database."
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=config.WORKER_COUNT,
        help="Number of worker threads for processing reports.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=config.ACCESSION_BATCH_SIZE,
        help="Number of Accession_number per batch.",
    )
    args = parser.parse_args()

    db = DatabaseManager()
    overall_pbar = None
    prefetch_executor: ThreadPoolExecutor | None = None
    try:
        has_index = db.check_accession_index()
        if not has_index:
            print(
                "[Warn] 未检测到 Accession_number 索引，批处理可能较慢。"
            )

        client = ModelClient()
        client.self_check()

        batch_size = max(1, args.batch_size)
        worker_count = max(1, args.workers)

        total_accessions = db.count_remaining_accessions()
        if total_accessions == 0:
            print("[Done] No remaining accessions to process.")
            return

        overall_pbar = tqdm(
            total=total_accessions,
            desc="Processing all",
            unit="accession",
        )

        prefetch_executor = ThreadPoolExecutor(max_workers=1)
        accessions, rows_by_accession = fetch_batch_data(batch_size)
        if not accessions:
            print("[Done] No remaining accessions to process.")
            overall_pbar.close()
            return

        next_future = prefetch_executor.submit(fetch_batch_data, batch_size)

        while True:
            client.reset_stats()

            updates: List[dict] = []
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                futures = {
                    executor.submit(LogicEngine(client).run_report, records): accession
                    for accession, records in rows_by_accession.items()
                }
                for future in as_completed(futures):
                    accession = futures[future]
                    results = future.result()
                    updates.extend(
                        build_update_rows(rows_by_accession[accession], results)
                    )
                    overall_pbar.update(1)

            if updates:
                db.batch_update_results(updates)

            db.mark_processed(accessions)
            stats = client.get_stats(reset=True)
            rerank_calls = stats.get("rerank_calls", 0)
            rerank_hits = stats.get("rerank_hits", 0)
            llm_calls = stats.get("llm_calls", 0)
            llm_hits = stats.get("llm_hits", 0)
            rerank_total = rerank_calls + rerank_hits
            llm_total = llm_calls + llm_hits
            rerank_hit_rate = (rerank_hits / rerank_total) if rerank_total else 0.0
            llm_hit_rate = (llm_hits / llm_total) if llm_total else 0.0
            rerank_call_pct = rerank_calls / max(1, batch_size)
            llm_call_pct = llm_calls / max(1, batch_size)
            tqdm.write(
                f"{datetime.now()} [Batch] Accessions={len(accessions)} updates={len(updates)} processed_marked={len(accessions)}"
            )
            tqdm.write(
                "[Batch-Stats] rerank_calls/1000={:.4f} rerank_hit_rate={:.2%} "
                "llm_calls/1000={:.4f} llm_hit_rate={:.2%}".format(
                    rerank_call_pct,
                    rerank_hit_rate,
                    llm_call_pct,
                    llm_hit_rate,
                )
            )
            accessions, rows_by_accession = next_future.result()
            if not accessions:
                print("[Done] No remaining accessions to process.")
                break
            next_future = prefetch_executor.submit(fetch_batch_data, batch_size)
        overall_pbar.close()
        prefetch_executor.shutdown(wait=True)
    except Exception as exc:
        print(f"[Error] 执行失败，开始回滚 processed=2：{exc}")
        try:
            db.reset_all_in_progress()
        except Exception as rollback_exc:
            print(f"[Error] 回滚 processed=2 失败：{rollback_exc}")
        raise
    finally:
        if overall_pbar is not None:
            overall_pbar.close()
        if prefetch_executor is not None:
            prefetch_executor.shutdown(wait=True)
        db.close()


if __name__ == "__main__":
    main()
