"""FastAPI backend for CodeForge AI with SQLite persistence & Bearer token auth.

Endpoints:
- POST   /auth/register        Register a new user account
- POST   /auth/login           Sign in and receive a Bearer token
- POST   /auth/logout          Invalidate current session token
- GET    /projects             List saved projects for the signed-in user
- GET    /projects/{thread_id} Get a specific saved project
- DELETE /projects/{thread_id} Delete a saved project
- POST   /generate             Run Guardrail + Architect, save to DB, pause for HITL
- POST   /approve              Approve/revise plan, run Coder->Tester->Documenter, save to DB
- GET    /download/{thread_id} Download solution.py, test_solution.py, README.md as ZIP
"""

import base64
import io
import json
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from typing import Any, Optional

import requests as http_requests

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from backend import db
from backend.graph import codeforge_graph, get_llm
from backend.state import ArchitecturePlan


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Ensure SQLite tables exist when the API server starts."""
    db.init_db()
    yield


app = FastAPI(
    title="CodeForge AI API",
    description="Autonomous multi-agent software engineering team powered by LangGraph.",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer(auto_error=False)


# ---------------------------------------------------------------------------
# Auth Dependency
# ---------------------------------------------------------------------------

def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    """Validate Bearer token and return `{id, username}`."""
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token. Please sign in.",
        )
    user = db.get_user_by_token(credentials.credentials)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token. Please sign in again.",
        )
    user["token"] = credentials.credentials
    return user


# ---------------------------------------------------------------------------
# Request / Response Schemas
# ---------------------------------------------------------------------------

class AuthRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=6, max_length=128)


class AuthResponse(BaseModel):
    username: str
    token: str


class GenerateRequest(BaseModel):
    requirement: str = Field(..., description="Plain-English feature requirement.")


class GenerateResponse(BaseModel):
    thread_id: str
    status: str  # "awaiting_approval" | "guardrail_failed"
    error_message: Optional[str] = None
    plan: Optional[ArchitecturePlan] = None


class ApproveRequest(BaseModel):
    thread_id: str
    approved: bool = True
    feedback: Optional[str] = None


class ApproveResponse(BaseModel):
    thread_id: str
    status: str  # "completed" | "awaiting_approval"
    plan: Optional[ArchitecturePlan] = None
    solution_code: Optional[str] = None
    test_code: Optional[str] = None
    tests_passed: Optional[bool] = None
    test_output: Optional[str] = None
    iterations: int = 0
    attempt_history: list[dict[str, Any]] = Field(default_factory=list)
    sandbox_mode: Optional[str] = None
    total_tokens: int = 0
    stage_timings: dict[str, float] = Field(default_factory=dict)
    elapsed_seconds: Optional[float] = None
    readme_md: Optional[str] = None


class PushGitHubRequest(BaseModel):
    thread_id: str
    github_token: str = Field(..., min_length=10)
    repo_name: str = Field(..., min_length=1, max_length=100)
    private: bool = False


class RefineRequest(BaseModel):
    requirement: str = Field(..., min_length=3, max_length=4000)


class RefineResponse(BaseModel):
    refined_requirement: str


# ---------------------------------------------------------------------------
# Health & Auth Routes
# ---------------------------------------------------------------------------

@app.get("/health")
def health_check() -> dict:
    """Simple liveness probe for Docker and local checks."""
    return {"status": "ok"}


@app.post("/auth/register", response_model=AuthResponse)
def register(req: AuthRequest) -> AuthResponse:
    """Create a new user account and return an active session token."""
    try:
        created = db.create_user(req.username, req.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AuthResponse(username=created["username"], token=created["token"])


@app.post("/auth/login", response_model=AuthResponse)
def login(req: AuthRequest) -> AuthResponse:
    """Authenticate an existing user and return a session token."""
    auth = db.authenticate_user(req.username, req.password)
    if not auth:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    return AuthResponse(username=auth["username"], token=auth["token"])


@app.post("/auth/logout")
def logout(current_user: dict = Depends(get_current_user)) -> dict:
    """Invalidate the current session token."""
    db.delete_session(current_user["token"])
    return {"status": "logged_out"}


# ---------------------------------------------------------------------------
# Saved Projects Routes
# ---------------------------------------------------------------------------

@app.get("/projects")
def list_user_projects(current_user: dict = Depends(get_current_user)) -> list[dict]:
    """Return all projects saved by the signed-in user."""
    return db.list_projects(current_user["id"])


@app.get("/projects/{thread_id}")
def get_user_project(thread_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Return a single saved project owned by the signed-in user."""
    project = db.get_project(thread_id, current_user["id"])
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


@app.delete("/projects/{thread_id}")
def delete_user_project(thread_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Delete a saved project owned by the signed-in user."""
    deleted = db.delete_project(thread_id, current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"status": "deleted", "thread_id": thread_id}


# ---------------------------------------------------------------------------
# CodeForge LangGraph Routes
# ---------------------------------------------------------------------------

@app.post("/refine", response_model=RefineResponse)
def refine_prompt(
    req: RefineRequest,
    _: dict = Depends(get_current_user),
) -> RefineResponse:
    """Clarify and structure a vague feature requirement into a crisp engineering prompt."""
    try:
        llm = get_llm(temperature=0.2)
        response = llm.invoke([
            SystemMessage(
                content=(
                    "Rewrite the user's rough Python feature idea into a clear, specific, "
                    "single-paragraph engineering requirement mentioning inputs, outputs, "
                    "and key edge cases. Return only the improved prompt text."
                )
            ),
            HumanMessage(content=req.requirement),
        ])
        content = response.content
        if isinstance(content, list):
            content = " ".join(
                p.get("text", str(p)) if isinstance(p, dict) else str(p) for p in content
            )
        return RefineResponse(refined_requirement=str(content).strip())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/generate", response_model=GenerateResponse)
def generate_plan(
    req: GenerateRequest,
    current_user: dict = Depends(get_current_user),
) -> GenerateResponse:
    """Start a new CodeForge thread: Guardrail -> Architect -> pause for HITL."""
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    try:
        result = codeforge_graph.invoke({"requirement": req.requirement}, config=config)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if not result.get("guardrail_passed", False):
        return GenerateResponse(
            thread_id=thread_id,
            status="guardrail_failed",
            error_message=result.get("error_message", "Input rejected by guardrail."),
        )

    plan = result.get("plan")
    db.save_project(
        thread_id=thread_id,
        user_id=current_user["id"],
        requirement=req.requirement,
        status="awaiting_approval",
        plan=plan,
    )

    return GenerateResponse(
        thread_id=thread_id,
        status="awaiting_approval",
        plan=plan,
    )


@app.post("/approve", response_model=ApproveResponse)
def approve_or_revise(
    req: ApproveRequest,
    current_user: dict = Depends(get_current_user),
) -> ApproveResponse:
    """Resume the paused LangGraph thread after human review and persist results."""
    project = db.get_project(req.thread_id, current_user["id"])
    if not project:
        raise HTTPException(status_code=404, detail="Project not found for your account.")

    config = {"configurable": {"thread_id": req.thread_id}}
    snapshot = codeforge_graph.get_state(config)

    if not snapshot or not snapshot.values:
        raise HTTPException(
            status_code=400,
            detail="In-memory graph state expired (server restarted). Please generate a new plan.",
        )

    try:
        if not req.approved:
            codeforge_graph.update_state(
                config,
                {"human_feedback": req.feedback or "Please revise the architecture plan."},
                as_node="guardrail",
            )
            result = codeforge_graph.invoke(None, config=config)
            plan = result.get("plan")
            db.save_project(
                thread_id=req.thread_id,
                user_id=current_user["id"],
                requirement=project["requirement"],
                status="awaiting_approval",
                plan=plan,
            )
            return ApproveResponse(
                thread_id=req.thread_id,
                status="awaiting_approval",
                plan=plan,
            )

        if req.feedback:
            codeforge_graph.update_state(config, {"human_feedback": req.feedback})

        started_at = time.perf_counter()
        result = codeforge_graph.invoke(None, config=config)
        elapsed = round(time.perf_counter() - started_at, 2)

        db.save_project(
            thread_id=req.thread_id,
            user_id=current_user["id"],
            requirement=project["requirement"],
            status="completed",
            plan=result.get("plan"),
            solution_code=result.get("solution_code"),
            test_code=result.get("test_code"),
            tests_passed=result.get("tests_passed"),
            test_output=result.get("test_output"),
            iterations=result.get("iterations", 0),
            readme_md=result.get("readme_md"),
        )

        return ApproveResponse(
            thread_id=req.thread_id,
            status="completed",
            plan=result.get("plan"),
            solution_code=result.get("solution_code"),
            test_code=result.get("test_code"),
            tests_passed=result.get("tests_passed"),
            test_output=result.get("test_output"),
            iterations=result.get("iterations", 0),
            attempt_history=result.get("attempt_history", []),
            sandbox_mode=result.get("sandbox_mode"),
            total_tokens=result.get("total_tokens", 0),
            stage_timings=result.get("stage_timings", {}),
            elapsed_seconds=elapsed,
            readme_md=result.get("readme_md"),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/approve/stream")
def approve_stream(
    req: ApproveRequest,
    current_user: dict = Depends(get_current_user),
) -> StreamingResponse:
    """Stream live LangGraph node updates via Server-Sent Events (SSE) after approval."""
    project = db.get_project(req.thread_id, current_user["id"])
    if not project:
        raise HTTPException(status_code=404, detail="Project not found for your account.")

    config = {"configurable": {"thread_id": req.thread_id}}
    snapshot = codeforge_graph.get_state(config)
    if not snapshot or not snapshot.values:
        raise HTTPException(
            status_code=400,
            detail="In-memory graph state expired (server restarted). Please generate a new plan.",
        )

    def event_generator():
        try:
            if req.feedback:
                codeforge_graph.update_state(config, {"human_feedback": req.feedback})

            started_at = time.perf_counter()
            for chunk in codeforge_graph.stream(None, config=config, stream_mode="updates"):
                for node_name, node_data in chunk.items():
                    event_payload = {
                        "event": "node",
                        "node": node_name,
                        "iterations": node_data.get("iterations"),
                        "tests_passed": node_data.get("tests_passed"),
                        "stage_timings": node_data.get("stage_timings", {}),
                    }
                    yield f"data: {json.dumps(event_payload)}\n\n"

            elapsed = round(time.perf_counter() - started_at, 2)
            final_values = codeforge_graph.get_state(config).values

            db.save_project(
                thread_id=req.thread_id,
                user_id=current_user["id"],
                requirement=project["requirement"],
                status="completed",
                plan=final_values.get("plan"),
                solution_code=final_values.get("solution_code"),
                test_code=final_values.get("test_code"),
                tests_passed=final_values.get("tests_passed"),
                test_output=final_values.get("test_output"),
                iterations=final_values.get("iterations", 0),
                readme_md=final_values.get("readme_md"),
            )

            plan_obj = final_values.get("plan")
            plan_dict = plan_obj.model_dump() if hasattr(plan_obj, "model_dump") else plan_obj
            complete_payload = {
                "event": "complete",
                "payload": {
                    "thread_id": req.thread_id,
                    "status": "completed",
                    "plan": plan_dict,
                    "solution_code": final_values.get("solution_code"),
                    "test_code": final_values.get("test_code"),
                    "tests_passed": final_values.get("tests_passed"),
                    "test_output": final_values.get("test_output"),
                    "iterations": final_values.get("iterations", 0),
                    "attempt_history": final_values.get("attempt_history", []),
                    "sandbox_mode": final_values.get("sandbox_mode"),
                    "total_tokens": final_values.get("total_tokens", 0),
                    "stage_timings": final_values.get("stage_timings", {}),
                    "elapsed_seconds": elapsed,
                    "readme_md": final_values.get("readme_md"),
                },
            }
            yield f"data: {json.dumps(complete_payload)}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'event': 'error', 'detail': str(exc)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/download/{thread_id}")
def download_zip(
    thread_id: str,
    current_user: dict = Depends(get_current_user),
) -> StreamingResponse:
    """Bundle solution.py, test_solution.py, and README.md into a downloadable zip."""
    project = db.get_project(thread_id, current_user["id"])
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    if not project.get("solution_code"):
        raise HTTPException(status_code=400, detail="Code has not been generated yet.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("solution.py", project.get("solution_code") or "")
        zf.writestr("test_solution.py", project.get("test_code") or "")
        zf.writestr("README.md", project.get("readme_md") or "")
    buffer.seek(0)

    filename = f"codeforge_{thread_id[:8]}.zip"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.post("/push-github")
def push_to_github(
    req: PushGitHubRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create a GitHub repository and push solution.py, test_solution.py, and README.md."""
    project = db.get_project(req.thread_id, current_user["id"])
    if not project or not project.get("solution_code"):
        raise HTTPException(status_code=404, detail="Completed project not found.")

    gh_headers = {
        "Authorization": f"Bearer {req.github_token}",
        "Accept": "application/vnd.github+json",
    }

    user_resp = http_requests.get("https://api.github.com/user", headers=gh_headers, timeout=15)
    if not user_resp.ok:
        raise HTTPException(status_code=401, detail="Invalid GitHub token.")
    owner = user_resp.json()["login"]

    create_resp = http_requests.post(
        "https://api.github.com/user/repos",
        headers=gh_headers,
        json={"name": req.repo_name, "private": req.private, "auto_init": False},
        timeout=15,
    )
    if create_resp.status_code not in (201, 422):
        raise HTTPException(status_code=400, detail=f"GitHub repo creation failed: {create_resp.text}")

    files = {
        "solution.py": project.get("solution_code") or "",
        "test_solution.py": project.get("test_code") or "",
        "README.md": project.get("readme_md") or "",
    }
    for fname, content in files.items():
        b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
        put_resp = http_requests.put(
            f"https://api.github.com/repos/{owner}/{req.repo_name}/contents/{fname}",
            headers=gh_headers,
            json={"message": f"Add {fname} via CodeForge AI", "content": b64},
            timeout=15,
        )
        if not put_resp.ok:
            raise HTTPException(status_code=400, detail=f"Failed to push {fname}: {put_resp.text}")

    return {"repo_url": f"https://github.com/{owner}/{req.repo_name}"}
