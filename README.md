# CodeForge AI — Autonomous Software Engineering Team

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Streamlit-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)](https://codeforge-ai-nrtuoohzm9ukjewcincjwf.streamlit.app/)
[![Backend API](https://img.shields.io/badge/API%20Docs-FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://codeforge-ai-4spa.onrender.com/docs)

A production-style multi-agent AI system built with **LangGraph**, **Pydantic**, **FastAPI**, **SQLite**, **Streamlit**, and **Docker**.

CodeForge AI takes a plain-English feature requirement, designs a structured architecture plan, pauses for **Human-in-the-Loop (HITL)** approval, writes `solution.py` + `test_solution.py`, executes `pytest` inside an isolated sandbox, self-corrects failing code by reading tracebacks (up to 3 retries), and packages the tested code with a generated `README.md` into a downloadable `.zip`.

## Architecture

```
START
  │
  ▼
[Guardrail] ──(invalid/unsafe)──▶ END
  │
  ▼ (valid)
[Architect] ──▶ (HITL Interrupt: MemorySaver `interrupt_before=["coder"]`)
  │
  ▼ (approved)
[Coder] ◀──(retry < 3 & failed)──┐
  │                              │
  ▼                              │
[Sandbox Tester] ────────────────┘
  │
  ▼ (passed or max retries)
[Documenter] ──▶ END
```

## Key Concepts Showcased
- **Structured Outputs (`Pydantic`)**: `ArchitecturePlan` and `CodeOutput` enforce validated JSON responses via `with_structured_output()`.
- **Stateful Orchestration (`LangGraph`)**: `StateGraph(AgentState)` with conditional routing (`route_after_guardrail`, `route_after_tester`).
- **Human-in-the-Loop (HITL)**: `MemorySaver` checkpointer + `interrupt_before=["coder"]` lets users approve or request revisions before code generation.
- **ReAct Self-Correction**: Failing `pytest` tracebacks are fed back to the Coder node for up to 3 attempts.
- **Sandboxed Execution**: AST-based import/builtin blocklist + `tempfile.TemporaryDirectory()` + 10s `subprocess` timeout.
- **Full-Stack Delivery**: FastAPI backend (`/generate`, `/approve`, `/download/{thread_id}`) + Streamlit UI + Docker Compose.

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
   # Add your GOOGLE_API_KEY (and optional LANGCHAIN_API_KEY for LangSmith)
   ```

3. **Start the FastAPI backend**
   ```bash
   uvicorn backend.main:app --reload --port 8000
   ```

4. **Start the Streamlit frontend** (in a second terminal)
   ```bash
   streamlit run frontend/app.py
   ```

## Quickstart (Docker)

```bash
cp .env.example .env
# Edit .env with your GOOGLE_API_KEY
docker compose up --build
```
- Frontend: `http://localhost:8501`
- Backend API docs: `http://localhost:8000/docs`
