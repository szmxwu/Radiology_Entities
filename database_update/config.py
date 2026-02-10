from __future__ import annotations

import os

from dotenv import load_dotenv


load_dotenv()


def env(key: str, default: str) -> str:
    value = os.getenv(key)
    return default if value is None or value == "" else value


# Database
PG_HOST = env("PG_HOST", "192.0.0.188")
PG_PORT = int(env("PG_PORT", "5432"))
PG_USER = env("PG_USER", "postgres")
PG_PASSWORD = env("PG_PASSWORD", "123456")
PG_DBNAME = env("PG_DBNAME", "vector_db")
PG_TABLE = env("PG_TABLE", "radiology_records")

# Model endpoints
LLM_API_URL = env("LLM_API_URL2", "http://192.0.0.193:9997/v1/chat/completions")
LLM_MODEL_NAME = env("LLM_MODEL_NAME2", "qwen3")

LLM_API_URL2 = env("LLM_API_URL", "https://10.130.20.247:4000/v1/chat/completions")
LLM_MODEL_NAME2 = env("LLM_MODEL_NAME", "qwen3-32b")
API_KEY = env("API_KEY", "Bearer sk-V3MYPDC_wqnSVpQ-ywLfqw")



EMBEDDING_API_URL = env("EMBEDDING_API_URL", "http://192.0.0.188:9997/v1/embeddings")
EMBEDDING_MODEL_NAME = env("EMBEDDING_MODEL_NAME", "bge-m3")

RERANK_API_URL = env("RERANK_API_URL", "http://192.0.0.188:9997/v1/rerank")
RERANK_MODEL_NAME = env("RERANK_MODEL_NAME", "bge-reranker-v2-m3")

SENTENCE_CONNECTION_URL = env(
    "Sentence_Connection_Model", "http://192.0.0.193:1010/predict_batch"
)

# Pipeline thresholds
SIMILARITY_THRESHOLD = float(env("SIMILARITY_THRESHOLD", "0.5"))
RERANK_HIGH = float(env("RERANK_HIGH", "0.8"))
RERANK_LOW = float(env("RERANK_LOW", "0.01"))
RERANK_DOMINANT_MARGIN = float(env("RERANK_DOMINANT_MARGIN", "0.2"))

# Batch sizes
SAMPLE_LIMIT = int(env("SAMPLE_LIMIT", "10000"))
BATCH_SIZE = int(env("BATCH_SIZE", "512"))
WORKER_COUNT = int(env("WORKER_COUNT", "8"))
ACCESSION_BATCH_SIZE = int(env("ACCESSION_BATCH_SIZE", "1000"))

# Output
DEFAULT_OUTPUT_PATH = env("SAMPLE_OUTPUT_PATH", "output/sample_inference.jsonl")

REQUEST_TIMEOUT = int(env("REQUEST_TIMEOUT", "180"))
REQUEST_RETRIES = int(env("REQUEST_RETRIES", "2"))
REQUEST_BACKOFF = float(env("REQUEST_BACKOFF", "1"))
CACHE_SIZE = int(env("CACHE_SIZE", "1000000"))
EMBEDDING_MAX_CONCURRENCY = int(env("EMBEDDING_MAX_CONCURRENCY", "4"))
LLM_BATCH_SIZE = int(env("LLM_BATCH_SIZE", "16"))
LLM_BATCH_FIELD = env("LLM_BATCH_FIELD", "prompts")
LLM_CALL_INTERVAL = float(env("LLM_CALL_INTERVAL", "0"))
