from __future__ import annotations

import argparse
import sys
import pathlib as _pathlib
import psycopg2
# Ensure repository root is on sys.path so absolute imports work when running script directly
_REPO_ROOT = _pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from database_update.db_manager import DatabaseManager
from database_update import config
PG_CONFIG = {
    "host": "192.0.0.188",
    "port": "5432",
    "user": "postgres",      # 请替换为实际用户名
    "password": "123456",  # 请替换为实际密码
    "dbname": "vector_db" # 请替换为实际数据库名
}

def get_db_connection():
    """获取 Postgres 连接"""
    conn = psycopg2.connect(**PG_CONFIG)
    return conn
def preflight_check() -> None:
    """运行前自检：尽早发现常见环境/字段问题。"""
    db = DatabaseManager()
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT MAX(id) FROM radiology_records;")
        row = cur.fetchone()
        print(f"连接测试通过，radiology_records 表最大 ID={row[0]}")
        
        # Use information_schema to reliably fetch column names (Postgres)
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'radiology_records'"
        )
        cols = {r[0].lower() for r in cur.fetchall()}
        required = { 
            "accession_number",
            "report_field",
            "orientation",
            "partlist",
            "positive",
            "sentence",
            "groundtruth",
        }
        missing = sorted(required - cols)
        if missing:
            raise RuntimeError(f"{config.PG_TABLE} 表缺少字段: {missing}")
        print(f"{config.PG_TABLE} 表字段检查通过，字段数={len(cols)}")
    finally:
        db.close()
def main() -> None:
    parser = argparse.ArgumentParser(
        description="One-time DB initialization: add evidence_sentences/quality_flag, reset processed=0."
    )
    parser.add_argument(
        "--skip-reset",
        action="store_true",
        default=True,  
        help="Skip resetting processed=0.",
    )
    parser.add_argument(
        "--create-index",
        action="store_true",
        default=True,
        help="Create an index on accession_number if missing.",
    )
    args = parser.parse_args()

    db = DatabaseManager()
    try:
        with db.conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE {config.PG_TABLE} "
                "ADD COLUMN IF NOT EXISTS evidence_sentences TEXT[], "
                "ADD COLUMN IF NOT EXISTS quality_flag SMALLINT DEFAULT 0;"
            )
            print("[Init] 确保 evidence_sentences 和 quality_flag 列存在。")
            cur.execute(
                f"ALTER TABLE {config.PG_TABLE} "
                "ADD COLUMN IF NOT EXISTS processed SMALLINT DEFAULT 0;"
            )
            print("[Init] 确保 processed 列存在。")
            cur.execute(
                f"UPDATE {config.PG_TABLE} SET processed = 0 WHERE groundtruth IS NULL and evidence_sentences IS NULL"
            )
            print("[Init] Reset processed=0 for all rows.")
            db.conn.commit()
            print("[Init] processed 列初始化完成。")
        # if not args.skip_reset:
        #     print("[Init] Reset processed=0 ...")
        #     db.reset_processed()
        # Check/create index on accession_number
        has_idx = db.check_accession_index()

        if has_idx:
            print("[Init] 索引检查: 已存在 Accession_number 索引。")
        else:
            if args.create_index:
                print("[Init] 创建 Accession_number 索引 ...")
                with db.conn.cursor() as cur:
                    cur.execute(
                        f"CREATE INDEX IF NOT EXISTS idx_accession_number ON {config.PG_TABLE} (accession_number)"
                    )
                db.conn.commit()
                print("[Init] 索引创建完成。")
            else:
                print(
                    "[Init] 未找到 Accession_number 索引。要创建索引请使用 --create-index 参数。"
                )
    finally:
        db.close()


if __name__ == "__main__":
    preflight_check()
    main()
