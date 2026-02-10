import sqlite3
import psycopg2
from psycopg2.extras import execute_values
import requests
import json
from tqdm import tqdm
import time
from typing import Any, Iterable, List, Optional
import os

# ================= 配置区域 =================
# SQLite 配置
SQLITE_DB_PATH = "result/reports.db"

# PostgreSQL 配置
PG_CONFIG = {
    "host": "192.0.0.188",
    "port": "5432",
    "user": "postgres",      # 请替换为实际用户名
    "password": "123456",  # 请替换为实际密码
    "dbname": "vector_db" # 请替换为实际数据库名
}

# Embedding API 配置
EMBEDDING_API_URL = "http://192.0.0.188:9997/v1/embeddings"
MODEL_NAME = "bge-m3"

# 向量维度：必须与 Postgres 表里的 VECTOR(N) 一致
EMBEDDING_DIM = 1024

# 批处理参数
DB_BATCH_SIZE = 1000      # 每次向 Postgres 写入的行数
API_BATCH_SIZE = 50       # 每次发给 Embedding API 的句子数量 (根据显存调整，建议 32-64)
# ===========================================

def get_db_connection():
    """获取 Postgres 连接"""
    conn = psycopg2.connect(**PG_CONFIG)
    return conn

def init_pg_table():
    """初始化 Postgres 表结构 (幂等操作)"""
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # 启用必要插件
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
        
        # 创建表 (对应之前讨论的 Schema)
        # 注意：这里 id 我们保留 SQLite 的原始 ID，以便断点续传
        cur.execute("""
            CREATE TABLE IF NOT EXISTS radiology_records (
                id INTEGER PRIMARY KEY, 
                Accession_number TEXT,
                modality TEXT,
                text_index INTEGER,
                report_field TEXT,
                orientation CHAR(10),
                partlist TEXT[],
                positive INTEGER,
                sentence TEXT,
                groundTruth TEXT,
                measure REAL,
                percent REAL,
                volume REAL,
                embedding VECTOR(1024)
            );
        """)
        
        # 创建索引 (仅在表为空时创建，否则会拖慢插入速度，建议迁移完后再建索引)
        # 这里先只建主键，迁移完成后请手动运行之前的 CREATE INDEX 语句
        
        conn.commit()
        print("✅ PostgreSQL 表结构初始化完成。")
    except Exception as e:
        print(f"❌ 初始化表失败: {e}")
        conn.rollback()
    finally:
        cur.close()
        conn.close()

def get_last_processed_id():
    """获取断点：Postgres 中最大的 ID"""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT MAX(id) FROM radiology_records;")
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row[0] if row[0] is not None else 0

def get_embeddings_batch(texts):
    """调用 API 获取向量 (支持重试)"""
    payload = {
        "input": texts,
        "model": MODEL_NAME,
        "encoding_format": "float"
    }
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = requests.post(EMBEDDING_API_URL, json=payload, timeout=60)
            response.raise_for_status()
            data = response.json()
            # 提取向量，确保顺序一致
            return [item["embedding"] for item in data["data"]]
        except Exception as e:
            if attempt == max_retries - 1:
                print(f"\n❌ Embedding API 失败: {e}")
                raise
            time.sleep(2) # 失败重试等待
    return []


def _normalize_text(value: Any) -> str:
    """将 SQLite 行里的值安全转成字符串。"""
    if value is None:
        return ""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", errors="ignore")
        except Exception:
            return str(value)
    return str(value)


def validate_embeddings(embeddings: List[list], expected_dim: int = EMBEDDING_DIM) -> None:
    """快速校验向量 shape，避免插入时才发现维度错误。"""
    for i, emb in enumerate(embeddings):
        if not isinstance(emb, list):
            raise ValueError(f"Embedding[{i}] 不是 list，实际类型: {type(emb)}")
        if len(emb) != expected_dim:
            raise ValueError(
                f"Embedding[{i}] 维度不匹配：期望 {expected_dim}，实际 {len(emb)}。"
                "请确认 Embedding API 输出维度与 Postgres VECTOR(N) 一致。"
            )

def parse_partlist(partlist_raw):
    """
    处理 partlist 字段

    """
    if not partlist_raw:
        return []
    

    if "," in partlist_raw:
        return [p.strip() for p in partlist_raw.split(",") if p.strip()]
    return [partlist_raw]

def migrate_data():
    # init_pg_table()
    
    # 1. 获取断点
    start_id = get_last_processed_id()
    print(f"🚀 从 ID: {start_id} 开始断点续传...")

    sqlite_conn = None
    pg_conn = None
    pg_cur = None
    try:
        # 2. 连接 SQLite
        sqlite_conn = sqlite3.connect(SQLITE_DB_PATH)
        sqlite_conn.row_factory = sqlite3.Row # 允许通过列名访问
        sqlite_cur = sqlite_conn.cursor()

        # 3. 获取总数 (用于进度条) —— 必须与主查询的断点字段一致
        sqlite_cur.execute("SELECT COUNT(*) FROM reports WHERE unique_id > ?", (start_id,))
        total_records = sqlite_cur.fetchone()[0]
        print(f"📊 待迁移数据量: {total_records}")

        # 4. 连接 Postgres
        pg_conn = get_db_connection()
        pg_cur = pg_conn.cursor()

        # 5. 批量处理
        # 查询 SQLite 数据 (假设主键或 rowid 对应 id)
        # 注意：根据你的表结构，如果SQLite表没有 'id' 字段，请将 'id' 换成 'rowid'
        query = """
            SELECT
                unique_id as id,
                影像号 as Accession_number,
                modality,
                text_index,
                report_field,
                orientation,
                partlist,
                positive,
                original_short_sentence as sentence,
                groundTruth,
                measure,
                percent,
                volume
            FROM reports
            WHERE unique_id > ?
            ORDER BY unique_id ASC
        """
    
        sqlite_cur.execute(query, (start_id,))

        pbar = tqdm(total=total_records, desc="Processing", unit="docs")

        while True:
            rows = sqlite_cur.fetchmany(DB_BATCH_SIZE)
            if not rows:
                break

            # 准备当前 DB Batch 的数据
            sentences_to_embed = []
            embed_row_indexes: List[int] = []  # 记录哪些行需要生成 embedding（在 pg_insert_data 中的下标）
            pg_insert_data = []  # 暂存

            for row in rows:
                # 简单清洗，防止空句子导致 API 报错
                sent = _normalize_text(row["sentence"]).strip()
                gt = _normalize_text(row["groundTruth"]).strip()
                if not sent:
                    sent = "无描述"  # 或者选择跳过

                # 处理 partlist 格式
                pg_partlist = parse_partlist(row["partlist"])

                report_field = row["report_field"]
                needs_embedding = report_field == "Conclusion"

                embedding_input_text = None
                if needs_embedding:
                    # 仅对 Conclusion 生成 embedding
                    if gt and gt != "无":
                        embedding_input_text = f"影像表现:{sent};确诊结果:{gt}"
                    else:
                        embedding_input_text = f"影像表现:{sent}"
                    sentences_to_embed.append(embedding_input_text)

                pg_insert_data.append({
                    "id": row["id"],
                    "Accession_number": row["Accession_number"],
                    "modality": row["modality"],
                    "text_index": row["text_index"],
                    "report_field": row["report_field"],
                    "orientation": row["orientation"],
                    "partlist": pg_partlist,  # list 类型，psycopg2 会自动转为 postgres array
                    "positive": row["positive"],
                    "sentence": sent,
                    "groundTruth": gt,
                    "measure": row["measure"],
                    "percent": row["percent"],
                    "volume": row["volume"],
                    "needs_embedding": needs_embedding,
                })

                if needs_embedding:
                    embed_row_indexes.append(len(pg_insert_data) - 1)

            # 分小批次调用 Embedding API (防止 API 请求体过大)
            all_embeddings = []
            if sentences_to_embed:
                for i in range(0, len(sentences_to_embed), API_BATCH_SIZE):
                    sub_batch = sentences_to_embed[i : i + API_BATCH_SIZE]
                    vecs = get_embeddings_batch(sub_batch)
                    all_embeddings.extend(vecs)

                if len(all_embeddings) != len(sentences_to_embed):
                    raise RuntimeError(
                        f"Embedding 数量不匹配：输入 {len(sentences_to_embed)} 条，输出 {len(all_embeddings)} 条。"
                    )
                validate_embeddings(all_embeddings, expected_dim=EMBEDDING_DIM)

            # 拼装最终写入数据
            final_values = []
            # 将 embedding 按行回填；非 Conclusion 的行保持为 None -> 写入 Postgres 为 NULL
            rowid_to_embedding = {}
            for j, row_index in enumerate(embed_row_indexes):
                rowid_to_embedding[row_index] = all_embeddings[j]

            for i, data in enumerate(pg_insert_data):
                # 将 Python list 和 vector 组合成 Tuple
                final_values.append(
                    (
                        data["id"],
                        data["Accession_number"],
                        data["modality"],
                        data["text_index"],
                        data["report_field"],
                        data["orientation"],
                        data["partlist"],
                        data["positive"],
                        data["sentence"],
                        data["groundTruth"],
                        data["measure"],
                        data["percent"],
                        data["volume"],
                        rowid_to_embedding.get(i),
                    )
                )

            # 写入 Postgres
            insert_sql = """
                INSERT INTO radiology_records
                (id, Accession_number, modality, text_index, report_field, orientation, partlist, positive, sentence, groundTruth,
                measure, percent, volume, embedding)
                VALUES %s
                ON CONFLICT (id) DO NOTHING;
            """
        
            try:
                execute_values(pg_cur, insert_sql, final_values)
                pg_conn.commit()
                pbar.update(len(rows))
            except Exception as e:
                print(f"❌ 数据库写入错误: {e}")
                pg_conn.rollback()
                break

        pbar.close()
        print("🎉 迁移完成！")
    finally:
        try:
            if sqlite_conn is not None:
                sqlite_conn.close()
        finally:
            pass


def preflight_check() -> None:
    """运行前自检：尽早发现常见环境/字段问题。"""
    if not os.path.exists(SQLITE_DB_PATH):
        raise FileNotFoundError(f"SQLite 文件不存在: {SQLITE_DB_PATH}")

    conn = sqlite3.connect(SQLITE_DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='reports';")
        result = cur.fetchone()
        if result is None:
            raise RuntimeError("SQLite 中不存在 reports 表")
        print(f"Found reports table: {result}")
        # 校验关键字段（避免跑到一半才报错）
        cur.execute("PRAGMA table_info(reports);")
        cols = {row[1] for row in cur.fetchall()}  # (cid, name, type, notnull, dflt_value, pk)
        required = {"unique_id", "modality", "report_field", "orientation", "partlist", "positive", "original_short_sentence", "groundTruth"}
        missing = sorted(required - cols)
        if missing:
            raise RuntimeError(f"reports 表缺少字段: {missing}")
        print(f"{result}表中包含{cols}")
    finally:
        conn.close()


if __name__ == "__main__":
    preflight_check()
    # migrate_data()