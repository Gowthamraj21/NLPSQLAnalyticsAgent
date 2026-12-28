"""Run this first:  python check_setup.py   - tells you exactly what is missing."""

import sys

import clickhouse_connect

import llm
from config import (
    ALLOWED_TABLES,
    CH_DATABASE,
    CH_HOST,
    CH_PASSWORD,
    CH_PORT,
    CH_USER,
    CHROMA_DIR,
    COLLECTION,
    EMBED_MODEL,
    OLLAMA_MODEL,
)

fails = 0


def check(name, fn):
    global fails
    try:
        print(f"  OK    {name}" + (f" - {r}" if (r := fn()) else ""))
    except Exception as e:
        fails += 1
        print(f"  FAIL  {name} - {str(e)[:220]}")


def client():
    return clickhouse_connect.get_client(
        host=CH_HOST,
        port=CH_PORT,
        username=CH_USER,
        password=CH_PASSWORD,
        database=CH_DATABASE,
        autogenerate_session_id=False,
    )


def can_read():
    ch = client()
    for t in sorted(ALLOWED_TABLES):
        ch.query(f"SELECT count() FROM {t}")
    return f"{ch.query('SELECT count() FROM SalesData').result_rows[0][0]:,} rows in SalesData"


DENIED = ("readonly", "not enough privileges", "access_denied", "unknown table", "unknown_table")


def _expect_denied(fn, what):
    """Passes only if the server refused for a permission reason, not because something else broke."""
    try:
        fn()
    except Exception as e:
        if any(w in str(e).lower() for w in DENIED):
            return what
        raise RuntimeError(f"failed, but not for a permission reason: {str(e)[:150]}") from e
    raise RuntimeError(f"{CH_USER} was ALLOWED to do this. Run create_readonly_user.py")


def cannot_write():
    return _expect_denied(
        lambda: client().command(f"CREATE TABLE {CH_DATABASE}.should_fail (x UInt8) ENGINE = Memory"),
        "writes are rejected, as intended",
    )


def cannot_see_log():
    return _expect_denied(lambda: client().query("SELECT count() FROM _load_log"), "_load_log is hidden, as intended")


def ollama_model(name):
    def f():
        llm._c().show(name)

    return f


def kb():
    import chromadb

    n = chromadb.PersistentClient(path=str(CHROMA_DIR)).get_collection(COLLECTION).count()
    return f"{n} chunks"


print("Checking your setup...\n")
check(f"ClickHouse: '{CH_USER}' can read all {len(ALLOWED_TABLES)} tables", can_read)
check(f"ClickHouse: '{CH_USER}' cannot write", cannot_write)
check("ClickHouse: internal tables are hidden", cannot_see_log)
check(f"Ollama chat model '{OLLAMA_MODEL}' installed", ollama_model(OLLAMA_MODEL))
check(f"Ollama embedding model '{EMBED_MODEL}' installed", ollama_model(EMBED_MODEL))
check("Knowledge base built (python ingest.py)", kb)
print(
    "\nAll good. Start the app:  uvicorn api:app --port 8000"
    if not fails
    else f"\n{fails} problem(s). Fix the FAIL lines above, then run this again."
)
sys.exit(1 if fails else 0)
