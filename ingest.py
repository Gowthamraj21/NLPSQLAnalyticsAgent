"""
Build the vector store (RAG) from:
  - knowledge/schema.md, metrics.yaml, examples.yaml   (hand-written meaning of the data)
  - the live ClickHouse database                       (real columns, types, valid values, date range)
Re-run this whenever you edit knowledge/ or reload the data.
"""

import re

import chromadb
import clickhouse_connect
import yaml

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
    KNOWLEDGE_DIR,
)


def schema_chunks():
    text = (KNOWLEDGE_DIR / "schema.md").read_text(encoding="utf-8")
    out = []
    for sec in re.split(r"(?m)^## ", text):
        sec = sec.strip()
        if sec:
            always = "<!-- always -->" in sec
            out.append((sec.replace("<!-- always -->", "").strip(), {"kind": "schema", "always": always}))
    return out


def metric_chunks():
    metrics = yaml.safe_load((KNOWLEDGE_DIR / "metrics.yaml").read_text(encoding="utf-8"))["metrics"]
    lines = ["OFFICIAL METRIC DEFINITIONS (always use exactly these expressions):"]
    out = []
    for m in metrics:
        syn = ", ".join(m.get("synonyms", []))
        lines.append(f"- {m['name']} (also called: {syn}): {m['expression']}. {m.get('note', '')}")
        out.append(
            (
                f"METRIC {m['name']} (synonyms: {syn}). SQL expression: {m['expression']}. {m.get('note', '')}",
                {"kind": "metric", "always": False},
            )
        )
    return [("\n".join(lines), {"kind": "metrics", "always": True})] + out


def example_chunks():
    ex = yaml.safe_load((KNOWLEDGE_DIR / "examples.yaml").read_text(encoding="utf-8"))["examples"]
    return [
        (f"EXAMPLE\nQuestion: {e['question']}\nSQL:\n{e['sql'].strip()}", {"kind": "example", "always": False})
        for e in ex
    ]


def live_chunks():
    """Facts read from the database itself, so the knowledge can never drift from the data."""
    try:
        ch = clickhouse_connect.get_client(
            host=CH_HOST,
            port=CH_PORT,
            username=CH_USER,
            password=CH_PASSWORD,
            database=CH_DATABASE,
            autogenerate_session_id=False,
        )
        cols = ch.query(
            "SELECT table, name, type FROM system.columns WHERE database = %(db)s ORDER BY table, position",
            parameters={"db": CH_DATABASE},
        ).result_rows
        by_table = {}
        for t, n, ty in cols:
            if t in ALLOWED_TABLES:
                by_table.setdefault(t, []).append(f"{n} {ty}")
        schema_lines = []
        for t, cs in sorted(by_table.items()):
            n = ch.query(f"SELECT count() FROM {t}").result_rows[0][0]
            schema_lines.append(f"{CH_DATABASE}.{t} ({n:,} rows): " + ", ".join(cs))

        vals = []
        for col in ["Region", "Segment", "Team", "Category", "Product"]:
            v = [r[0] for r in ch.query(f"SELECT DISTINCT {col} FROM SalesData ORDER BY 1").result_rows]
            vals.append(f"{col}: " + ", ".join(v))
        lo, hi = ch.query("SELECT min(OrderDate), max(OrderDate) FROM SalesData").result_rows[0]
        ex = ch.query("SELECT SalesExecutiveName FROM SalesExecutives ORDER BY 1 LIMIT 3").result_rows
        cu = ch.query("SELECT CustomerName FROM Customers ORDER BY 1 LIMIT 3").result_rows
        n_ex = ch.query("SELECT count() FROM SalesExecutives").result_rows[0][0]
        n_cu = ch.query("SELECT count() FROM Customers").result_rows[0][0]
        vals.append(f"SalesExecutive: {n_ex} names, e.g. " + ", ".join(r[0] for r in ex))
        vals.append(f"CustomerName: {n_cu} names, e.g. " + ", ".join(r[0] for r in cu))
        vals.append(f"OrderDate range: {lo} to {hi}")
        return [
            (
                "LIVE TABLE STRUCTURE (exact names and types):\n" + "\n".join(schema_lines),
                {"kind": "live", "always": True},
            ),
            (
                "VALID VALUES (use this exact spelling in filters):\n" + "\n".join(vals),
                {"kind": "live", "always": True},
            ),
        ]
    except Exception as e:
        print(
            f"  WARNING: could not read live facts from ClickHouse ({str(e)[:120]}). "
            f"Continuing with the hand-written knowledge only."
        )
        return []


def main():
    chunks = schema_chunks() + metric_chunks() + example_chunks() + live_chunks()
    docs = [c[0] for c in chunks]
    metas = [c[1] for c in chunks]
    embeddings = []
    for i in range(0, len(docs), 16):
        embeddings += llm.embed(docs[i : i + 16])

    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
    col.add(ids=[f"d{i}" for i in range(len(docs))], documents=docs, embeddings=embeddings, metadatas=metas)
    always = sum(1 for m in metas if m["always"])
    print(f"Ingested {len(docs)} chunks ({always} always-on, {len(docs) - always} retrieved by similarity).")


if __name__ == "__main__":
    main()
