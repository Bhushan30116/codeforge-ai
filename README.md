# CodeForge AI — Autonomous Software Engineering Team

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Streamlit-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)](https://codeforge-ai-nrtuoohzm9ukjewcincjwf.streamlit.app/)
[![Backend API](https://img.shields.io/badge/API%20Docs-FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://codeforge-ai-4spa.onrender.com/docs)
[![CI](https://github.com/Bhushan30116/codeforge-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Bhushan30116/codeforge-ai/actions/workflows/ci.yml)

A production-style multi-agent AI system built with **LangGraph**, **Pydantic**, **FastAPI**, **SQLite**, **Streamlit**, and **Docker**.

CodeForge AI takes a plain-English feature requirement, designs a structured architecture plan, pauses for **Human-in-the-Loop (HITL)** approval, writes `solution.py` + `test_solution.py`, executes `pytest` inside an isolated sandbox, self-corrects failing code by reading tracebacks (up to 3 retries) with live **Server-Sent Events (SSE)** progress streaming, and packages the tested code with a generated `README.md` into a downloadable `.zip`.

## Architecture

```mermaid
flowchart LR
    START([Start]) --> G[Guardrail Node]
    G -->|Unsafe / Invalid| END1([End])
    G -->|Valid| A[Architect Node]
    A -->|HITL Pause: interrupt_after| H{Human Review}
    H -->|Request Changes| A
    H -->|Reject| END2([End])
    H -->|Approve| C[Coder Node]
    C --> T[Sandbox Tester Node]
    T -->|"Failed & attempts < 3 (ReAct)"| C
    T -->|Passed or max retries| D[Documenter Node]
    D --> END3([End + ZIP])
```

## Key Concepts Showcased
- **Structured Outputs (`Pydantic`)**: `ArchitecturePlan` and `CodeOutput` enforce validated JSON responses via `with_structured_output()`.
- **Stateful Orchestration (`LangGraph`)**: `StateGraph(AgentState)` with conditional routing (`route_after_guardrail`, `route_after_tester`).
- **Human-in-the-Loop (HITL)**: `MemorySaver` checkpointer + `interrupt_after=["architect"]` pauses for plan review (Approve / Request Changes / Reject) without interrupting the retry loop.
- **ReAct-style Self-Correction + SSE Streaming**: Failing `pytest` tracebacks and prior code are fed back to the Coder node (up to 3 attempts), streamed live to the UI via `POST /approve/stream`.
- **Sandboxed Execution**: AST-based import/builtin blocklist (`os`, `sys`, `subprocess`, `eval`, `exec`, `open`, etc.) + `tempfile.TemporaryDirectory()` + 10s `subprocess` timeout.
- **Persistence & Auth**: SQLite (`users`, `sessions`, `projects`) with salted PBKDF2-HMAC-SHA256 password hashing and Bearer token authentication.

## API Endpoints

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | No | Liveness probe |
| `POST` | `/auth/register` | No | Create account & issue Bearer token |
| `POST` | `/auth/login` | No | Sign in & issue Bearer token |
| `POST` | `/auth/logout` | Yes | Invalidate current session token |
| `GET` | `/projects` | Yes | List saved projects for signed-in user |
| `GET` | `/projects/{thread_id}` | Yes | Fetch a specific saved project |
| `DELETE` | `/projects/{thread_id}` | Yes | Delete a saved project |
| `POST` | `/refine` | Yes | Clarify/expand a rough feature prompt |
| `POST` | `/generate` | Yes | Run Guardrail + Architect, pause at HITL |
| `POST` | `/approve` | Yes | Approve or request plan changes (sync) |
| `POST` | `/approve/stream` | Yes | Approve & stream live node progress via SSE |
| `GET` | `/download/{thread_id}` | Yes | Download `solution.py`, `test_solution.py`, `README.md` as ZIP |

## Evaluation Benchmark (`evals/run_eval.py`)

Run the 15-prompt benchmark suite (LRU Cache, Token Bucket, Password Validator, CSV Parser, MinStack, Trie, Topological Sort, etc.) to measure pass rate, average retries, and latency:

```bash
python -m evals.run_eval
# Or test a quick 3-prompt subset:
python -m evals.run_eval --limit 3
```

> **Benchmark Results** (Model: `gemini-3.5-flash-lite`, Date: `2026-12-30`, `MAX_RETRIES=3`):
> - **Pass Rate:** `13/15 (86.7%)` — *7/15 passed on Attempt 1, and **6 more fixed themselves via the ReAct-style retry loop**!*
> - **Average Attempts:** `1.67 / 3`
> - **Average Time:** `29.53s`

| Task | Result | Attempts | Time (s) |
| :--- | :---: | :---: | :---: |
| LRU Cache | ✅ Pass | 2/3 | 43.61 |
| Token Bucket | ❌ FAIL | 3/3 | 64.95 |
| Password Validator | ❌ FAIL | 3/3 | 40.29 |
| CSV Parser | ✅ Pass | 2/3 | 29.94 |
| Interval Merger | ✅ Pass | 2/3 | 32.98 |
| MinStack | ✅ Pass | 1/3 | 24.56 |
| Trie Prefix Tree | ✅ Pass | 1/3 | 10.22 |
| JSON Flattener | ✅ Pass | 1/3 | 14.68 |
| Roman Numerals | ✅ Pass | 1/3 | 9.29 |
| Balanced Brackets | ✅ Pass | 2/3 | 19.23 |
| Run-Length Encoding | ✅ Pass | 2/3 | 47.31 |
| Anagram Grouper | ✅ Pass | 1/3 | 21.14 |
| Binary Search Variants | ✅ Pass | 2/3 | 22.95 |
| URL Query Parser | ✅ Pass | 1/3 | 34.77 |
| Topological Sort | ✅ Pass | 1/3 | 26.98 |

## Running Tests

```bash
pytest tests/ -v
```
Tests cover the AST safety checker & pytest sandbox (`tests/test_sandbox.py`), SQLite auth & project CRUD (`tests/test_db.py`), and Guardrail/LangGraph routers (`tests/test_graph_routers.py`), and run automatically on every push via GitHub Actions.

## Quickstart (Local)

1. **Create a virtual environment & install dependencies**
   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configure environment variables**
   ```bash
   cp .env.example .env
   # Add your GOOGLE_API_KEY
   ```

3. **Start the FastAPI backend & Streamlit frontend**
   ```bash
   uvicorn backend.main:app --reload --port 8000
   streamlit run frontend/app.py
   ```

## Quickstart (Docker)

```bash
cp .env.example .env
docker compose up --build
```

## Limitations & Production Trade-offs
- **Sandbox Isolation**: Uses AST static analysis + `tempfile.TemporaryDirectory()` + `subprocess` timeout rather than OS-level container/seccomp isolation (e.g., gVisor or Firecracker). Suitable for demo/educational workloads, not untrusted multi-tenant execution.
- **In-Memory Checkpointer**: LangGraph's `MemorySaver` stores paused HITL threads in RAM, so a server restart clears active *in-flight* HITL threads (completed projects remain saved in SQLite). Production deployments should use `PostgresSaver`.
- **Ephemeral Free-Tier Storage**: On free cloud hosts (e.g., Render Free), local `codeforge.db` resets on redeploy unless backed by a persistent disk or external Postgres database.
- **Single-Module Scope**: Code generation targets self-contained single-module solutions (`solution.py` + `test_solution.py`) rather than multi-file repositories.
