from __future__ import annotations

from typing import Iterable, List, Sequence

import psycopg2
from psycopg2.extras import RealDictCursor

from . import config
from .logic_engine import RecordEntry


class DatabaseManager:
    def __init__(self) -> None:
        self.conn = psycopg2.connect(
            host=config.PG_HOST,
            port=config.PG_PORT,
            user=config.PG_USER,
            password=config.PG_PASSWORD,
            dbname=config.PG_DBNAME,
        )
        self.conn.autocommit = False

    def close(self) -> None:
        if self.conn:
            self.conn.close()

    def fetch_random_rows(self, limit: int) -> List[dict]:
        columns = self._columns_without_embedding()
        sql = f"SELECT {columns} FROM {config.PG_TABLE}  ORDER BY random() LIMIT %s"
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, (limit,))
            return list(cur.fetchall())

    def fetch_rows_by_accessions(self, accessions: Sequence[str]) -> List[RecordEntry]:
        if not accessions:
            return []
        columns = self._columns_without_embedding()
        sql = (
            f"SELECT {columns} FROM {config.PG_TABLE} "
            "WHERE Accession_number = ANY(%s)"
        )
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, (list(accessions),))
            rows = list(cur.fetchall())
        return [self._row_to_record(row) for row in rows]

    def fetch_accession_batch(self, limit: int) -> List[str]:
        sql = (
            f"SELECT Accession_number FROM {config.PG_TABLE} "
            "WHERE processed = 0 AND evidence_sentences IS NULL and report_field = 'Conclusion'"
            "GROUP BY Accession_number "
            "ORDER BY Accession_number "
            "LIMIT %s"
        )
        with self.conn.cursor() as cur:
            cur.execute(sql, (limit,))
            return [row[0] for row in cur.fetchall()]

    def count_remaining_accessions(self) -> int:
        sql = (
            f"SELECT COUNT(DISTINCT Accession_number) FROM {config.PG_TABLE} "
            "WHERE processed = 0 AND evidence_sentences IS NULL and report_field = 'Conclusion'"
        )
        with self.conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()
            return int(row[0] or 0)

    def reset_processed(self) -> None:
        sql = f"UPDATE {config.PG_TABLE} SET processed = 0 WHERE groundTruth IS NULL and evidence_sentences IS NULL"
        with self.conn.cursor() as cur:
            cur.execute(sql)
        self.conn.commit()

    def mark_processed(self, accessions: Sequence[str]) -> None:
        if not accessions:
            return
        sql = f"UPDATE {config.PG_TABLE} SET processed = 1 WHERE Accession_number = ANY(%s)"
        with self.conn.cursor() as cur:
            cur.execute(sql, (list(accessions),))
        self.conn.commit()

    def mark_in_progress(self, accessions: Sequence[str]) -> None:
        if not accessions:
            return
        sql = f"UPDATE {config.PG_TABLE} SET processed = 2 WHERE Accession_number = ANY(%s)"
        with self.conn.cursor() as cur:
            cur.execute(sql, (list(accessions),))
        self.conn.commit()

    def reset_in_progress(self, accessions: Sequence[str]) -> None:
        if not accessions:
            return
        sql = f"UPDATE {config.PG_TABLE} SET processed = 0 WHERE Accession_number = ANY(%s)"
        with self.conn.cursor() as cur:
            cur.execute(sql, (list(accessions),))
        self.conn.commit()

    def reset_all_in_progress(self) -> None:
        sql = f"UPDATE {config.PG_TABLE} SET processed = 0 WHERE processed = 2"
        with self.conn.cursor() as cur:
            cur.execute(sql)
        self.conn.commit()

    def check_accession_index(self) -> bool:
        sql = (
            "SELECT indexname FROM pg_indexes "
            "WHERE tablename = %s AND indexdef ILIKE %s"
        )
        pattern = "%Accession_number%"
        with self.conn.cursor() as cur:
            cur.execute(sql, (config.PG_TABLE, pattern))
            return cur.fetchone() is not None

    def batch_update_results(self, results: List[dict]) -> None:
        if not results:
            return
        sql = (
            f"UPDATE {config.PG_TABLE} "
            "SET evidence_sentences = %s, quality_flag = %s, processed = 1 "
            "WHERE id = %s"
        )
        with self.conn.cursor() as cur:
            for start in range(0, len(results), config.BATCH_SIZE):
                chunk = results[start : start + config.BATCH_SIZE]
                cur.executemany(
                    sql,
                    [
                        (r["evidence_sentences"], r["quality_flag"], r["id"])
                        for r in chunk
                    ],
                )
        self.conn.commit()

    def _columns_without_embedding(self) -> str:
        return (
            "id, Accession_number, modality, text_index, report_field, orientation, "
            "partlist, positive, sentence, groundTruth, measure, percent, volume, processed, "
            "evidence_sentences, quality_flag"
        )

    def _row_to_record(self, row: dict) -> RecordEntry:
        return RecordEntry(
            id=row["id"],
            accession_number=row["accession_number"]
            if "accession_number" in row
            else row["Accession_number"],
            modality=row.get("modality"),
            text_index=row["text_index"],
            report_field=row["report_field"],
            orientation=row.get("orientation") or "",
            partlist=list(row.get("partlist") or []),
            positive=row.get("positive", 0),
            sentence=row.get("sentence", ""),
            ground_truth=row.get("groundTruth"),
            measure=row.get("measure"),
            percent=row.get("percent"),
            volume=row.get("volume"),
        )
