"""Retrieval: always-on core context + the chunks most similar to the question."""

import chromadb

import llm
from config import CHROMA_DIR, COLLECTION

_col = None


def _collection():
    global _col
    if _col is None:
        try:
            _col = chromadb.PersistentClient(path=str(CHROMA_DIR)).get_collection(COLLECTION)
        except Exception as e:
            raise RuntimeError("Knowledge base not found. Run:  python ingest.py") from e
    return _col


def reset_cache():
    global _col
    _col = None


def retrieve(query: str, k: int = 4) -> list:
    col = _collection()
    core = col.get(where={"always": True})["documents"]
    n = min(k + len(core), col.count())
    hits = col.query(query_embeddings=llm.embed([query]), n_results=n)["documents"][0]
    extra = [h for h in hits if h not in core][:k]
    return core + extra
