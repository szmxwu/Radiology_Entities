import os


def env(key: str, default: str) -> str:
    v = os.getenv(key)
    return default if v is None or v == "" else v


PG_HOST = env("PG_HOST", "192.0.0.188")
PG_PORT = int(env("PG_PORT", "5432"))
PG_USER = env("PG_USER", "postgres")
PG_PASSWORD = env("PG_PASSWORD", "123456")
PG_DBNAME = env("PG_DBNAME", "vector_db")
PG_TABLE = env("PG_TABLE", "radiology_records")

AI_BASE_URL = env("AI_BASE_URL", "http://192.0.0.188:9997/v1")
EMBEDDING_MODEL = env("EMBEDDING_MODEL", "bge-m3")
RERANK_MODEL = env("RERANK_MODEL", "bge-reranker-v2-m3")
EMBEDDING_DIM = int(env("EMBEDDING_DIM", "1024"))

# similarity = 1 - cosine_distance，取值范围 0~1（越大越相似）
SIMILARITY_THRESHOLD = float(env("SIMILARITY_THRESHOLD", "0.35"))

# 分批召回/导出时每次拉取的行数（Keyset pagination）
BATCH_SIZE = int(env("BATCH_SIZE", "1000"))

# 页面最多展示前 N 条
DISPLAY_LIMIT = int(env("DISPLAY_LIMIT", "100"))

# Query instruction required by task.md
QUERY_INSTRUCTION_PREFIX = env(
    "QUERY_INSTRUCTION_PREFIX",
    "为医学影像检索生成嵌入，重点关注影像特征和确诊结果：",
)
