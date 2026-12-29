"""All settings in one place. Override any of them with environment variables."""

import os
import pathlib

from dotenv import load_dotenv

BASE_DIR = pathlib.Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# BASE_DIR = pathlib.Path(__file__).resolve().parent
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
# Writable state (vector store, audit log). Containers set DATA_DIR=/data and mount a volume there.
DATA_DIR = pathlib.Path(os.getenv("DATA_DIR", str(BASE_DIR)))
CHROMA_DIR = DATA_DIR / "chroma"
COLLECTION = "furniture_kb"  # ChromaDB requires names of at least 3 characters
AUDIT_LOG = DATA_DIR / "audit.log"

# ---- local LLM (Ollama)
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")  # needs tool-calling support
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
NUM_CTX = int(os.getenv("NUM_CTX", "8192"))  # context window handed to the model
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "300"))  # seconds per model call

# ---- ClickHouse: the app connects as a READ-ONLY user
CH_HOST = os.getenv("CH_HOST", "localhost")
CH_PORT = int(os.getenv("CH_PORT", "8124"))
CH_USER = os.getenv("CH_USER", "agent_ro")
CH_PASSWORD = os.getenv("CH_PASSWORD", "agent_pw")
CH_DATABASE = os.getenv("CH_DATABASE", "furniture")
# admin credentials are used ONLY by create_readonly_user.py
CH_ADMIN_USER = os.getenv("CH_ADMIN_USER", "admin")
CH_ADMIN_PASSWORD = os.getenv("CH_ADMIN_PASSWORD", "admin")

# ---- guardrail settings
ALLOWED_TABLES = {"SalesData", "Customers", "Products", "Segments", "Teams", "SalesExecutives"}
BLOCKED_COLUMNS = set()  # lowercase column names the agent may never read, e.g. {"customername"}
MAX_ROWS = 1000  # every query gets LIMIT <= this
MAX_QUERY_SECONDS = 10
MAX_STEPS = 8  # max tool-calling rounds per question
MAX_QUESTION_CHARS = 500
HISTORY_TURNS = 3  # previous Q&A pairs remembered per chat session
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "20"))
