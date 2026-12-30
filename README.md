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
    H -->|Approve| TW[Independent Test Writer]
    TW --> C[Coder Node]
    C --> T[Sandbox Tester Node]
    T -->|"Failed & attempts < 3 (ReAct)"| C
    T -->|Passed or max retries| D[Documenter Node]
    D --> END3([End + ZIP / GitHub])
```

## Key Concepts Showcased
- **Structured Outputs (`Pydantic`)**: `ArchitecturePlan` and `CodeOutput` enforce validated JSON responses via `with_structured_output()`.
- **Stateful Orchestration (`LangGraph`)**: `StateGraph(AgentState)` with conditional routing (`route_after_guardrail`, `route_after_tester`).
- **Human-in-the-Loop (HITL)**: `MemorySaver` checkpointer + `interrupt_after=["architect"]` pauses for plan review (Approve / Request Changes / Reject) without interrupting the retry loop.
- **Independent Test Writer (`test_writer_node`)**: Writes `test_solution.py` strictly from the `ArchitecturePlan` without seeing `solution.py`, eliminating shared-misunderstanding bias.
- **ReAct-style Self-Correction + SSE Streaming**: Failing `pytest` tracebacks and prior code are fed back to the Coder node (up to 3 attempts), streamed live to the UI via `POST /approve/stream`, with line-by-line retry diffs and token tracking.
- **Hardened Sandbox (`SANDBOX_MODE=docker|subprocess|auto`)**: AST static filter (`os`, `sys`, `subprocess`, `eval`, `exec`, `open`, etc.) + throwaway Docker container (`--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 65534:65534`, `--memory 256m`, `--cpus 0.5`, `--pids-limit 64`, `docker rm -f` on timeout). `SANDBOX_MODE=docker` fails closed if Docker is unavailable. *Docker sandbox runs locally and with `docker compose`; the free-tier cloud demo uses the AST + subprocess fallback.*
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
| `POST` | `/push-github` | Yes | Push generated bundle to GitHub using user-supplied token (never stored) |

## Evaluation Benchmark (`evals/run_eval.py`)

Run the 15-prompt benchmark suite (LRU Cache, Token Bucket, Password Validator, CSV Parser, MinStack, Trie, Topological Sort, etc.) to measure pass rate, average retries, and latency:

```bash
python -m evals.run_eval
# Or test a quick 3-prompt subset:
python -m evals.run_eval --limit 3
```

> **Before vs After Benchmark** (Model: `gemini-3.5-flash-lite`, Date: `2026-12-30`, `MAX_RETRIES=3`):
>
> | Architecture Version | Pass Rate | Avg Attempts | Avg Time |
> | :--- | :---: | :---: | :---: |
> | Coder writes its own tests | `13/15 (86.7%)` | `1.67` | `29.53s` |
> | **Independent Test Writer** (tests from plan only) | **`11/15 (73.3%)`** | **`1.73`** | **`32.16s`** |
>
> *Why did pass rate drop from 86.7% to 73.3%?* Separating test generation from implementation removes shared-misunderstanding bias—independent tests strictly enforce the `ArchitecturePlan` contract and surface edge-case or signature disagreements (and notably, both `Token Bucket` and `Password Validator` passed under the new split).

<details>
<summary>Full 15-Task Independent Test Writer Results (11/15 passed)</summary>

| Task | Result | Attempts | Time (s) |
| :--- | :---: | :---: | :---: |
| LRU Cache | ✅ Pass | 1/3 | 27.75 |
| Token Bucket | ✅ Pass | 2/3 | 28.21 |
| Password Validator | ✅ Pass | 1/3 | 14.01 |
| CSV Parser | ✅ Pass | 1/3 | 38.93 |
| Interval Merger | ✅ Pass | 1/3 | 36.78 |
| MinStack | ✅ Pass | 1/3 | 10.74 |
| Trie Prefix Tree | ✅ Pass | 1/3 | 23.15 |
| JSON Flattener | ✅ Pass | 1/3 | 45.65 |
| Roman Numerals | ❌ FAIL | 3/3 | 50.37 |
| Balanced Brackets | ❌ FAIL | 3/3 | 20.32 |
| Run-Length Encoding | ❌ FAIL | 3/3 | 28.48 |
| Anagram Grouper | ❌ FAIL | 3/3 | 68.98 |
| Binary Search Variants | ✅ Pass | 2/3 | 42.48 |
| URL Query Parser | ✅ Pass | 2/3 | 27.74 |
| Topological Sort | ✅ Pass | 1/3 | 18.78 |

</details>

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
- **Cloud Demo Sandbox Fallback**: Render and Streamlit Cloud free tiers do not permit nested Docker containers, so the live cloud demo runs the **AST + `TemporaryDirectory` subprocess** fallback (`Executed In: Subprocess`), while local / VM deployments with Docker run the hardened container (`Executed In: Docker`). Setting `SANDBOX_MODE=docker` enforces fail-closed behavior.
- **No Host Docker Socket Mount**: `docker-compose.yml` intentionally does **not** mount `/var/run/docker.sock` into the backend container (which would grant host root equivalence). Production container sandboxing should use a dedicated isolated runner service (e.g., gVisor / Firecracker / rootless DinD).
- **Independent Test Writer Trade-off**: Generating tests from `ArchitecturePlan` reduces shared misunderstandings, though both agents still share the same underlying LLM family and a rigid test can occasionally push the Coder to adapt to an ambiguous spec.
- **In-Memory Checkpointer & Ephemeral Disk**: LangGraph's `MemorySaver` stores active paused HITL threads in RAM, and Render's free tier resets local `codeforge.db` on redeploy. Production deployments should use `PostgresSaver` and managed Postgres.
