"""Thin wrapper around Ollama so the rest of the app (and the tests) have one place to patch."""

import ollama

from config import EMBED_MODEL, LLM_TIMEOUT, NUM_CTX, OLLAMA_HOST, OLLAMA_MODEL

_client = None


class LLMUnavailable(Exception):
    """Ollama is not running, or the model is not installed."""


def _c():
    global _client
    if _client is None:
        _client = ollama.Client(host=OLLAMA_HOST, timeout=LLM_TIMEOUT)
    return _client


def chat(messages, tools=None):
    try:
        resp = _c().chat(
            model=OLLAMA_MODEL, messages=messages, tools=tools, options={"temperature": 0, "num_ctx": NUM_CTX}
        )
        return resp.message
    except Exception as e:
        raise LLMUnavailable(f"Could not get an answer from Ollama model '{OLLAMA_MODEL}': {e}") from e


def embed(texts):
    try:
        return _c().embed(model=EMBED_MODEL, input=texts).embeddings
    except Exception as e:
        raise LLMUnavailable(f"Could not create embeddings with '{EMBED_MODEL}': {e}") from e
