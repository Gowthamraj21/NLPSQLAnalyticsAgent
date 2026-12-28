"""REST API + web UI.  Run:  uvicorn api:app --port 8000"""

import logging
import threading
import time
from collections import defaultdict, deque

import clickhouse_connect
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from plotly.offline import get_plotlyjs
from pydantic import BaseModel, Field

import llm
from agent import reset_history, run_agent
from config import BASE_DIR, CH_DATABASE, CH_HOST, CH_PASSWORD, CH_PORT, CH_USER, OLLAMA_MODEL, RATE_LIMIT_PER_MIN

log = logging.getLogger("chatbot")
app = FastAPI(title="Furniture data chatbot")
RUN_LOCK = threading.Lock()  # one question at a time: a local model serves one request well
_hits = defaultdict(deque)


class Ask(BaseModel):
    question: str = Field(..., max_length=2000)
    session_id: str = Field("default", max_length=64)


def _allowed(ip: str) -> bool:
    now, q = time.time(), _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT_PER_MIN:
        return False
    q.append(now)
    return True


def _fail(status: int, message: str):
    return JSONResponse(
        status_code=status,
        content={"answer": message, "warnings": [], "sql": None, "table": None, "chart": None, "blocked": False},
    )


@app.post("/api/chat")
def chat(body: Ask, request: Request):
    if not _allowed(request.client.host if request.client else "?"):
        return _fail(429, "Too many requests. Please wait a minute.")
    with RUN_LOCK:
        try:
            return run_agent(body.question, body.session_id)
        except llm.LLMUnavailable as e:
            return _fail(503, f"The local model is not available. Is Ollama running? ({str(e)[:200]})")
        except RuntimeError as e:
            return _fail(503, str(e))
        except Exception:
            log.exception("chat failed")
            return _fail(500, "Something went wrong while answering. Details are in the server log.")


@app.post("/api/reset")
def reset(body: Ask):
    reset_history(body.session_id)
    return {"ok": True}


@app.get("/api/live")
def live():
    """Liveness only (no dependencies): used by the Docker HEALTHCHECK and CI smoke tests."""
    return {"status": "ok"}


@app.get("/api/health")
def health():
    out = {"model": OLLAMA_MODEL}
    try:
        ch = clickhouse_connect.get_client(
            host=CH_HOST,
            port=CH_PORT,
            username=CH_USER,
            password=CH_PASSWORD,
            database=CH_DATABASE,
            autogenerate_session_id=False,
        )
        out["clickhouse"] = f"ok ({ch.query('SELECT count() FROM SalesData').result_rows[0][0]:,} sales rows)"
    except Exception as e:
        out["clickhouse"] = f"ERROR: {str(e)[:120]}"
    try:
        llm._c().show(OLLAMA_MODEL)
        out["ollama"] = "ok"
    except Exception as e:
        out["ollama"] = f"ERROR: {str(e)[:120]}"
    return out


@app.get("/plotly.min.js")
def plotly_js():
    """Served from the installed plotly package, so charts work offline and always match the figure JSON."""
    return Response(get_plotlyjs(), media_type="application/javascript")


app.mount("/", StaticFiles(directory=str(BASE_DIR / "static"), html=True), name="static")
