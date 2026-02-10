from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List
import pathlib as _pathlib
import warnings
warnings.filterwarnings("ignore")
# Ensure repository root is on sys.path so absolute imports work when running script directly
_REPO_ROOT = _pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tqdm import tqdm

from database_update import config
from database_update.db_manager import DatabaseManager
from database_update.logic_engine import ConclusionResult, LogicEngine, RecordEntry
from database_update.model_client import ModelClient


def build_output_row(
    row: dict, conclusion_results: Dict[str, ConclusionResult]
) -> dict:
    output = {k: v for k, v in row.items() if k != "embedding"}
    if row.get("report_field") == "Conclusion" and row.get("positive", 0) > 0:
        result = conclusion_results.get(row.get("sentence", ""))
        if result:
            output["quality_flag"] = result.quality_flag
            output["evidence_sentences"] = result.evidence_sentences
        else:
            output["quality_flag"] = 2
            output["evidence_sentences"] = []
    else:
        output["quality_flag"] = None
        output["evidence_sentences"] = []
    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sample inference for radiology evidence chain (no DB write)."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=config.SAMPLE_LIMIT,
        help="Number of random rows to sample from the database.",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=config.DEFAULT_OUTPUT_PATH,
        help="Path to output jsonl file.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=config.WORKER_COUNT,
        help="Number of worker threads for processing reports.",
    )
    args = parser.parse_args()

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    db = DatabaseManager()
    try:
        sampled_rows = db.fetch_random_rows(args.limit)
        sample_ids = {row["id"] for row in sampled_rows}
        accessions = list({row["accession_number"] for row in sampled_rows})
        all_rows = db.fetch_rows_by_accessions(accessions)

        rows_by_accession: Dict[str, List[RecordEntry]] = {}
        for row in all_rows:
            rows_by_accession.setdefault(row.accession_number, []).append(row)

        sampled_rows_by_accession: Dict[str, List[dict]] = {}
        for row in sampled_rows:
            sampled_rows_by_accession.setdefault(row["accession_number"], []).append(row)

        client = ModelClient()
        client.self_check()
        output_rows: List[dict] = []
        processed_count = 0
        window_size = 1000
        stats_lock = threading.Lock()
        output_lock = threading.Lock()
        count_lock = threading.Lock()
        next_report = window_size

        def report_stats(window: int) -> None:
            with stats_lock:
                stats = client.get_stats(reset=True)
            rerank_calls = stats["rerank_calls"]
            rerank_hits = stats["rerank_hits"]
            llm_calls = stats["llm_calls"]
            llm_hits = stats["llm_hits"]

            rerank_total = rerank_calls + rerank_hits
            llm_total = llm_calls + llm_hits
            rerank_hit_rate = rerank_hits / rerank_total if rerank_total else 0.0
            llm_hit_rate = llm_hits / llm_total if llm_total else 0.0

            tqdm.write(
                "[Stats] window=%d rerank_calls/1000=%.4f rerank_hit_rate=%.2f%% "
                "llm_calls/1000=%.4f llm_hit_rate=%.2f%%"
                % (
                    window,
                    rerank_calls / window,
                    rerank_hit_rate * 100,
                    llm_calls / window,
                    llm_hit_rate * 100,
                )
            )

        def update_processed(count: int) -> None:
            nonlocal processed_count, next_report
            with count_lock:
                processed_count += count
                while processed_count >= next_report:
                    report_stats(window_size)
                    next_report += window_size

        def process_accession(accession: str, records: List[RecordEntry]) -> List[dict]:
            engine = LogicEngine(client)
            conclusion_results = engine.run_report(records)
            output: List[dict] = []
            rows = sampled_rows_by_accession.get(accession, [])
            if not rows:
                return output
            update_processed(len(rows))
            for row in rows:
                if row["id"] not in sample_ids:
                    continue
                output_row = build_output_row(row, conclusion_results)
                if output_row["report_field"] == "Conclusion" and output_row["positive"] > 0:
                    output.append(output_row)
            return output

        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
            futures = {
                executor.submit(process_accession, accession, records): accession
                for accession, records in rows_by_accession.items()
            }
            for future in tqdm(as_completed(futures), total=len(futures), desc="Processing reports"):
                result = future.result()
                if result:
                    with output_lock:
                        output_rows.extend(result)

        remainder = processed_count % window_size
        if remainder:
            report_stats(remainder)
        with output_path.open("w", encoding="utf-8") as f:
            for row in output_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    finally:
        db.close()


if __name__ == "__main__":
    main()
