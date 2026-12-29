# Furniture Data Chatbot

Ask questions about your furniture sales in plain English. A **local** open-source LLM (Ollama) uses **tool calling**
to query ClickHouse, **RAG** to learn your schema and KPI definitions, and returns **text + table + chart**.
Every answer passes through guardrails and verification.

```
question -> input guardrail -> RAG context -> LLM <-> tools (search_knowledge | run_sql | create_chart)
         -> KPI-definition check -> number-grounding check -> PII mask + audit log -> text, table, chart, SQL
```

## Requirements
Python 3.10+, your ClickHouse with the `NlpSql` furniture database loaded, and [Ollama](https://ollama.com).
8 GB RAM/VRAM for `qwen2.5:7b` (on weaker machines try `OLLAMA_MODEL=qwen2.5:3b`; expect weaker SQL).

## Setup (once)
```bash
python -m venv venv
source venv/bin/activate              # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt   # runtime + dev tools (the Docker image uses requirements.txt only)

ollama pull qwen2.5:7b
ollama pull nomic-embed-text

python create_readonly_user.py        # creates 'agent_ro': SELECT-only, with query limits (uses admin/admin by default)
python ingest.py                      # builds the knowledge base from knowledge/ + your live database
python check_setup.py                 # must end with "All good"
```

## Run
```bash
uvicorn api:app --port 8000
```
Open http://127.0.0.1:8000 . The first answer is slow while the model loads; later ones are faster.

## Test
```bash
pytest             # 59 tests; scripted fake LLM + a real ClickHouse; no GPU needed
python eval.py     # accuracy of the REAL model against reference SQL (needs Ollama)
```

## Project layout
```
api.py agent.py tools.py guardrails.py rag.py llm.py   the application
ingest.py create_readonly_user.py check_setup.py        setup scripts
etl/                  Excel -> ClickHouse loader, data-quality rules, synthetic sample data
knowledge/            schema notes, KPI definitions, example SQL (what RAG retrieves)
static/               the web page
Dockerfile docker-compose.yml .env.example              containers and configuration
.github/workflows/    ci.yml (every push/PR)  cd.yml (version tags)  eval.yml (nightly, self-hosted)
scripts/deploy_remote.sh                                 runs on the server: deploy, smoke test, auto-rollback
Makefile pyproject.toml .pre-commit-config.yaml          developer tooling
```

## Developer workflow
`make install | lint | fmt | test | up | setup | run | sample | docker-build` (see the Makefile).
Install the git hook once with `pre-commit install`: ruff runs on every commit.

## CI/CD
| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | every push to `main` and every pull request | lint + format check; unit tests; loads synthetic data with the real ETL into a ClickHouse service; end-to-end tests; builds the Docker image and checks it starts |
| `cd.yml` | push a tag `v*` (or run manually with an older tag to roll back) | builds and pushes the image to GHCR, waits for approval (environment `production`), deploys over SSH, smoke-tests, rolls back automatically on failure |
| `eval.yml` | nightly / manual, on a self-hosted runner | asks the real model the reference questions (`eval.py`) and fails below 70% |

Required GitHub secrets (environment `production`): `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_DIR`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`.

## Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `OLLAMA_MODEL` | `qwen2.5:7b` | chat model (must support tool calling) |
| `EMBED_MODEL` | `nomic-embed-text` | embedding model for RAG |
| `NUM_CTX` | `8192` | context window given to the model |
| `CH_HOST`, `CH_PORT` | `localhost`, `8123` | ClickHouse |
| `CH_USER`, `CH_PASSWORD` | `agent_ro`, `agent_pw` | the READ-ONLY app user |
| `CH_ADMIN_USER`, `CH_ADMIN_PASSWORD` | `admin`, `admin` | only used by `create_readonly_user.py` |
| `RATE_LIMIT_PER_MIN` | `20` | requests per minute per client |
| `DATA_DIR` | project folder | where the vector store and audit log are written (`/data` in Docker) |

Change the default `agent_pw` password before sharing the app with anyone.

## Safety layers
| Layer | File | Stops |
|---|---|---|
| Input check | `guardrails.check_input` | empty/oversized input, prompt injection |
| SQL validator | `guardrails.validate_sql` | anything but ONE `SELECT`; other tables/databases; table functions (`url`, `file`...); `SELECT *`; `SETTINGS`; adds `LIMIT 1000` |
| Read-only DB user | `create_readonly_user.py` | writes, other tables, raising its own limits |
| Query limits | `tools.run_sql` + user profile | runaway queries (10 s), memory |
| KPI check | `guardrails.verify_measures` | wrong revenue/profit/margin formulas (must match `knowledge/metrics.yaml`) |
| Number grounding | `guardrails.verify_numbers` | numbers in the answer that are not in the result |
| PII mask + audit log | `mask_pii`, `audit.log` | leaked emails/phones; gives a full trail |

## Keeping it accurate (the highest-value habit)
* **Add a KPI:** append it to `knowledge/metrics.yaml`, then `python ingest.py`.
* **Fix a wrong answer:** add the question and correct SQL to `knowledge/examples.yaml`, then `python ingest.py`. Few-shot examples help a small model more than anything else.
* **Data reloaded or changed?** run `python ingest.py` again; it re-reads columns and valid values from the database.
* **New table:** add it to `ALLOWED_TABLES` in `config.py`, describe it in `knowledge/schema.md`, grant it in `create_readonly_user.py`.
* Add your own cases to `eval.py` and re-run it whenever you change the model or the knowledge.

## Known limits
* Small local models sometimes write wrong SQL. The retry loop, validator and checks catch many cases, not all. Warnings are shown in the UI when something could not be verified.
* The number check ignores whole numbers up to 31 and years, and flags numbers the model calculated itself. Ask for such values in SQL instead.
* One question is processed at a time (a local model serves one request well). Follow-ups are remembered per browser tab (last 3 turns).
* For anything beyond a local/trusted network add authentication (for example a reverse proxy) before exposing it.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `Knowledge base not found` | `python ingest.py` |
| "The local model is not available" | start Ollama; `ollama list` must show both models |
| `Not enough privileges` / unknown user | `python create_readonly_user.py` |
| Answers are slow | use a smaller model, or reduce `NUM_CTX` |
| A KPI keeps being "corrected" in a loop | the question mentions a metric word but needs different SQL; rephrase or refine `metrics.yaml` |
